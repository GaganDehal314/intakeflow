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
from ..reference import Candidate, MatchResult, enrich, run_matcher
from .base import AgentContext

SYSTEM = """You reconcile values read from business documents with a company's ERP
master data. For each case you get the values from the document and a shortlist of
ERP records. Choose the record that refers to the same real-world entity, or null if
none does. Consider abbreviations, typos, OCR errors (0/O, 1/I, 5/S), reordered
words, suite/unit differences, old vs new part numbers and pack-size suffixes.
Do not pick a record just because it is the closest: if a reasonable rep would call
the customer to confirm, return null or a confidence below 0.8."""

AI_ACCEPT = 0.80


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

    def run(self, doc: ExtractedDocument, meta: dict[str, Any]) -> list[Flag]:
        self.ctx.refs.ensure_fresh()
        flags: list[Flag] = []
        matchers = self.ctx.cfg.reference.matchers
        header_m = [m for m in matchers if m.level == "header"]
        line_m = [m for m in matchers if m.level == "line"]

        # ---- header level
        ctx = self._ctx(doc, meta)
        results: list[tuple[Matcher, int | None, MatchResult]] = []
        for m in header_m:
            r = run_matcher(self.ctx.refs, m, ctx)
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
        for i in range(len(doc.lines)):
            for m in line_m:
                ctx = self._ctx(doc, meta)
                results.append((m, i, run_matcher(self.ctx.refs, m, ctx, self._line(doc, i))))
        self._tiebreak(results, doc, meta)
        for m, i, r in results:
            flags += self._finish(m, r, doc, meta, i)
        return flags

    # ------------------------------------------------------------------ helpers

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
                for k in s.keys:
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
        for cid, m, i, r in cases:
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
            "candidates": [{"score": c.score, "strategy": c.strategy, "record": self._trim(c.row)} for c in r.candidates[:5]],
        }
        doc.match_details[where] = detail
        flags: list[Flag] = []
        sev_map = {"error": "error", "warning": "warning"}
        if r.status == "matched" and r.chosen:
            self._apply(m, r.chosen, target)
            if r.method == "llm":
                flags.append(Flag(code=f"{m.name}_ai_match", severity="warning", field=where, agent=self.name,
                                  message=f"{m.name} matched by AI judgement, please confirm: {r.reason}",
                                  details={"chosen": self._trim(r.chosen.row)}))
        elif r.status == "missing_input":
            if m.when_field_missing in sev_map:
                flags.append(Flag(code=f"{m.name}_missing", severity=sev_map[m.when_field_missing], field=where,
                                  agent=self.name, message=f"No data on the document to identify {m.name}"))
        elif r.status == "ambiguous":
            best = r.candidates[0]
            if not m.llm_tiebreak:
                self._apply(m, best, target)  # tentative: best guess, flagged for confirmation
            flags.append(Flag(code=f"{m.name}_uncertain", severity="warning" if not m.llm_tiebreak else sev_map.get(m.on_no_match, "warning"),
                              field=where, agent=self.name,
                              message=f"{m.name} uncertain ({r.reason}); best candidate scored {best.score:.2f}",
                              details={"candidates": detail["candidates"]}))
        else:  # no_match
            if m.on_no_match in sev_map:
                flags.append(Flag(code=f"{m.name}_not_found", severity=sev_map[m.on_no_match], field=where, agent=self.name,
                                  message=f"{m.name} not found in ERP reference data" + (f": {r.reason}" if r.reason else ""),
                                  details={"candidates": detail["candidates"]}))

        # enrichment
        ctx = self._ctx(doc, meta)
        line = self._line(doc, i) if i is not None else None
        failed = enrich(self.ctx.refs, m, ctx, line, target)
        for msg in failed:
            flags.append(Flag(code=f"{m.name}_lookup_failed", severity="warning", field=where, agent=self.name,
                              message=msg))
        return flags
