"""Tabs: several clients or projects side by side in one install, each with everything of its own.

A tab is a folder `tabs/<id>/` beside the company's configuration, made from a template: its own fields, checks and outputs
(config.yaml), its own documents, instructions, layouts and dashboard (data/). Nothing in one tab is seen in another.

What belongs to the install and not to a client comes from the main configuration: who may sign in, the model provider, the
daily limit (one for all tabs together), the time zone, how long data is kept, and whether a person approves everything.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from .config import TenantConfig, load_config
from .orchestrator import Pipeline

log = logging.getLogger(__name__)

TEMPLATES = Path(__file__).parent / "templates"
MAX_TABS = 20
KINDS = {  # what a person picks when making a tab
    "starter": "Orders and invoices",
    "bill_of_lading": "Bills of lading",
    "freight_invoice": "Freight invoices",
    "invoice": "Supplier invoices",
    "invoice_matching": "Supplier invoices against orders",
    "purchase_order": "Customer orders",
    "long_orders": "Long orders with options and changes",
    "food_orders": "Food orders",
    "travel_retail_orders": "Travel retail orders",
    "order_acknowledgement": "Order confirmations",
    "import_entry": "Import entry packets",
    "insurance_certificate": "Insurance certificates",
}
_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_TENANT = re.compile(r"^tenant:.*$", re.M)


class TabError(ValueError):
    """Shown to the person as is."""


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not 1 <= len(name) <= 60 or not re.search(r"[^\W_]", name) or re.search(r"[\x00-\x1f${}<>]", name):
        raise TabError("Give the tab a name of up to 60 letters and digits")
    return name


def _with_name(text: str, name: str) -> str:
    line = "tenant: " + json.dumps(name, ensure_ascii=False)
    out, n = _TENANT.subn(lambda _: line, text, count=1)
    return out if n else f"{line}\n{text}"


def _write(path: Path, text: str) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


class Folders:
    """The tabs on disk. The command line uses only this; a running server notices new folders by itself."""

    def __init__(self, base: Path):
        self.root = base / "tabs"

    def ids(self) -> list[str]:
        if not self.root.is_dir():
            return []
        found = [p.name for p in self.root.iterdir() if _ID.match(p.name) and (p / "config.yaml").is_file()]
        return sorted(found, key=lambda t: (self._order(t), t))

    def name(self, tab: str) -> str:
        try:
            return str(yaml.safe_load((self.root / tab / "config.yaml").read_text(encoding="utf-8"))["tenant"])
        except (OSError, yaml.YAMLError, KeyError, TypeError):
            return tab

    def add(self, name: str, template: str) -> str:
        name = clean_name(name)
        if template not in KINDS:
            raise TabError(f"There is no template {template!r}. Choose one of: {', '.join(KINDS)}")
        have = self.ids()
        if len(have) >= MAX_TABS:
            raise TabError(f"There can be {MAX_TABS} tabs")
        if name.casefold() in {self.name(t).casefold() for t in have}:
            raise TabError("There is already a tab with this name")
        stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "tab"
        tab = next(t for i in range(1, 1000) if not (self.root / (t := stem if i == 1 else f"{stem}-{i}")).exists())
        self.root.mkdir(exist_ok=True)
        new = Path(tempfile.mkdtemp(prefix=".new-", dir=self.root))
        try:
            shutil.copytree(TEMPLATES / template, new, dirs_exist_ok=True)
            text = (new / "config.yaml").read_text(encoding="utf-8")
            # Documents come in through the browser. An inbox of the client can be added to the file later.
            text = re.sub(r"^sources:[^\n]*\n(?:[ \t]+[^\n]*\n)*", "", text, count=1, flags=re.M)
            (new / "config.yaml").write_text(_with_name(text, name), encoding="utf-8")
            load_config(new / "config.yaml")
            (new / "order").write_text(str(1 + max(map(self._order, have), default=0)), encoding="utf-8")
            new.chmod(0o755)
            new.rename(self.root / tab)  # complete, or not there at all
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            raise
        return tab

    def _order(self, tab: str) -> float:
        try:
            return float((self.root / tab / "order").read_text())
        except (OSError, ValueError):
            return 0

    def rename(self, tab: str, name: str) -> str:
        name = clean_name(name)
        if name.casefold() in {self.name(t).casefold() for t in self.ids() if t != tab}:
            raise TabError("There is already a tab with this name")
        path = self.root / tab / "config.yaml"
        _write(path, _with_name(path.read_text(encoding="utf-8"), name))
        return name


def tab_config(path: Path, main: TenantConfig) -> TenantConfig:
    cfg = load_config(path)
    cfg.timezone, cfg.auth, cfg.workers = main.timezone, main.auth, min(cfg.workers, main.workers)
    a, b = cfg.agents, main.agents
    a.provider, a.aws_region, a.gcp_project_id, a.gcp_region, a.daily_limit_usd = b.provider, b.aws_region, b.gcp_project_id, b.gcp_region, b.daily_limit_usd
    a.pricing = {**a.pricing, **b.pricing}
    cfg.review.approve_every_document = main.review.approve_every_document or cfg.review.approve_every_document
    cfg.storage.keep_documents_days, cfg.storage.keep_data_days = main.storage.keep_documents_days, main.storage.keep_data_days
    return cfg


class Tabs:
    """The tabs of a running server. Mounted at /tab: /tab/<id>/... is answered by that tab's own app."""

    def __init__(self, main: Pipeline, make_app: Callable[[Pipeline], Any], start_workers: bool = True):
        self.main, self.make_app, self.start_workers = main, make_app, start_workers
        self.folders = Folders(Path(main.cfg.base_dir))
        self.main_app: Any = None
        self._open: dict[str, tuple[Pipeline, Any]] = {}
        self._broken: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()
        self._closed = False

    def get(self, tab: str) -> tuple[Pipeline, Any] | None:
        """The tab, opened when it is first needed. None: there is no such tab. TabError: its configuration has a mistake."""
        if tab in self._open:
            return self._open[tab]
        path = self.folders.root / tab / "config.yaml"
        if not _ID.match(tab) or not path.is_file():
            return None
        with self._lock:
            if tab in self._open:
                return self._open[tab]
            changed = path.stat().st_mtime
            if self._broken.get(tab, (0, ""))[0] == changed:
                raise TabError(self._broken[tab][1])
            try:
                p = Pipeline(tab_config(path, self.main.cfg), llm=self.main.llm, purse=self.main.jobs)
                app = self.make_app(p)
            except Exception as e:  # one client's mistake must not stop the others
                log.exception("tab %s could not be opened", tab)
                self._broken[tab] = (changed, f"This tab could not be opened. Its config.yaml has a mistake: {str(e)[:300]}")
                raise TabError(self._broken[tab][1]) from e
            if self.start_workers and not self._closed:
                app.state.runner.start()
            self._open[tab] = (p, app)
            return self._open[tab]

    def start(self) -> None:
        """Open every tab, so that documents which were waiting when the server stopped are read."""
        for t in self.folders.ids():
            try:
                self.get(t)
            except TabError:
                pass  # logged, and shown when someone opens the tab

    def stop(self) -> None:
        self._closed = True
        for _, app in self._open.values():
            app.state.runner.shutdown()

    def listing(self) -> list[dict[str, Any]]:
        """For the sidebar. The company's own workspace comes first, with an empty id."""
        def todo(p: Pipeline) -> int:
            n = p.jobs.counts()
            return sum(n.get(s, 0) for s in ("needs_review", "delivery_failed", "failed"))

        out = [{"id": "", "name": self.main.cfg.tenant, "todo": todo(self.main)}]
        for t in self.folders.ids():
            at = self._open.get(t)
            out.append({"id": t, "name": at[0].cfg.tenant if at else self.folders.name(t), "todo": todo(at[0]) if at else 0})
        return out

    def add(self, name: str, template: str) -> str:
        with self._lock:
            tab = self.folders.add(name, template)
        self.get(tab)
        return tab

    def rename(self, tab: str, name: str) -> None:
        at = self.get(tab)
        if at is None:
            raise KeyError(tab)
        with self._lock:
            at[0].cfg.tenant = self.folders.rename(tab, name)
            at[0].extractor._cache.clear()  # the name is part of the prompt

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            return
        _, _, rest = scope["path"].partition("/tab/")
        tab, _, rest = rest.partition("/")
        inner = {k: v for k, v in scope.items() if k not in ("app", "router", "endpoint", "route", "path_params", "state")}
        inner |= {"path": "/" + rest, "raw_path": ("/" + rest).encode(), "root_path": ""}
        try:
            at = await run_in_threadpool(self.get, tab)
            problem = "There is no such tab"
        except TabError as e:
            at, problem = None, str(e)
        if at is not None:
            await at[1](inner, receive, send)
            return
        # Whoever is not signed in gets the same answer for every address, so that nobody can find out who the clients are.
        signed_in = await run_in_threadpool(self.main_app.state.auth.identify, Request(scope))
        if signed_in is None:
            if rest.startswith("tab/"):  # there are no tabs within tabs: an unknown page, as in a tab that exists
                inner |= {"path": "/-", "raw_path": b"/-"}
            await self.main_app(inner, receive, send)
        elif rest.startswith("api/"):
            await JSONResponse({"detail": problem}, 404)(scope, receive, send)
        else:
            await RedirectResponse("/", 303)(scope, receive, send)
