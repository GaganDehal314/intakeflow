"""partsmatch: set up a company, try single lines, process documents, open the review page."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import typer
from intakeflow.config import load_config
from intakeflow.llm import FakeLLM

from . import sample
from .decide import Request
from .pipeline import PartsPipeline

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)
HERE = Path(__file__).parent
Config = typer.Option(..., "-c", "--config", help="the company's config.yaml")


def _quiet() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


def _pipeline(config: Path, model: bool = True) -> PartsPipeline:
    cfg = load_config(config)
    return PartsPipeline(cfg) if model else PartsPipeline(cfg, llm=FakeLLM(lambda *a: {"decisions": []}))


def setup(directory: Path, with_sample: bool = True) -> Path:
    if not (directory / "config.yaml").exists():
        shutil.copytree(HERE / "tenant", directory, dirs_exist_ok=True)
        sample.write(directory / "reference", headings_only=not with_sample)
    return directory / "config.yaml"


@app.command()
def init(directory: Path, empty: bool = typer.Option(False, help="write the tables with their headings only")) -> None:
    """Create a company folder: settings, and the records of a made-up distributor to start from."""
    if directory.exists() and any(directory.iterdir()):
        raise typer.BadParameter(f"{directory} is not empty")
    setup(directory, not empty)
    typer.echo(f"Created {directory}. {'Fill' if empty else 'Replace'} reference/*.csv with exports of your ERP (docs/DATA.md), then: partsmatch check -c {directory}/config.yaml")


@app.command()
def check(config: Path = Config) -> None:
    """Load the records and say what in them gets in the way of matching."""
    _quiet()
    cat = _pipeline(config, model=False).parts.matcher.catalog
    h = cat.health()
    typer.echo(f"{h['items']} items; {sum(h['families'].values())} in {len(h['families'])} families, {len(h['no_family'])} without one")
    for f, n in h["families"].items():
        typer.echo(f"   {n:6} {f}")
    typer.echo(f"{len(h['doubles'])} parts are entered more than once" + "".join(f"\n   {' = '.join(ids)}  {cat.items[ids[0]].description}" for ids in h["doubles"][:10]))
    typer.echo(f"{len(h['partly_read'])} descriptions are not fully understood; words: " + (", ".join(f"{w} ({n})" for w, n in h["unread_words"][:20]) or "none"))


@app.command()
def match(text: str, config: Path = Config, customer: str = typer.Option("", help="customer id"), number: str = typer.Option("", help="a part number given beside the description"), maker: str = "") -> None:
    """Match one line and explain the result. Uses no model."""
    _quiet()
    d = _pipeline(config, model=False).parts.matcher.decide(Request(text, their_number=number, maker=maker, customer=customer))
    typer.secho(f"{d.status}: {f'{d.item.number}  {d.item.description}' if d.item else ''}", fg={"sure": "green", "confirm": "yellow"}.get(d.status, "red"))
    typer.echo(f"   {d.reason}")
    if d.question:
        typer.echo(f"   ask: {d.question}")
    typer.echo(f"   read as {d.part.family}: " + ", ".join(f"{k} {v}{' (assumed)' if k in d.part.assumed else ''}" for k, v in d.part.facts.items()) + (f"; not understood: {' '.join(d.part.unread)}" if d.part.unread else ""))
    for it in d.options if d.status != "sure" else ():
        typer.echo(f"   {it.number}  {it.description}  [{d.differences.get(it.number, '')}]")


@app.command()
def run(files: list[Path], config: Path = Config, sender: str = "", subject: str = "", body: str = "") -> None:
    """Process documents and print what happened."""
    _quiet()
    p = _pipeline(config)
    for f in files:
        for j in p.process_file(f, sender=sender, subject=subject, body=body):
            typer.secho(f"{f.name}: {j.document_type} -> {j.status}", fg="green" if j.status == "exported" else "yellow")
            for fl in j.flags:
                typer.echo(f"   [{fl.severity}] {fl.message}")
            for o in j.outputs:
                typer.echo(f"   wrote {o}")
            if j.error:
                typer.secho(f"   {j.error}", fg="red")


@app.command()
def serve(config: Path = Config, host: str = "127.0.0.1", port: int = 8090, poll: bool = typer.Option(False, help="also fetch from the inboxes in config.yaml")) -> None:
    """Open the review page at /parts, with IntakeFlow's own screens beside it."""
    _quiet()
    _serve(_pipeline(config), host, port, poll)


@app.command()
def demo(directory: Path = typer.Argument(Path("./demo-parts")), host: str = "127.0.0.1", port: int = 8090) -> None:
    """The made-up company with sample documents, read earlier by the model. Needs no key."""
    _quiet()
    from .demo import run_demo

    _serve(run_demo(directory), host, port, False)


def _serve(p: PartsPipeline, host: str, port: int, poll: bool) -> None:
    import uvicorn
    from intakeflow.auth import LOOPBACK

    from .web import build_app

    typer.echo(f"Open http://{host}:{port}/parts")
    uvicorn.run(build_app(p, poll=poll, local_only=host in LOOPBACK), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    app()
