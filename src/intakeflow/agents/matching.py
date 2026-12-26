"""Matching agent: cross-references extracted data with ERP master data.

1. Deterministic scorer runs every configured matcher (cheap, explainable).
2. Cases that are ambiguous (top candidates too close or below the accept
   threshold) are batched into ONE LLM call per level (header, then lines), where
   the model chooses among the shortlisted rows or says none fit.
3. Enrichments pull more ERP data for the chosen rows (base UOM, list/contract
   price, default warehouse ...), which validation rules then compare against.

Header matchers run first because line matching is usually scoped by them
(e.g. customer part numbers are per customer).
"""

from __future__ import annotations

import json
from typing import Any

from ..config import Matcher
from ..llm import nullable, strict_object, text_block
from ..models import ExtractedDocument, Flag, get_path, is_empty
from ..reference import Candidate, MatchResult, applies, enrich, norm_code, norm_text, run_matcher
from .base import AgentContext

SYSTEM = """You reconcile values read from business documents with a company's ERP
master data. For each case you get the values from the document and a shortlist of
ERP records. Choose the record that refers to the same real-world entity, or null if
none does. Consider abbreviations, typos, OCR errors (0/O, 1/I, 5/S), reordered
words, suite/unit differences, old vs new part numbers and pack-size suffixes.
Do not pick a record just because it is the closest: if a reasonable rep would call
the customer to confirm, return null or a confidence below 0.8."""

AI_ACCEPT = 0.80


def alias_value(v: Any) -> str:
    """The form a value is remembered in, so spacing, case and punctuation don't matter."""
    if isinstance(v, dict):
        v = " ".join(str(v.get(k) or "") for k in ("line1", "city", "state", "postal_code"))
    return norm_text(v)


def alias_scope(m: Matcher, ctx: dict[str, Any], line: dict[str, Any] | None) -> str | None:
    """Whom the alias belongs to, e.g. one customer. None when that is not known yet."""
    parts = []
    for col, path in sorted(m.alias_scope().items()):
        v = get_path(ctx, path, line)
        if is_empty(v):
            return None
        parts.append(f"{col}={norm_code(v)}")
    return ";".join(parts)


def row_identity(m: Matcher, row: dict[str, Any]) -> dict[str, Any]:
    """The columns that identify a record of this matcher's table."""
    return {c: row.get(c) for c in m.pick_strategy().set.values() if not c.startswith("=")}


class MatchingAgent:
    name = "matcher"

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx
        self.schema = strict_object(
            {
                "decisions": {
                    "type": "array",
                    "items": strict_object(
                        {
                            "case_id": {"type": "string"},
                            "choice": nullable({"type": "integer"}),
                            "confidence": {"type": "number"},
                            "reason": {"type": "string"},
                        }
                    ),
                }
            }
        )

    # ------------------------------------------------------------------ public

    def run(self, doc: ExtractedDocument, meta: dict[str, Any], overrides: dict[str, Any] | None = None) -> list[Flag]:
        overrides = overrides or {}
        self.ctx.refs.ensure_fresh()
        flags: list[Flag] = []
        matchers = self.ctx.cfg.reference.matchers
        header_m = [m for m in matchers if m.level == "header"]
        line_m = [m for m in matchers if m.level == "line"]

        # ---- header level
        ctx = self._ctx(doc, meta)
        results: list[tuple[Matcher, int | None, MatchResult]] = []
        for m in header_m:
            r = self._match(m, m.name, ctx, None, overrides)
            results.append((m, None, r))
            # Make a confident result visible to later header matchers (e.g. ship-to scoped by customer).
            if r.status == "matched" and r.chosen:
                self._apply(m, r.chosen, doc.resolved)
                ctx = self._ctx(doc, meta)
        self._tiebreak(results, doc, meta)
        for m, _, r in results:
            flags += self._finish(m, r, doc, meta, None)

        # ---- line level
        results = []
        ctx = self._ctx(doc, meta)  # once: nothing below changes the header, and a list can have thousands of lines
        for i in range(len(doc.lines)):
            for m in line_m:
                results.append((m, i, self._match(m, f"lines[{i}].{m.name}", ctx, self._line(doc, i), overrides)))
        self._tiebreak(results, doc, meta)
        for m, i, r in results:
            flags += self._finish(m, r, doc, meta, i)
        return flags

    # ------------------------------------------------------------------ helpers

    def _known_row(self, m: Matcher, saved: dict[str, Any]) -> Candidate | None:
        """The current version of a record someone chose earlier, if it still exists."""
        strat = m.pick_strategy()
        want = {c: v for c, v in (saved.get("row") or {}).items() if not is_empty(v)}
        if saved.get("table") != strat.table or not want:
            return None
        first = next(iter(want))
        for row in self.ctx.refs.lookup(strat.table, first, want[first]):
            if all(norm_code(row.get(c)) == norm_code(v) for c, v in want.items()):
                return Candidate(strat.name, strat.table, row, 1.0)
        return None

    def _find(self, m: Matcher, ctx: dict[str, Any], line: dict[str, Any] | None) -> MatchResult:
        """The record the ERP data points to. Replaced where records need more than a comparison of wording (parts_matching)."""
        return run_matcher(self.ctx.refs, m, ctx, line)

    def _match(self, m: Matcher, where: str, ctx: dict[str, Any], line: dict[str, Any] | None,
               overrides: dict[str, Any]) -> MatchResult:
        # 1. a reviewer chose the record for this document
        if where in overrides:
            c = self._known_row(m, overrides[where])
            if c:
                return MatchResult(m.name, "matched", c, [c], method="reviewer",
                                   reason=f"chosen by {overrides[where].get('by', 'reviewer')}")
        result = self._find(m, ctx, line)
        # 2. a reviewer taught us this value earlier
        if m.learn:
            scope = alias_scope(m, ctx, line)
            for f in m.alias_fields() if scope is not None else []:
                v = get_path(ctx, f, line)
                if is_empty(v):
                    continue
                known = self.ctx.find_learned(m.name, f, alias_value(v), scope or "")
                c = self._known_row(m, known) if known else None
                if known and c:
                    clash = ""
                    if result.status == "matched" and result.chosen and row_identity(m, result.chosen.row) != row_identity(m, c.row) \
                            and result.chosen.table == c.table:
                        clash = " but the ERP data points to another record"
                    return MatchResult(m.name, "matched", c, [c, *result.candidates][:5], method="learned",
                                       reason=f"learned from {known.get('by', 'a reviewer')}{clash}", learned_id=known["id"])
        return result

    @staticmethod
    def _ctx(doc: ExtractedDocument, meta: dict[str, Any]) -> dict[str, Any]:
        plain = doc.to_plain()
        plain["meta"] = meta
        return plain

    @staticmethod
    def _line(doc: ExtractedDocument, i: int) -> dict[str, Any]:
        line = {k: v.value for k, v in doc.lines[i].items()}
        line["resolved"] = doc.line_resolved[i]
        return line

    @staticmethod
    def _apply(m: Matcher, c: Candidate, target: dict[str, Any]) -> None:
        strat = next(s for s in m.strategies if s.name == c.strategy)
        for dst, col in strat.set.items():
            target[dst] = col[1:] if col.startswith("=") else c.row.get(col)

    def _tiebreak(self, results: list[tuple[Matcher, int | None, MatchResult]], doc: ExtractedDocument, meta: dict) -> None:
        cases = []
        for n, (m, i, r) in enumerate(results):
            if r.status == "ambiguous" and m.llm_tiebreak and r.candidates:
                cases.append((f"c{n}", m, i, r))
        if not cases:
            return
        ctx = self._ctx(doc, meta)
        blocks = []
        for cid, m, i, r in cases:
            line = self._line(doc, i) if i is not None else None
            inputs = {}
            for s in m.strategies:
                for k in s.keys if applies(s, ctx, line) else []:
                    v = get_path(ctx, k.field, line)
                    if not is_empty(v):
                        inputs[k.field] = v
            if line is not None:  # a little line context helps (description, uom, price)
                inputs["line_context"] = {k: v for k, v in line.items() if k != "resolved" and not is_empty(v)}
            cands = [{"choice": j, "table": c.table, "record": self._trim(c.row), "score": c.score} for j, c in enumerate(r.candidates)]
            label = m.name + (f" (line {i + 1})" if i is not None else "")
            blocks.append(
                f"CASE {cid}: match {label}\nDocument values: {json.dumps(inputs, default=str)}\n"
                f"Candidates:\n{json.dumps(cands, default=str, indent=1)}"
            )
        out = self.ctx.llm.structured(
            task="match",
            agent=self.ctx.cfg.agents.matcher,
            system=SYSTEM,
            content=[text_block("\n\n".join(blocks) + f"\n\nDecide all {len(cases)} cases.")],
            schema=self.schema,
        )
        decided = {d["case_id"]: d for d in out.get("decisions", [])}
        for cid, _, _, r in cases:
            d = decided.get(cid)
            if not d:
                continue
            choice = d.get("choice")
            if choice is not None and 0 <= choice < len(r.candidates) and d["confidence"] >= AI_ACCEPT:
                r.status, r.chosen, r.method = "matched", r.candidates[choice], "llm"
                r.reason = d["reason"]
            else:
                r.status = "no_match" if choice is None else "ambiguous"
                r.reason = d["reason"]

    @staticmethod
    def _trim(row: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in row.items() if not is_empty(v)}

    def _finish(self, m: Matcher, r: MatchResult, doc: ExtractedDocument, meta: dict, i: int | None) -> list[Flag]:
        target = doc.resolved if i is None else doc.line_resolved[i]
        where = m.name if i is None else f"lines[{i}].{m.name}"
        detail = {
            "status": r.status,
            "strategy": r.chosen.strategy if r.chosen else None,
            "method": r.method,
            "reason": r.reason,
            "learned_id": r.learned_id,
            "chosen": self._trim(r.chosen.row) if r.chosen else None,
            "candidates": [{"score": c.score, "strategy": c.strategy, "record": self._trim(c.row)} for c in r.candidates[:5]],
        }
        doc.match_details[where] = detail
        flags: list[Flag] = []
        ctx = self._ctx(doc, meta)
        line = self._line(doc, i) if i is not None else None
        what = m.name.replace("_", " ").replace("po ", "PO ")
        given = next((alias_value(v) if isinstance(v, dict) else str(v) for f in m.alias_fields()
                      if not is_empty(v := get_path(ctx, f, line))), "")

        def say(text: str) -> str:
            return f"Line {i + 1}: {text}" if i is not None else text[0].upper() + text[1:]

        sev_map = {"error": "error", "warning": "warning"}
        if r.status == "matched" and r.chosen:
            self._apply(m, r.chosen, target)
            if r.method == "llm":
                flags.append(Flag(code=f"{m.name}_ai_match", severity="warning", field=where, agent=self.name,
                                  message=say(f"please confirm the {what} the AI picked: {r.reason}"),
                                  details={"chosen": self._trim(r.chosen.row)}))
            elif r.method == "learned" and " but " in r.reason:
                flags.append(Flag(code=f"{m.name}_learned_conflict", severity="warning", field=where, agent=self.name,
                                  message=say(f"{what} was {r.reason}; check which is right"),
                                  details={"chosen": self._trim(r.chosen.row)}))
        elif r.status == "missing_input":
            if m.when_field_missing in sev_map:
                flags.append(Flag(code=f"{m.name}_missing", severity=sev_map[m.when_field_missing], field=where,
                                  agent=self.name, message=say(f"nothing on the document says which {what} this is")))
        elif r.status == "ambiguous":
            best = r.candidates[0]
            if not m.llm_tiebreak:
                self._apply(m, best, target)  # tentative: best guess, flagged for confirmation
            flags.append(Flag(code=f"{m.name}_uncertain", severity="warning" if not m.llm_tiebreak else sev_map.get(m.on_no_match, "warning"),
                              field=where, agent=self.name,
                              message=say(f"several records could be the {what}" + (f' "{given[:80]}"' if given else "")),
                              details={"candidates": detail["candidates"]}))
        else:  # no_match
            if m.on_no_match in sev_map:
                flags.append(Flag(code=f"{m.name}_not_found", severity=sev_map[m.on_no_match], field=where, agent=self.name,
                                  message=say(f"no {what} in your records matches" + (f' "{given[:80]}"' if given else " this document")),
                                  details={"candidates": detail["candidates"]}))

        # enrichment
        failed = enrich(self.ctx.refs, m, ctx, line, target)
        for msg in failed:
            flags.append(Flag(code=f"{m.name}_lookup_failed", severity="warning", field=where, agent=self.name,
                              message=msg))
        return flags
