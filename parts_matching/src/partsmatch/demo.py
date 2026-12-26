"""The made-up distributor with eleven sample documents, read earlier by a real model (IntakeFlow's recordings).

So the whole workflow can be shown, and tested, without a model: requests as PDF, scan, Excel and plain email, orders,
and suppliers' quotes, matched to 3,500 items.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml
from intakeflow.config import load_config
from intakeflow.models import Attachment, InboundMessage, Job
from intakeflow.recordings import Replayer

from .pipeline import PartsPipeline

FILES = Path(__file__).parent / "demo_files"


def cases() -> dict[str, Any]:
    return yaml.safe_load((FILES / "cases.yaml").read_text(encoding="utf-8"))


def message(case: dict[str, Any]) -> InboundMessage:
    return InboundMessage(source="upload", message_id=f"demo-{case['id']}", sender=case["sender"], subject=case["subject"], body=case.get("body", ""),
                          attachments=[Attachment.from_path(FILES / case["file"])] if case.get("file") else [])


def run(directory: Path, llm: Any = None, only: list[str] | None = None) -> tuple[PartsPipeline, dict[str, list[Job]]]:
    """Every sample document through a company folder. Files handled on an earlier start are skipped."""
    from .cli import setup

    spec = cases()
    llm = llm or Replayer.load(FILES / "recordings.json")
    p = PartsPipeline(load_config(setup(directory)), llm=llm)
    p.ctx.as_of = date.fromisoformat(spec["as_of"])  # the samples carry fixed dates
    done = {}
    for case in spec["cases"]:
        if only and case["id"] not in only:
            continue
        llm.case = case["id"]
        done[case["id"]] = p.process_message(message(case))
    llm.case = ""  # files added on the screen have no recording
    return p, done


def run_demo(directory: Path) -> PartsPipeline:
    return run(directory)[0]
