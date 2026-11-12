from __future__ import annotations

from pathlib import Path

from ..config import FolderSource, FrontSource, GraphSource, ImapSource, TenantConfig
from .base import Connector, Outcome, parse_eml


def build_connectors(cfg: TenantConfig) -> list[Connector]:
    out: list[Connector] = []
    for s in cfg.sources:
        if isinstance(s, FolderSource):
            from .folder import FolderConnector

            out.append(FolderConnector(s, Path(cfg.base_dir)))
        elif isinstance(s, ImapSource):
            from .imap import ImapConnector

            out.append(ImapConnector(s))
        elif isinstance(s, GraphSource):
            from .msgraph import GraphConnector

            out.append(GraphConnector(s))
        elif isinstance(s, FrontSource):
            from .front import FrontConnector

            out.append(FrontConnector(s))
    return out


__all__ = ["Connector", "Outcome", "build_connectors", "parse_eml"]
