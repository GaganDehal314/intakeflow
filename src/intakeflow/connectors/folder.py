"""Drop-folder connector: scan-to-folder copiers, fax servers, SFTP landing
zones, or manual drops. Accepts .eml files and bare PDFs/images."""

from __future__ import annotations

import shutil
from pathlib import Path

from ..config import FolderSource
from ..models import Attachment, InboundMessage
from ..pdf import EXT_TYPES
from .base import Outcome, parse_eml


class FolderConnector:
    name = "folder"

    def __init__(self, cfg: FolderSource, base: Path):
        self.path = (base / cfg.path) if not Path(cfg.path).is_absolute() else Path(cfg.path)
        self.processed = None
        if cfg.processed_path:
            p = Path(cfg.processed_path)
            self.processed = p if p.is_absolute() else base / p
        self.path.mkdir(parents=True, exist_ok=True)

    def fetch(self, limit: int = 50) -> list[InboundMessage]:
        out = []
        for f in sorted(self.path.iterdir()):
            if not f.is_file() or f.name.startswith("."):
                continue
            if f.suffix.lower() == ".eml":
                out.append(parse_eml(f.read_bytes(), "folder", f.name))
            elif f.suffix.lower() in EXT_TYPES:
                out.append(
                    InboundMessage(
                        source="folder",
                        message_id=f.name,
                        subject=f.name,
                        attachments=[
                            Attachment(filename=f.name, content_type=EXT_TYPES[f.suffix.lower()], data=f.read_bytes())
                        ],
                    )
                )
            if len(out) >= limit:
                break
        return out

    def mark(self, message_id: str, outcome: Outcome) -> None:
        src = self.path / message_id
        if not src.exists():
            return
        dest_root = self.processed or (self.path / "_done")
        dest = dest_root / outcome
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest / message_id))
