"""Accuracy evaluation against a labeled document set.

Used for regression testing the harness and, during a client pilot, to
measure accuracy on the client's own samples: each case lists a document and
the values the ERP order should have ended up with.

    intakeflow eval -c config.yaml --cases cases.yaml [--provider claude_code]

Every run uses a fresh job store and export folder under the output directory,
so results never depend on earlier runs.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .config import load_config
from .models import get_path, is_empty


@dataclass
class Check:
    name: str
    expected: Any
    actual: Any
    ok: bool


@dataclass
class CaseResult:
    id: str
    file: str
    status: str = ""
    seconds: float = 0.0
    checks: list[Check] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    warnings: int = 0
    infos: int = 0
    error: str | None = None
    usage: dict = field(default_factory=dict)

    @property
    def passed(self) -> int:
        return sum(c.ok for c in self.checks)


def _norm(v: Any) -> Any:
    if isinstance(v, str):
        return " ".join(v.split()).upper()
    return v


def same(expected: Any, actual: Any) -> bool:
    if expected is None:
        return is_empty(actual)
    if is_empty(actual):
        return False
    try:
        e, a = float(expected), float(actual)
        return abs(e - a) <= 1e-6 * max(1.0, abs(e))
    except (TypeError, ValueError):
        pass
    return _norm(str(expected)) == _norm(str(actual))


def evaluate_case(pipeline, case: dict, base: Path) -> CaseResult:
    path = base / case["file"]
    res = CaseResult(id=case.get("id", case["file"]), file=case["file"])
    exp = case.get("expect", {})
    t0 = time.time()
    try:
        jobs = pipeline.process_file(path, sender=case.get("sender", ""), subject=case.get("subject", ""),
                                     body=case.get("body", ""))
    except Exception as e:  # pragma: no cover - surfaced in the report
        res.error = f"{type(e).__name__}: {e}"
        return res
    res.seconds = round(time.time() - t0, 1)
    if not jobs:
        res.error = "no job created (unsupported file or already processed)"
        return res
    job = jobs[0]
    res.status = job.status
    res.flags = sorted({f.code for f in job.flags if f.severity != "info"})
    res.warnings = sum(f.severity == "warning" for f in job.flags)
    res.infos = sum(f.severity == "info" for f in job.flags)
    res.usage = job.meta.get("llm_usage", {})
    if job.error:
        res.error = job.error.splitlines()[0]

    want = exp.get("status")
    if want is not None:
        ok = job.status in want if isinstance(want, list) else job.status == want
        res.checks.append(Check("status", want, job.status, ok))

    ctx = job.document.to_plain() if job.document else {"header": {}, "lines": [], "resolved": {}}
    for p, v in (exp.get("fields") or {}).items():
        a = get_path(ctx, p)
        res.checks.append(Check(p, v, a, same(v, a)))

    lines = exp.get("lines")
    if lines is not None:
        res.checks.append(Check("line_count", len(lines), len(ctx["lines"]), len(lines) == len(ctx["lines"])))
        for i, ln in enumerate(lines):
            actual_line = ctx["lines"][i] if i < len(ctx["lines"]) else {}
            for p, v in ln.items():
                a = get_path({}, "line." + p, actual_line)
                res.checks.append(Check(f"lines[{i}].{p}", v, a, same(v, a)))

    for code in exp.get("flags_include", []) or []:
        res.checks.append(Check(f"flag:{code}", "present", code in res.flags, code in res.flags))
    for code in exp.get("flags_exclude", []) or []:
        res.checks.append(Check(f"no_flag:{code}", "absent", code not in res.flags, code not in res.flags))
    return res


def run_eval(config: Path, cases_file: Path, out_dir: Path, provider: str | None = None) -> dict:
    from .orchestrator import Pipeline

    cfg = load_config(config)
    run_dir = out_dir / time.strftime("%Y%m%d-%H%M%S")
    cfg.storage.data_dir = str((run_dir / "data").resolve())
    for out in cfg.outputs.values():
        for d in out.destinations:
            d.type, d.path = "folder", str((run_dir / "exports").resolve())
    if provider:
        cfg.agents.provider = provider  # type: ignore[assignment]
    pipeline = Pipeline(cfg, connectors=[])

    spec = yaml.safe_load(cases_file.read_text())
    results = []
    for case in spec["cases"]:
        r = evaluate_case(pipeline, case, cases_file.parent)
        results.append(r)
        mark = "OK " if r.checks and r.passed == len(r.checks) and not r.error else "!! "
        print(f"{mark}{r.id:34} {r.status:13} {r.passed}/{len(r.checks)} checks  {r.warnings}w/{r.infos}i  {r.seconds}s" + (f"  error: {r.error}" if r.error else ""))
        for c in r.checks:
            if not c.ok:
                print(f"      expected {c.name} = {c.expected!r}, got {c.actual!r}")

    total = sum(len(r.checks) for r in results)
    passed = sum(r.passed for r in results)
    report = {
        "config": str(config),
        "provider": cfg.agents.provider,
        "cases": len(results),
        "cases_fully_correct": sum(1 for r in results if r.checks and r.passed == len(r.checks) and not r.error),
        "checks": total,
        "checks_passed": passed,
        "accuracy": round(passed / total, 4) if total else None,
        "results": [asdict(r) for r in results],
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.json").write_text(json.dumps(report, indent=2, default=str))
    (run_dir / "report.md").write_text(_markdown(report))
    print(f"\n{passed}/{total} checks passed ({report['accuracy']:.1%}); "
          f"{report['cases_fully_correct']}/{len(results)} documents fully correct. Report: {run_dir / 'report.md'}")
    return report


def _markdown(rep: dict) -> str:
    out = [f"# Evaluation report\n\nProvider: `{rep['provider']}` · {rep['checks_passed']}/{rep['checks']} checks "
           f"({rep['accuracy']:.1%}) · {rep['cases_fully_correct']}/{rep['cases']} documents fully correct\n",
           "| Case | Status | Checks | Time | Warnings | Info | Error/warning codes |", "|---|---|---|---|---|---|---|"]
    for r in rep["results"]:
        n = len(r["checks"])
        p = sum(c["ok"] for c in r["checks"])
        out.append(f"| {r['id']} | {r['status']} | {p}/{n} | {r['seconds']}s | {r['warnings']} | {r['infos']} | {', '.join(r['flags'])} |")
    misses = [(r["id"], c) for r in rep["results"] for c in r["checks"] if not c["ok"]]
    if misses:
        out += ["\n## Misses\n", "| Case | Check | Expected | Got |", "|---|---|---|---|"]
        out += [f"| {i} | {c['name']} | {c['expected']} | {c['actual']} |" for i, c in misses]
    errors = [(r["id"], r["error"]) for r in rep["results"] if r["error"]]
    if errors:
        out += ["\n## Errors\n"] + [f"- {i}: {e}" for i, e in errors]
    return "\n".join(out) + "\n"
