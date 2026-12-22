"""Command line: setup, testing and running.

    intakeflow init ./acme                       # scaffold a tenant from a template
    intakeflow discover -s samples/ -t erp_header.csv -o acme/config.yaml
    intakeflow check -c acme/config.yaml          # validate config + load reference data
    intakeflow process -c acme/config.yaml po.pdf # run one file end-to-end
    intakeflow run -c acme/config.yaml            # poll inboxes forever
    intakeflow serve -c acme/config.yaml --poll   # review UI + API (+ poller)
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path

import typer
import yaml

from .config import AgentModel, load_config

app = typer.Typer(add_completion=False, help="IntakeFlow: emailed PDFs -> ERP-ready import files.")

TEMPLATES = Path(__file__).parent / "templates"


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _pipeline(config: Path, record: bool = False):
    from .orchestrator import Pipeline

    return Pipeline(load_config(config), record=record)


@app.command()
def init(directory: Path, template: str = typer.Option("purchase_order", help="purchase_order | invoice")) -> None:
    """Scaffold a new tenant directory from a template."""
    src = TEMPLATES / template
    if not src.exists():
        raise typer.BadParameter(f"unknown template {template}; have: {[p.name for p in TEMPLATES.iterdir()]}")
    if directory.exists() and any(directory.iterdir()):
        raise typer.BadParameter(f"{directory} is not empty")
    shutil.copytree(src, directory, dirs_exist_ok=True)
    typer.echo(f"Created {directory}. Next: edit {directory}/config.yaml, replace reference/*.csv with ERP exports, "
               f"then `intakeflow check -c {directory}/config.yaml`.")


@app.command()
def check(config: Path = typer.Option(..., "-c", "--config")) -> None:
    """Validate the config and load all reference tables."""
    _setup_logging(False)
    cfg = load_config(config)
    from .reference import ReferenceStore

    refs = ReferenceStore(cfg)
    refs.load()
    typer.echo(f"tenant: {cfg.tenant}")
    typer.echo(f"sources: {[s.type for s in cfg.sources]}")
    typer.echo(f"document types: {[d.name for d in cfg.document_types]}")
    for name, n in refs.stats().items():
        typer.echo(f"reference {name}: {n} rows" + ("  <-- EMPTY" if n == 0 else ""))
    for m in cfg.reference.matchers:
        for s in m.strategies:
            rows = refs.table(s.table)
            cols = set(rows[0]) if rows else set()
            missing = [c for k in s.keys for c in k.columns if cols and c not in cols]
            missing += [c for c in s.set.values() if cols and c not in cols]
            if missing:
                typer.secho(f"matcher {m.name}/{s.name}: columns not in {s.table}: {missing}", fg="red")
    typer.secho("config OK", fg="green")


@app.command()
def process(
    files: list[Path],
    config: Path = typer.Option(..., "-c", "--config"),
    sender: str = "",
    subject: str = "",
    record: bool = typer.Option(False, help="Save model responses for offline replay tests"),
    verbose: bool = False,
) -> None:
    """Run documents through the full pipeline."""
    _setup_logging(verbose)
    p = _pipeline(config, record=record)
    for f in files:
        for job in p.process_file(f, sender=sender, subject=subject):
            typer.secho(f"{f.name}: job {job.id} -> {job.status}", fg="green" if job.status == "exported" else "yellow")
            for fl in job.flags:
                typer.echo(f"   [{fl.severity}] {fl.code} {fl.field or ''}: {fl.message}")
            for o in job.outputs:
                typer.echo(f"   wrote {o}")
            if job.error:
                typer.secho(f"   error: {job.error.splitlines()[0]}", fg="red")
            if "llm_usage" in job.meta:
                typer.echo(f"   usage: {job.meta['llm_usage']}")


@app.command()
def run(config: Path = typer.Option(..., "-c", "--config"), once: bool = False, verbose: bool = False) -> None:
    """Poll the configured inboxes and process new documents."""
    _setup_logging(verbose)
    p = _pipeline(config)
    if not p.connectors:
        raise typer.BadParameter("no sources configured")
    while True:
        jobs = p.poll_once()
        for j in jobs:
            typer.echo(f"{j.attachment_name}: {j.status} ({len(j.flags)} flags)")
        if once:
            break
        time.sleep(p.cfg.poll_interval_seconds)


@app.command()
def serve(
    config: Path = typer.Option(..., "-c", "--config"),
    host: str = "127.0.0.1",
    port: int = 8080,
    poll: bool = typer.Option(False, help="Also poll the inboxes in the background"),
) -> None:
    """Start the review UI and REST API."""
    import uvicorn

    from .api import create_app

    _setup_logging(False)
    uvicorn.run(create_app(_pipeline(config), poll=poll), host=host, port=port)


@app.command()
def demo(directory: Path = typer.Argument(Path("./demo-tenant")), port: int = 8080, host: str = "127.0.0.1") -> None:
    """Offline demo (no API key): process bundled sample POs and open the review UI."""
    import uvicorn

    from .api import create_app
    from .demo import run_demo

    _setup_logging(False)
    p = run_demo(directory)
    typer.echo(f"Demo tenant in {directory}. Review UI: http://{host}:{port}/  (exports in {directory}/out/erp_import)")
    uvicorn.run(create_app(p), host=host, port=port)


@app.command()
def discover(
    samples: Path = typer.Option(..., "-s", help="Folder of sample PDFs (3-5 from different senders)"),
    template: Path | None = typer.Option(None, "-t", help="ERP import file template (CSV with header row)"),
    reference: Path | None = typer.Option(None, "-r", help="Folder of reference CSV exports (only headers are read)"),
    tenant: str = typer.Option("new-client", help="Tenant name"),
    hint: str = typer.Option("", help="Anything the client told you about their process"),
    out: Path = typer.Option(Path("config.proposed.yaml"), "-o"),
) -> None:
    """Propose a tenant config from sample documents + the ERP import template."""
    from .agents.discovery import discover as run_discover
    from .agents.discovery import to_config
    from .config import AgentsConfig
    from .llm import AnthropicLLM

    _setup_logging(False)
    docs = [(p.name, p.read_bytes()) for p in sorted(samples.glob("*.pdf"))]
    if not docs:
        raise typer.BadParameter("no PDFs found")
    tmpl = template.read_text() if template else None
    ref_cols = {}
    if reference:
        for f in sorted(reference.glob("*.csv")):
            ref_cols[f.stem] = f.read_text(encoding="utf-8-sig").splitlines()[0].split(",")
    llm = AnthropicLLM(AgentsConfig())
    proposal = run_discover(llm, AgentModel(effort="high"), docs, tmpl, ref_cols, hint)
    out.write_text(yaml.safe_dump(to_config(proposal, tenant), sort_keys=False, width=110))
    typer.echo(f"Wrote {out}. Review it, add reference tables + matchers, then run `intakeflow check`.")


@app.command()
def extract(
    files: list[Path],
    fields: Path | None = typer.Option(None, "-f", "--fields",
                                       help="Tenant config or a file with only document_types (default: built-in PO fields)"),
    doc_type: str | None = typer.Option(None, "--type", help="Skip classification and use this document type"),
    provider: str | None = typer.Option(None, help="anthropic | claude_code | bedrock | vertex"),
    sender: str = "",
    subject: str = "",
    body: str = typer.Option("", help="Covering email text (may hold the PO number)"),
    out: Path | None = typer.Option(None, "-o", help="Write JSON results here instead of stdout"),
    csv_out: Path | None = typer.Option(None, "--csv", help="Also write raw values as CSV (one row per line item)"),
) -> None:
    """Extraction only (no ERP matching or export): documents in, structured JSON out."""
    from .standalone import extract_documents, load_fields, write_extraction_csv

    _setup_logging(False)
    logging.getLogger().setLevel(logging.WARNING)
    types, agents = load_fields(fields)
    if provider:
        agents.provider = provider  # type: ignore[assignment]
    from .llm import build_llm

    llm = build_llm(agents, Path("."))
    results = []
    for f in files:
        for r in extract_documents(f, types, agents, llm=llm, doc_type=doc_type, sender=sender, subject=subject, body=body):
            results.append(r)
            typer.echo(f"{f.name}: {r.get('document_type') or 'not a configured document type'}"
                       f"  ({len(r.get('lines', []))} lines, {len(r.get('ambiguities', []))} notes)", err=True)
    text = json.dumps(results if len(results) > 1 else results[0], indent=2, default=str)
    if out:
        out.write_text(text)
    elif not csv_out:
        typer.echo(text)
    if csv_out:
        write_extraction_csv(results, csv_out)
        typer.echo(f"wrote {csv_out}", err=True)


@app.command()
def inbox(
    sources: Path = typer.Option(..., "-s", "--sources", help="Tenant config or a file with only a `sources:` list"),
    limit: int = 10,
    download: Path | None = typer.Option(None, help="Save attachments + message.json per message here"),
    mark: str | None = typer.Option(None, help="Also mark fetched messages: processed | review | ignored"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Inbox only: test mailbox access and list what would be processed. Read-only unless --mark."""
    from .standalone import inbox_check, load_sources

    _setup_logging(False)
    srcs, base = load_sources(sources)
    if not srcs:
        raise typer.BadParameter("no sources in file")
    report = inbox_check(srcs, base, limit=limit, download=download, mark=mark)
    if as_json:
        typer.echo(json.dumps(report, indent=2))
        return
    for entry in report:
        if not entry["ok"]:
            typer.secho(f"[{entry['source']}] FAILED: {entry['error']}", fg="red")
            continue
        typer.secho(f"[{entry['source']}] connected, {len(entry['messages'])} message(s)", fg="green")
        for m in entry["messages"]:
            typer.echo(f"  {m['received_at'][:16]}  {m['sender'][:40]:40}  {m['subject'][:50]}")
            for a in m["attachments"]:
                tag = "PROCESSABLE" if a["supported"] and "error" not in a else (
                    a.get("error") or "skipped (not a document)")
                extra = f", {a['pages']}p, {'text' if a.get('text_layer') else 'scanned'}" if "pages" in a else ""
                typer.echo(f"      - {a['filename']} ({a['bytes']:,} bytes{extra}) {tag}")


@app.command("eval")
def eval_cmd(
    config: Path = typer.Option(..., "-c", "--config"),
    cases: Path = typer.Option(..., "--cases", help="YAML file of documents + expected values"),
    out: Path = typer.Option(Path("eval/runs"), "-o", help="Where run reports are written"),
    provider: str | None = typer.Option(None, help="Override agents.provider (anthropic | claude_code | replay ...)"),
    only: str | None = typer.Option(None, help="Run only the cases whose id contains this text"),
    verbose: bool = False,
) -> None:
    """Score the pipeline against a labeled document set."""
    from .evaluate import run_eval

    _setup_logging(verbose)
    if not verbose:
        logging.getLogger().setLevel(logging.WARNING)
    run_eval(config, cases, out, provider, only)


@app.command()
def jobs(config: Path = typer.Option(..., "-c", "--config"), status: str | None = None, as_json: bool = False) -> None:
    """List recent jobs."""
    from .store import JobStore

    cfg = load_config(config)
    store = JobStore(cfg.resolve_path(cfg.storage.data_dir))
    rows = store.list(status, 100)
    if as_json:
        typer.echo(json.dumps([j.model_dump(mode="json") for j in rows], indent=2))
        return
    for j in rows:
        typer.echo(f"{j.id}  {j.status:13} {j.document_type or '-':15} {j.attachment_name:30} flags={len(j.flags)}")


if __name__ == "__main__":
    app()
