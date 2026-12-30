from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from ..config import TenantConfig
from ..instructions import Instructions
from ..llm import LLM
from ..reference import ReferenceStore

log = logging.getLogger(__name__)


@dataclass
class AgentContext:
    cfg: TenantConfig
    llm: LLM
    refs: ReferenceStore
    # Returns True if a document with this value was already exported (duplicate check).
    already_exported: Callable[..., bool] = lambda *a: False
    # Finds a match a reviewer taught us: (matcher, field, value, scope) -> {"id", "table", "row", ...}
    find_learned: Callable[[str, str, str, str], dict[str, Any] | None] = lambda *a: None
    connections: Any = None
    load_file: Callable[[str], bytes | None] = lambda sha: None
    # The instructions the company wrote in the browser, as they are now.
    instructions: Callable[[], Instructions] = Instructions
    plugins: list[Any] = field(default_factory=list)
    as_of: date | None = None  # evaluations run "as of" the day their documents were current

    def today(self) -> date:
        return self.as_of or datetime.now(ZoneInfo(self.cfg.timezone)).date()

    def load_plugins(self) -> None:
        self.plugins = [importlib.import_module(p) for p in self.cfg.plugins]

    def hook(self, name: str, *args: Any) -> None:
        """Call `name(*args)` on every plugin that defines it (e.g. after_extraction(job, cfg))."""
        for p in self.plugins:
            fn = getattr(p, name, None)
            if fn:
                fn(*args)

    def transform(self, name: str, value: Any, *args: Any) -> Any:
        """Thread `value` through every plugin's `name(value, *args)` (e.g. before_export(rows, job, cfg))."""
        for p in self.plugins:
            fn = getattr(p, name, None)
            if fn:
                r = fn(value, *args)
                value = value if r is None else r
        return value
