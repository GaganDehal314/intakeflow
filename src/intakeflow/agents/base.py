from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import TenantConfig
from ..llm import LLM
from ..reference import ReferenceStore

log = logging.getLogger(__name__)


@dataclass
class AgentContext:
    cfg: TenantConfig
    llm: LLM
    refs: ReferenceStore
    # Returns True if a document with this value was already exported (duplicate check).
    already_exported: Callable[[str, str, Any, str | None, Any], bool] = lambda *a: False
    plugins: list[Any] = field(default_factory=list)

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
