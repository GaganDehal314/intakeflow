"""The cost benchmark: which model reads which document, at what cost, and is it right?

    python eval/cost/bench.py fetch              # the public documents (not kept in this repository)
    python eval/cost/bench.py ask full           # write the requests of a stage to eval/cost/requests/
    python eval/cost/bench.py run full           # answer them (needs a signed-in Claude Code, or --provider anthropic)
    python eval/cost/bench.py ask short          # needs the answers of `full`: templates are learned from them
    python eval/cost/bench.py run short
    python eval/cost/bench.py ask fresh          # the 40 documents that were drawn after the checks were fixed
    python eval/cost/bench.py run fresh
    python eval/cost/bench.py score              # no model needed: replays the kept answers

Stages: `full` sends today's prompt (page images, evidence and confidence for every value) to each model.
`short` sorts first, then sends the text or scan with the form's template and asks for the values alone.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import yaml

from intakeflow.agents import ClassifierAgent, ExtractionAgent, TriageAgent
from intakeflow.agents.base import AgentContext
from intakeflow.config import AgentModel, DocumentType, TenantConfig, load_config
from intakeflow.llm import Usage
from intakeflow.models import Attachment, InboundMessage
from intakeflow.pdf import clean_pdf, inspect_pages

ROOT = Path(__file__).parent
REPO = ROOT.parent.parent
TEMPLATES = REPO / "src/intakeflow/templates"
OPUS, SONNET, HAIKU = "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"
MODELS = {"opus": OPUS, "sonnet": SONNET, "haiku": HAIKU}
VRDU = "https://github.com/google-research-datasets/vrdu"
VRDU_COMMIT = "04a4df7ac5cc694e51c48115c03fe428f0e240cc"


# ------------------------------------------------------------------ documents

def fetch() -> None:
    """The chosen files of Google's VRDU ad-buy forms: public filings, labeled by hand. Only these files are downloaded."""
    here = ROOT / "vrdu"
    git = lambda *a: subprocess.run(["git", "-C", str(here), "-c", "gc.auto=0", *a], check=True)  # noqa: E731
    if not (here / ".git").exists():
        here.mkdir(exist_ok=True)
        git("init", "-q")
        git("remote", "add", "origin", VRDU)
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
    names = [n for part in json.loads((ROOT / "vrdu.json").read_text()).values() for form in part.values() for n in form]
    git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", VRDU_COMMIT)
    git("checkout", "-q", VRDU_COMMIT, "--", "ad-buy-form/main/dataset.jsonl.gz", *[f"ad-buy-form/main/pdfs/{n}" for n in names])
    print(len(names), "public documents")


LABELS = {"contract_num": "contract_number", "flight_from": "flight_start", "flight_to": "flight_end", "property": "station", "program_desc": "program",
          "program_start_date": "start_date", "program_end_date": "end_date", "sub_amount": "amount"}


def _vrdu() -> dict[str, dict]:
    """Every label is a list of the texts the annotators marked: a value printed twice may be printed in two ways."""
    main = ROOT / "vrdu/ad-buy-form/main"
    if not main.exists():
        return {}
    parts = json.loads((ROOT / "vrdu.json").read_text())
    chosen = {n: (form, f"{form}_{i + 1}", "learn" if form != "long" and i < 3 else "test") for form, ns in parts["benchmark"].items() for i, n in enumerate(ns)}
    chosen |= {n: (form, f"{form}_t{i + 1}", "tune") for form, ns in parts["tuning"].items() for i, n in enumerate(ns)}
    chosen |= {n: ("", f"fresh_{i + 1}", "fresh") for i, n in enumerate(parts["fresh"]["any"])}
    out = {}
    with gzip.open(main / "dataset.jsonl.gz", "rt") as f:
        for row in map(json.loads, f):
            if row["filename"] not in chosen:
                continue
            form, name_, part = chosen[row["filename"]]
            header, lines = {}, []
            for name, spans in row["annotations"]:
                if isinstance(name, str):
                    header[LABELS.get(name, name)] = [s[0].strip() for s in spans]
                    continue
                for group in spans:
                    cells = group if isinstance(group[0], list) else [group]
                    lines.append({"at": min((c[1][0], c[1][2]) for c in cells), **{LABELS.get(n, n): c[0].strip() for n, c in zip(name, cells)}})
            lines.sort(key=lambda x: x["at"])
            out[name_] = {"file": f"vrdu/ad-buy-form/main/pdfs/{row['filename']}", "form": form, "document_type": "broadcast_order", "part": part,
                                      "pages": len(row["ocr"]["pages"]),
                          "tall": [q["dimension"]["height"] / q["dimension"]["width"] for q in row["ocr"]["pages"]], "header": header, "lines": lines}
    return dict(sorted(out.items()))


def documents(*parts: str) -> dict[str, dict]:
    """learn: templates come from these. test: the benchmark. tune: seen while the checks were written, never scored.
    fresh: 40 drawn at random after the checks were fixed, of whatever form."""
    return {k: d for k, d in _vrdu().items() if d["part"] in (parts or ("learn", "test"))}


def types() -> dict[str, DocumentType]:
    out = {}
    for t in ("invoice", "freight_invoice", "purchase_order", "bill_of_lading"):
        for d in load_config(TEMPLATES / t / "config.yaml").document_types:
            out[d.name] = d
    out["broadcast_order"] = DocumentType.model_validate(yaml.safe_load((ROOT / "broadcast_order.yaml").read_text()))
    return out


def tenant() -> TenantConfig:
    """One company that receives all five document types, so that sorting is a real question."""
    t = types()
    dest = {"destinations": [{"type": "folder", "path": "out"}], "format": "json"}
    return TenantConfig(tenant="Example Manufacturing Co", document_types=list(t.values()), outputs={n: dest for n in t})


def pdf_of(doc: dict) -> bytes:
    return (ROOT / doc["file"]).read_bytes()


def message(name: str) -> InboundMessage:
    return InboundMessage(source="upload", message_id=name, subject="Document attached", received_at="2026-12-22T09:00:00Z")


# ------------------------------------------------------------------ requests

class Capture:
    """Stands in for a model: keeps the request the product would have sent."""

    def __init__(self) -> None:
        self.usage = Usage()
        self.last: dict[str, Any] = {}

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        self.last = {"task": task, "effort": agent.effort, "system": system, "content": content, "schema": schema}
        return {"header": {}, "line_items": [], "pages": [], "attachments": []}


def _keep(req: dict, blobs: Path) -> dict:
    """Page images go to files, shared between requests."""
    out = []
    for b in req["content"]:
        if b["type"] == "text":
            out.append(b)
            continue
        data = base64.b64decode(b["source"]["data"])
        path = blobs / hashlib.sha256(data).hexdigest()[:16]
        path.write_bytes(data)
        out.append({"type": b["type"], "media_type": b["source"]["media_type"], "blob": path.name})
    return {**req, "content": out}


def ask_full(*parts: str) -> list[dict]:
    llm = Capture()
    ctx = AgentContext(cfg=tenant(), llm=llm, refs=None)  # type: ignore[arg-type]
    extract, triage, classify = ExtractionAgent(ctx), TriageAgent(ctx), ClassifierAgent(ctx)
    out = []
    for name, d in documents(*parts).items():
        data = pdf_of(d)
        pages = inspect_pages(data)
        extract.run(ctx.cfg.doc_type(d["document_type"]), clean_pdf(data, pages), message(name), pages)
        read = llm.last
        if triage.needed(pages):
            triage.run(data, pages, message(name))
        else:
            classify.run(message(name), [Attachment(filename=f"{name.split('_')[0]}.pdf", content_type="application/pdf", data=data)], [data])
        sort = llm.last
        for m in MODELS:
            if m == "opus" or d["part"] == "test" or (d["part"] == "fresh" and m == "haiku"):
                out.append({"id": f"full.{m}/{name}", "model": MODELS[m], **read})
            if m != "sonnet" and d["part"] in ("test", "fresh"):
                out.append({"id": f"sort.{m}/{name}", "model": MODELS[m], **sort})
    return out


def ask_short(fresh: bool = False) -> list[dict]:
    from score import fresh_requests, short_requests  # templates are learned from the kept answers

    return fresh_requests() if fresh else short_requests()


def ask(stage: str) -> None:
    blobs = ROOT / "requests/blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    reqs = [_keep(r, blobs) for r in {"full": ask_full, "short": ask_short, "fresh": lambda: ask_full("fresh") + ask_short(fresh=True)}[stage]()]
    (ROOT / f"requests/{stage}.json").write_text(json.dumps(reqs))
    print(len(reqs), "requests")


# ------------------------------------------------------------------ answers

def _content(req: dict) -> list[dict]:
    out = []
    for b in req["content"]:
        if b["type"] == "text":
            out.append(b)
        else:
            data = base64.b64encode((ROOT / "requests/blobs" / b["blob"]).read_bytes()).decode()
            out.append({"type": b["type"], "source": {"type": "base64", "media_type": b["media_type"], "data": data}})
    return out


def answer_claude_code(req: dict) -> dict:
    """One headless Claude Code call. `turns` keeps the usage of each model turn: the first one is the request itself,
    a second one only closes the conversation and would not exist on the API."""
    cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", req["model"], "--effort", req["effort"],
           "--tools", "", "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "", "--system-prompt", req["system"], "--json-schema", json.dumps(req["schema"])]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    line = json.dumps({"type": "user", "message": {"role": "user", "content": _content(req)}})
    t0 = time.time()
    p = subprocess.run(cmd, input=line, capture_output=True, text=True, timeout=900, env=env, check=False)
    turns: dict[str, dict] = {}
    result: dict[str, Any] = {}
    for raw in p.stdout.splitlines():
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            turns[ev["message"]["id"]] = {"model": ev["message"].get("model"), **ev["message"].get("usage", {})}
        elif ev.get("type") == "result":
            result = ev
    if result.get("structured_output") is None:
        raise RuntimeError(str(result.get("result") or p.stderr[-300:] or "no result")[:300])
    short = lambda u: [u.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]  # noqa: E731
    return {"answer": result["structured_output"], "usage": short(result.get("usage", {})), "turns": [short(t) for t in turns.values()],
            "by_model": {m: [v.get("inputTokens", 0), v.get("outputTokens", 0), v.get("cacheReadInputTokens", 0), v.get("cacheCreationInputTokens", 0)]
                         for m, v in (result.get("modelUsage") or {}).items()},
            "model": next(iter(turns.values()), {}).get("model"), "seconds": round(time.time() - t0, 1)}


def answer_api(req: dict) -> dict:
    import anthropic

    t0 = time.time()
    with anthropic.Anthropic(max_retries=4).messages.stream(
            model=req["model"], max_tokens=32000, system=[{"type": "text", "text": req["system"], "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": _content(req)}],
            output_config={"effort": req["effort"], "format": {"type": "json_schema", "schema": req["schema"]}}) as s:
        msg = s.get_final_message()
    if msg.stop_reason != "end_turn":
        raise RuntimeError(f"stopped: {msg.stop_reason}")
    u = [msg.usage.input_tokens, msg.usage.output_tokens, msg.usage.cache_read_input_tokens or 0, msg.usage.cache_creation_input_tokens or 0]
    return {"answer": json.loads(next(b.text for b in msg.content if b.type == "text")), "usage": u, "turns": [u], "model": msg.model, "seconds": round(time.time() - t0, 1)}


def run(stage: str, provider: str, workers: int, only: str, limit: int) -> None:
    reqs = json.loads((ROOT / f"requests/{stage}.json").read_text())
    path = ROOT / f"answers/{stage}.json"
    path.parent.mkdir(exist_ok=True)
    kept = json.loads(path.read_text()) if path.exists() else {}
    todo = [r for r in reqs if r["id"] not in kept and only in r["id"]][: limit or None]
    print(f"{len(kept)} kept, {len(todo)} to do", flush=True)
    lock, fn = threading.Lock(), answer_api if provider == "anthropic" else answer_claude_code
    bad: list[str] = []

    def one(r: dict) -> None:
        for attempt in range(3):
            try:
                a = fn(r)
                break
            except Exception as e:  # noqa: BLE001 - reported below, the next run tries again
                err = f"{r['id']}: {type(e).__name__} {str(e)[:200]}"
                time.sleep(10 * (attempt + 1))
        else:
            bad.append(err)
            print("!!", err, flush=True)
            return
        with lock:
            kept[r["id"]] = a
            if len(kept) % 10 == 0:
                print(len(kept), "of", len(reqs), flush=True)
                path.write_text(json.dumps(kept, indent=0, sort_keys=True))

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo))
    path.write_text(json.dumps(kept, indent=0, sort_keys=True) + "\n")
    print(f"done: {len(kept)} of {len(reqs)} answered, {len(bad)} failed", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["fetch", "ask", "run", "score"])
    ap.add_argument("stage", nargs="?", default="full")
    ap.add_argument("--provider", default="claude_code", choices=["claude_code", "anthropic"])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only", default="", help="only requests whose id contains this")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    if a.what == "fetch":
        fetch()
    elif a.what == "ask":
        ask(a.stage)
    elif a.what == "run":
        run(a.stage, a.provider, a.workers, a.only, a.limit)
    else:
        from score import main as score

        score()


if __name__ == "__main__":
    main()
