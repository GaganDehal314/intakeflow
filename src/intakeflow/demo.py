"""Offline demo: the sample documents of a pack with readings a real model made
earlier (see recordings.py), so the whole flow can be shown without a model:
splitting, matching, checks, review, exports and the dashboard.
"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from .orchestrator import Pipeline

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"


def sample_sets() -> dict[str, tuple[str, Path]]:
    """Labeled document sets: name -> (template, cases.yaml)."""
    root = HERE / "sample_sets"  # inside an installed package; in a checkout they are in eval/
    if not root.exists():
        root = HERE.parents[1] / "eval"
    return {"po_core": ("purchase_order", root / "cases.yaml")} | {
        p.parent.name: (p.parent.name, p) for p in sorted((root / "packs").glob("*/cases.yaml"))}


def run_demo(directory: Path, pack: str = "purchase_order") -> Pipeline:
    from .config import load_config
    from .evaluate import case_files
    from .models import Attachment, InboundMessage
    from .orchestrator import Pipeline
    from .recordings import Replayer

    sets = [cases for template, cases in sample_sets().values() if template == pack]
    if not sets:
        raise ValueError(f"no pack named {pack!r}")
    if not (directory / "config.yaml").exists():
        shutil.copytree(TEMPLATES / pack, directory, dirs_exist_ok=True)
    llm = Replayer.load(*(c.with_name("recordings.json") for c in sets))
    p = Pipeline(load_config(directory / "config.yaml"), llm=llm)
    for c in sets:  # words of the scans, read once, so nothing here needs an OCR engine
        words = c.with_name("words.json")
        for sha, files in (json.loads(words.read_text(encoding="utf-8")) if words.exists() else {}).items():
            for name, body in files.items():
                p.jobs.save_file(sha, json.dumps(body, ensure_ascii=False).encode(), name)
    specs = [(c.parent, yaml.safe_load(c.read_text(encoding="utf-8"))) for c in sets]
    # The samples carry fixed dates: judge them as of the day they were written.
    p.ctx.as_of = min(date.fromisoformat(str(s["as_of"])) for _, s in specs)
    for base, spec in specs:
        for case in spec["cases"]:
            llm.case = str(case["id"])
            files = case_files(case)
            p.process_message(InboundMessage(  # does nothing for files handled on an earlier start
                source="upload", message_id=f"demo-{case['id']}", sender=case.get("sender", ""),
                subject=case.get("subject", "") or Path(files[0]).stem.replace("_", " "), body=case.get("body", ""),
                attachments=[Attachment.from_path(base / f) for f in files]))
    llm.case = ""  # files added in the screen have no recording
    return p
