"""Validation agent: deterministic checks that turn uncertainty into flags.

Built-in checks come from the field definitions (required fields, date
validity, low extraction confidence, empty orders). Tenant rules add business
logic: price tolerance vs. ERP price lists, qty x price = extension, totals,
requested dates in the past, duplicate PO numbers, regex formats, and
free-form expressions.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from ..config import DocumentType, Rule
from ..models import ExtractedDocument, Flag, get_path, is_empty
from ..reference import norm_code
from ..safe_eval import safe_eval
from .base import AgentContext


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^0-9.\-]", "", str(v))
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def _date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _close(a: float, b: float, tol_pct: float) -> bool:
    return abs(a - b) <= max(abs(b) * tol_pct / 100.0, 0.005)


class _Fmt(defaultdict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def label(path: str | None) -> str:
    """header.po_number -> PO number, line.unit_price -> Unit price"""
    words = (path or "").split(".")[-1].split("_")
    text = " ".join(w.upper() if w in ("po", "bl", "bol", "pro", "nmfc", "un", "ean", "vat", "cod", "hs", "hts", "gl", "uom", "id", "upc") else w for w in words)
    return text[:1].upper() + text[1:]


def show(v: Any) -> Any:
    """99.0 -> 99, 0.38500 -> 0.385, 4000 -> 4,000: numbers as a person writes them."""
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    if isinstance(v, int) and not isinstance(v, bool):
        return f"{v:,}"
    return v.replace("_", " ") if isinstance(v, str) and re.fullmatch(r"[a-z]+(_[a-z]+)+", v) else v


class ValidationAgent:
    name = "validator"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx

    def run(self, dt: DocumentType, doc: ExtractedDocument, meta: dict[str, Any],
            packet: dict[str, list[dict[str, Any]]] | None = None) -> list[Flag]:
        flags: list[Flag] = []
        flags += self._builtin(dt, doc)
        ctx = doc.to_plain()
        ctx["meta"] = meta
        ctx["packet"] = packet or {}  # the other documents that arrived with this one, by type
        for rule in self.ctx.cfg.rules:
            if rule.document_types and dt.name not in rule.document_types:
                continue
            if rule.level == "line":
                for i, line in enumerate(ctx["lines"]):
                    flags += self._apply(rule, ctx, line, i)
            else:
                flags += self._apply(rule, ctx, None, None)
        return flags

    # ------------------------------------------------------------------ built-ins

    def confirmed_by_erp(self, doc: ExtractedDocument) -> set[str]:
        """Field paths whose value matched an ERP record deterministically (not via AI tie-break)."""
        out: set[str] = set()
        strategies = {(m.name, s.name): s for m in self.ctx.cfg.reference.matchers for s in m.strategies}
        for where, d in doc.match_details.items():
            if d.get("status") != "matched" or d.get("method") == "llm" or not d.get("strategy"):
                continue
            prefix, _, name = where.rpartition(".")
            s = strategies.get((name, d["strategy"]))
            if not s:
                continue
            for k in s.keys:
                if k.field.startswith("line.") and prefix:
                    out.add(f"{prefix}.{k.field[5:]}")
                elif k.field.startswith("header."):
                    out.add(".".join(k.field.split(".")[:2]))
        return out

    def important_fields(self, dt: DocumentType) -> set[str]:
        """Fields whose value reaches the ERP or drives a decision: exported columns,
        matcher keys and scopes, enrichment lookups and rules. Low confidence elsewhere is
        informational only, which keeps reviewers from drowning in flags."""
        paths: list[str] = []
        out = self.ctx.cfg.outputs.get(dt.name)
        if out:
            paths += [c.source for c in out.columns if c.source]
        for m in self.ctx.cfg.reference.matchers:
            for s in m.strategies:
                paths += [k.field for k in s.keys] + list(s.scope.values())
            for e in m.enrich:
                paths += list(e.where.values())
        for r in self.ctx.cfg.rules:
            paths += [p for p in (r.field, r.other_field, r.a, r.b, r.result, r.reference, r.scope_field) if p]
            paths += list(r.fields)
            for source in (*r.values.values(), r.expression or ""):
                paths += [f"header.{n}" for n in re.findall(r"header\.get\('([a-z0-9_]+)'", source)]
                paths += [f"line.{n}" for n in re.findall(r"line\.get\('([a-z0-9_]+)'", source)]
        return {".".join(p.split(".")[:2]) for p in paths if p.split(".")[0] in ("header", "line")}

    def _builtin(self, dt: DocumentType, doc: ExtractedDocument) -> list[Flag]:
        out: list[Flag] = []
        min_conf = self.ctx.cfg.review.min_field_confidence
        important = self.important_fields(dt)
        confirmed = self.confirmed_by_erp(doc)

        def check(fields, values, prefix):
            for f in fields:
                fv = values.get(f.name)
                path = f"{prefix}.{f.name}"
                if fv is None or is_empty(fv.value):
                    if f.required:
                        out.append(Flag(code=f"missing_{f.name}", severity="error", field=path, agent=self.name,
                                        message=f"Required field '{f.name}' was not found on the document"))
                    continue
                if f.type == "date" and _date(fv.value) is None:
                    out.append(Flag(code="invalid_date", severity="warning", field=path, agent=self.name,
                                    message=f"'{fv.value}' is not a valid date"))
                if fv.confidence < min_conf:
                    level = "header" if prefix == "header" else "line"
                    sev = "warning" if f.required or f"{level}.{f.name}" in important else "info"
                    note = ""
                    if path in confirmed:  # an exact ERP match on this value settles the doubt
                        sev, note = "info", " (confirmed by exact ERP match)"
                    out.append(Flag(code="low_confidence", severity=sev, field=path, agent=self.name,
                                    message=f"Low confidence ({fv.confidence:.0%}) reading '{fv.value}'{note}",
                                    details={"evidence": fv.evidence, "page": fv.page}))

        check(dt.header_fields, doc.header, "header")
        for i, line in enumerate(doc.lines):
            check(dt.line_item_fields, line, f"lines[{i}]")
        if dt.line_item_fields and not doc.lines:
            out.append(Flag(code="no_line_items", severity="error", agent=self.name,
                            message="No line items were found on the document"))
        return out

    # ------------------------------------------------------------------ rules

    def _apply(self, r: Rule, ctx: dict, line: dict | None, i: int | None) -> list[Flag]:
        def where(p: str | None) -> str | None:
            return f"lines[{i}].{p.split('.', 1)[1]}" if i is not None and p and p.startswith("line.") else p

        def flag(field: str | None, default_msg: str, **vals: Any) -> list[Flag]:
            if i is not None:
                default_msg = f"Line {i + 1}: {default_msg[0].lower() + default_msg[1:] if not default_msg[1:2].isupper() else default_msg}"
            msg = (r.message or default_msg).format_map(_Fmt(str, line=(i + 1) if i is not None else "", **{k: show(v) for k, v in vals.items()}))
            return [Flag(code=r.id, severity=r.severity, field=where(field) if field else None,
                         message=msg, agent=self.name, details={k: v for k, v in vals.items()})]

        get = lambda p: get_path(ctx, p, line) if p else None  # noqa: E731

        if r.type == "required":
            out = []
            for f in r.fields:
                if is_empty(get(f)):
                    out += flag(f, f"{label(f)} is missing", field_name=f)
            return out
        if r.type == "regex":
            v = get(r.field)
            if not is_empty(v) and not re.fullmatch(r.pattern or ".*", str(v)):
                return flag(r.field, f"{label(r.field)} '{v}' does not match the expected format", value=v)
            return []
        if r.type == "range":
            v = _num(get(r.field))
            if v is not None and ((r.min is not None and v < r.min) or (r.max is not None and v > r.max)):
                return flag(r.field, f"{label(r.field)} {show(v)} is outside the allowed range", value=v)
            return []
        if r.type == "date_not_past":
            d = _date(get(r.field))
            if d and d < self.ctx.today() - timedelta(days=r.grace_days):
                return flag(r.field, f"{label(r.field)} {d.isoformat()} is in the past", value=d.isoformat())
            return []
        if r.type == "date_order":
            a, b = _date(get(r.field)), _date(get(r.other_field))
            if a and b and a > b:
                return flag(r.field, f"{label(r.field)} {a} is after {label(r.other_field).lower()} {b}", value=a.isoformat(), other=b.isoformat())
            return []
        if r.type == "arithmetic":
            a, b, res = _num(get(r.a)), _num(get(r.b)), _num(get(r.result))
            if None not in (a, b, res) and not _close(a * b, res, r.tolerance_pct):
                return flag(r.result, f"{label(r.a)} times {label(r.b).lower()} is {a * b:,.2f}, but the document shows {res:,.2f}",
                            expected=round(a * b, 2), value=res)
            return []
        if r.type == "sum":
            total = _num(get(r.result))
            vals = [_num(get_path(ctx, r.field or "", ln)) for ln in ctx["lines"]]
            if total is not None and vals and None not in vals and not _close(sum(vals), total, r.tolerance_pct):
                return flag(r.result, f"The lines add up to {sum(vals):,.2f}, but {label(r.result).lower()} is {total:,.2f}",
                            expected=round(sum(vals), 2), value=total)
            return []
        if r.type == "reference_compare":
            v, ref = _num(get(r.field)), _num(get(r.reference))
            if v is not None and ref is not None and not _close(v, ref, r.tolerance_pct):
                diff = (v - ref) / ref * 100 if ref else 0.0
                return flag(r.field, f"{label(r.field)} is {show(v)}, your records say {show(ref)} ({diff:+.1f}%)",
                            value=v, reference=ref, diff_pct=round(diff, 2))
            return []
        if r.type == "duplicate":
            v = get(r.field)
            scope_v = get(r.scope_field) if r.scope_field else None
            if not is_empty(v) and self.ctx.already_exported(ctx.get("meta", {}).get("document_type", ""), r.field or "", v, r.scope_field, scope_v,
                                                                 ctx.get("meta", {}).get("job_id", "")):
                return flag(r.field, f"{label(r.field)} {v} was already sent: possible duplicate", value=v)
            return []
        if r.type == "coverage":
            want = {c: get(p) for c, p in r.where.items()}
            if any(is_empty(v) for v in want.values()):
                return []
            have = {norm_code(get_path(ctx, r.field or "", ln)) for ln in ctx["lines"]}
            out = []
            for row in self.ctx.refs.table(r.table or ""):
                if all(norm_code(row.get(c)) == norm_code(v) for c, v in want.items()) and norm_code(row.get(r.column)) not in have:
                    out += flag(None, f"{row.get(r.column)} is missing from this document", **{"missing": row.get(r.column), "row": row})
            return out
        if r.type == "packet_compare":
            return self._packet_compare(r, ctx, flag)
        if r.type == "expression":
            env = {"header": ctx["header"], "lines": ctx["lines"], "resolved": ctx["resolved"], "line": line, "meta": ctx.get("meta", {})}
            values: dict[str, Any] = {}
            try:
                for name, source in r.values.items():
                    values[name] = safe_eval(source, {**env, **values})
                ok = bool(safe_eval(r.expression or "True", {**env, **values}))
            except Exception as e:  # missing values etc. -> don't fail the document, report the rule
                return [Flag(code=r.id, severity="info", message=f"rule could not be evaluated: {e}", agent=self.name)]
            return [] if ok else flag(r.field, f"Rule {r.id} failed", **values)
        return []

    @staticmethod
    def _packet_compare(r: Rule, ctx: dict, flag: Any) -> list[Flag]:
        def read(doc: dict, path: str | None) -> Any:
            if path and path.startswith("line."):
                vals = [_num(get_path(doc, path, ln)) for ln in doc["lines"]]
                return round(sum(v for v in vals if v is not None), 6) if vals and None not in vals else None
            return get_path(doc, path or "")

        label = (r.other_document or "").replace("_", " ")
        others = ctx["packet"].get(r.other_document or "", [])
        if not others:
            if r.if_absent == "ignore":
                return []
            out = flag(None, f"No {label} arrived with this document")
            for f in out:
                f.severity = r.if_absent  # type: ignore[assignment]
                f.message = f"No {label} arrived with this document"
            return out
        mine = read(ctx, r.field)
        theirs = [v for v in (read(o, r.other_field or r.field) for o in others) if not is_empty(v)]
        if is_empty(mine) or not theirs:
            return []
        nums = [_num(v) for v in theirs]
        a = _num(mine)
        if r.aggregate == "sum" and None not in nums:
            theirs, nums = [sum(nums)], [sum(nums)]  # type: ignore[arg-type]
        numeric = a is not None and None not in nums and not isinstance(mine, str)
        ok = any(_close(a, n, r.tolerance_pct) for n in nums) if numeric else any(  # type: ignore[arg-type]
            norm_code(mine) == norm_code(v) for v in theirs)
        if ok:
            return []
        shown = ", ".join(f"{v:g}" if isinstance(v, float) else str(v) for v in theirs)
        me = f"{mine:g}" if isinstance(mine, float) else mine
        return flag(r.field, f"{(r.field or '').split('.')[-1].replace('_', ' ')} is {me} here but {shown} on the {label}",
                    value=mine, other=shown)
