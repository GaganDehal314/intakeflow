"""Accuracy evaluation against a labeled document set.

Used for regression testing the harness and, during a client pilot, to
measure accuracy on the client's own samples: each case lists a file (or the
files of one email, or only its `body`) and the values the ERP records should have ended up with.

    intakeflow eval -c config.yaml --cases cases.yaml [--provider claude_code]

A file that holds several documents lists them under `expect.documents`, in
order. `as_of: 2026-12-22` at the top of the case file fixes "today" for date
rules, so a set does not go stale. `line_key: item_no` pairs long line lists by
that field instead of by position.

Every run uses a fresh job store and export folder under the output directory,
so results never depend on earlier runs.

Besides accuracy the report shows what a client cares about:
- no edits needed:  documents whose every checked value was right
- straight through: documents exported without a person
- silent errors:    documents exported without a person that had a wrong value.
  This is the number that has to be zero.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

from .config import load_config
from .models import Attachment, InboundMessage, Job, get_path, is_empty


@dataclass
class Check:
    name: str
    expected: Any
    actual: Any
    ok: bool
    value: bool = False  # a value read from the document (as opposed to a status or flag)


@dataclass
class DocumentResult:
    document_type: str
    status: str
    checks: list[Check] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    warnings: int = 0
    infos: int = 0
    error: str | None = None
    usage: dict = field(default_factory=dict)

    @property
    def values_right(self) -> bool:
        return not self.error and all(c.ok for c in self.checks if c.value)

    @property
    def silent_error(self) -> bool:
        return self.status == "exported" and not self.values_right


@dataclass
class CaseResult:
    id: str
    file: str
    seconds: float = 0.0
    documents: list[DocumentResult] = field(default_factory=list)
    extra: list[Check] = field(default_factory=list)
    error: str | None = None

    @property
    def checks(self) -> list[Check]:
        return self.extra + [c for d in self.documents for c in d.checks]

    @property
    def passed(self) -> int:
        return sum(c.ok for c in self.checks)

    @property
    def ok(self) -> bool:
        return bool(self.checks) and self.passed == len(self.checks) and not self.error


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return " ".join(v.split()).upper()
    return v


def same(expected: Any, actual: Any) -> bool:
    if expected is None:
        return is_empty(actual)
    if is_empty(actual):
        return False
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    try:
        e, a = float(expected), float(actual)
        return abs(e - a) <= 1e-6 * max(1.0, abs(e))
    except (TypeError, ValueError):
        pass
    return _norm(str(expected)) == _norm(str(actual))


def evaluate_document(job: Job, exp: dict[str, Any]) -> DocumentResult:
    codes = sorted({f.code for f in job.flags if f.severity != "info"})
    res = DocumentResult(
        document_type=job.document_type or "none", status=job.status, flags=codes,
        warnings=sum(f.severity == "warning" for f in job.flags), infos=sum(f.severity == "info" for f in job.flags),
        error=job.error.splitlines()[0] if job.error else None, usage=job.meta.get("llm_usage", {}))

    if "document_type" in exp:
        res.checks.append(Check("document_type", exp["document_type"], job.document_type, exp["document_type"] == job.document_type))
    want = exp.get("status")
    if want is not None:
        ok = job.status in want if isinstance(want, list) else job.status == want
        res.checks.append(Check("status", want, job.status, ok))

    ctx = job.document.to_plain() if job.document else {"header": {}, "lines": [], "resolved": {}}
    for p, v in (exp.get("fields") or {}).items():
        a = get_path(ctx, p)
        res.checks.append(Check(p, v, a, same(v, a), value=True))

    lines = exp.get("lines")
    if lines is not None:
        res.checks.append(Check("line_count", len(lines), len(ctx["lines"]), len(lines) == len(ctx["lines"]), value=True))
        key, left = exp.get("line_key"), list(ctx["lines"])
        for i, ln in enumerate(lines):
            if key and key in ln:  # one missed line must not make every line after it look wrong
                actual_line = next((a for a in left if same(ln[key], get_path({}, "line." + key, a))), {})
                left = [a for a in left if a is not actual_line]
            else:
                actual_line = ctx["lines"][i] if i < len(ctx["lines"]) else {}
            for p, v in ln.items():
                a = get_path({}, "line." + p, actual_line)
                res.checks.append(Check(f"lines[{i}].{p}", v, a, same(v, a), value=True))

    for code in exp.get("flags_include", []) or []:
        res.checks.append(Check(f"flag:{code}", "present", code in codes, code in codes))
    for code in exp.get("flags_exclude", []) or []:
        res.checks.append(Check(f"no_flag:{code}", "absent", code not in codes, code not in codes))
    return res


def case_files(case: dict) -> list[str]:
    """The files of a case. An order typed into the mail itself has none."""
    return case.get("files") or ([case["file"]] if case.get("file") else [])


def evaluate_case(pipeline: Any, case: dict, base: Path) -> CaseResult:
    files = [base / f for f in case_files(case)]
    label = ", ".join(f.name for f in files) or "email"
    res = CaseResult(id=case.get("id", label), file=label)
    exp = case.get("expect", {})
    expected = exp.get("documents") or [exp]
    t0 = time.time()
    try:
        jobs = pipeline.process_message(InboundMessage(
            source="upload", message_id=res.id, sender=case.get("sender", ""), subject=case.get("subject", "") or label,
            received_at=datetime.combine(pipeline.ctx.as_of or date.today(), datetime.min.time(), UTC),  # the same prompt on every run
            body=case.get("body", ""), attachments=[Attachment.from_path(f) for f in files]))
    except Exception as e:  # pragma: no cover - surfaced in the report
        res.error = f"{type(e).__name__}: {e}"
        return res
    res.seconds = round(time.time() - t0, 1)
    if not jobs:
        res.error = "no job created (unsupported file or already processed)"
        return res
    if len(jobs) != len(expected) or len(expected) > 1:
        res.extra.append(Check("documents_found", len(expected), len(jobs), len(expected) == len(jobs)))
    todo = list(jobs)
    for e in expected:  # pair by type first, so one missed document does not spoil the rest
        job = next((j for j in todo if "document_type" not in e or j.document_type == e["document_type"]), None)
        if job is None:
            res.extra.append(Check(e.get("document_type", "document"), "present", "not found", False, value=True))
            continue
        todo.remove(job)
        res.documents.append(evaluate_document(job, e))
    return res


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    """Totals, and the same per document type."""

    def block(docs: list[DocumentResult]) -> dict[str, Any]:
        real = [d for d in docs if d.status != "ignored"]
        values = [c for d in docs for c in d.checks if c.value]
        costs = [d.usage.get("cost_usd") for d in docs]
        out = {
            "documents": len(docs),
            "values_checked": len(values),
            "values_right": sum(c.ok for c in values),
            "no_edits_needed": sum(d.values_right for d in real),
            "straight_through": sum(d.status == "exported" for d in real),
            "silent_errors": sum(d.silent_error for d in real),
            "documents_read": len(real),
        }
        for k in ("calls", "input_tokens", "output_tokens", "cache_read_tokens"):
            out[k] = sum(d.usage.get(k, 0) for d in docs)
        out["cost_usd"] = round(sum(costs), 4) if costs and None not in costs else None
        return out

    docs = [d for r in results for d in r.documents]
    types = sorted({d.document_type for d in docs})
    return {"all": block(docs), "by_type": {t: block([d for d in docs if d.document_type == t]) for t in types}}


def run_eval(config: Path, cases_file: Path, out_dir: Path, provider: str | None = None, only: str | None = None,
             record: Path | None = None, replay: Path | None = None) -> dict:
    from .llm import build_llm
    from .orchestrator import Pipeline
    from .recordings import Recorder, Replayer, TopUp

    cfg = load_config(config)
    run_dir = out_dir / time.strftime("%Y%m%d-%H%M%S")
    cfg.storage.data_dir = str((run_dir / "data").resolve())
    cfg.storage.database_url = None
    for out in cfg.outputs.values():
        for d in out.destinations:
            d.type, d.path = "folder", str((run_dir / "exports").resolve())
    if provider:
        cfg.agents.provider = provider  # type: ignore[assignment]
    llm: Any
    if record and replay:
        llm = TopUp(build_llm(cfg.agents), replay)
    else:
        llm = Replayer.load(replay) if replay else Recorder(build_llm(cfg.agents))
    pipeline = Pipeline(cfg, llm=llm, connectors=[])

    spec = yaml.safe_load(cases_file.read_text())
    if spec.get("as_of"):
        pipeline.ctx.as_of = date.fromisoformat(str(spec["as_of"]))
    results: list[CaseResult] = []
    for case in spec["cases"]:
        if only and only not in str(case.get("id", case.get("file"))):
            continue
        llm.case = str(case.get("id", case.get("file")))
        r = evaluate_case(pipeline, case, cases_file.parent)
        results.append(r)
        status = ", ".join(d.status for d in r.documents)
        print(f"{'OK ' if r.ok else '!! '}{r.id:38} {status:28} {r.passed}/{len(r.checks)} checks  {r.seconds}s"
              + (f"  error: {r.error}" if r.error else ""), flush=True)
        for c in r.checks:
            if not c.ok:
                print(f"      expected {c.name} = {c.expected!r}, got {c.actual!r}", flush=True)
        for d in r.documents:
            if d.error:
                print(f"      {d.document_type}: {d.error}", flush=True)

    if record and isinstance(llm, Recorder):
        llm.save(record)
    total = sum(len(r.checks) for r in results)
    passed = sum(r.passed for r in results)
    report = {
        "config": str(config),
        "provider": "replay" if replay and not record else cfg.agents.provider,
        "model": cfg.agents.extractor.model,
        "cases": len(results),
        "cases_fully_correct": sum(r.ok for r in results),
        "checks": total,
        "checks_passed": passed,
        "accuracy": round(passed / total, 4) if total else None,
        "seconds": round(sum(r.seconds for r in results), 1),
        "summary": summarize(results),
        "results": [asdict(r) for r in results],
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.json").write_text(json.dumps(report, indent=2, default=str))
    (run_dir / "report.md").write_text(_markdown(report))
    s = report["summary"]["all"]
    print(f"\n{passed}/{total} checks passed ({passed / max(total, 1):.1%}); "
          f"{report['cases_fully_correct']}/{len(results)} cases fully correct; {s['silent_errors']} silent errors. "
          f"Report: {run_dir / 'report.md'}")
    return report


def _markdown(rep: dict) -> str:
    out = [f"# Evaluation report\n\n`{rep['provider']}` · `{rep['model']}` · {rep['checks_passed']}/{rep['checks']} checks "
           f"({rep['accuracy'] or 0:.1%}) · {rep['cases_fully_correct']}/{rep['cases']} cases fully correct · {rep['seconds']}s\n",
           "| Document type | Documents | Values right | No edits needed | Straight through | Silent errors | Tokens in / out / cached | Est. cost |",
           "|---|---|---|---|---|---|---|---|"]
    for name, b in [*rep["summary"]["by_type"].items(), ("**all**", rep["summary"]["all"])]:
        n = b["documents_read"]
        cost = "" if b["cost_usd"] is None else f"${b['cost_usd']:.3f}"
        out.append(f"| {name} | {b['documents']} | {b['values_right']}/{b['values_checked']} | {b['no_edits_needed']}/{n} | "
                   f"{b['straight_through']}/{n} | {b['silent_errors']} | {b['input_tokens']:,} / {b['output_tokens']:,} / {b['cache_read_tokens']:,} | {cost} |")
    out += ["\n| Case | Document | Status | Checks | Warnings | Info | Error/warning codes |", "|---|---|---|---|---|---|---|"]
    for r in rep["results"]:
        for d in r["documents"]:
            out.append(f"| {r['id']} | {d['document_type']} | {d['status']} | {sum(c['ok'] for c in d['checks'])}/{len(d['checks'])} | "
                       f"{d['warnings']} | {d['infos']} | {', '.join(d['flags'])} |")
    every = [(r["id"], c) for r in rep["results"] for c in r["extra"] + [c for d in r["documents"] for c in d["checks"]]]
    misses = [(i, c) for i, c in every if not c["ok"]]
    if misses:
        out += ["\n## Misses\n", "| Case | Check | Expected | Got |", "|---|---|---|---|"]
        out += [f"| {i} | {c['name']} | {c['expected']} | {c['actual']} |" for i, c in misses]
    errors = [(r["id"], e) for r in rep["results"] for e in [r["error"], *(d["error"] for d in r["documents"])] if e]
    if errors:
        out += ["\n## Errors\n"] + [f"- {i}: {e}" for i, e in errors]
    return "\n".join(out) + "\n"
