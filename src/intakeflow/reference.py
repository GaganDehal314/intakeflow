"""ERP reference (master) data: loading and deterministic matching.

Tables are loaded from whatever the client's ERP can export (CSV/XLSX drops,
a read-only SQL replica, or a JSON endpoint). Matching is configured per
tenant as an ordered list of strategies, each scoring table rows against one
or more extracted fields. The deterministic scorer handles the bulk of cases
cheaply; only ambiguous cases go to the matching agent's LLM tie-break.
"""

from __future__ import annotations

import csv
import logging
import re
import threading
import time
from collections.abc import Hashable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from rapidfuzz import fuzz

from .config import Matcher, MatchKey, MatchStrategy, TableSource, TenantConfig
from .models import get_path, is_empty
from .safe_eval import safe_eval

log = logging.getLogger(__name__)

Row = dict[str, Any]


# ----------------------------------------------------------------- loading


class ReferenceStore:
    def __init__(self, cfg: TenantConfig, connections: Any = None):
        self.cfg = cfg
        self.connections = connections  # erp.Connections, for netsuite / quickbooks tables
        self.tables: dict[str, list[Row]] = {}
        self._index: dict[tuple[str, str], dict[str, list[Row]]] = {}
        self._lock = threading.Lock()
        self.loaded_at = 0.0
        self.error: str | None = None  # why the last refresh failed, if it did

    def ensure_fresh(self) -> None:
        stale = lambda: time.time() - self.loaded_at > self.cfg.reference.refresh_minutes * 60  # noqa: E731
        if self.loaded_at and not stale():
            return
        with self._lock:
            if self.loaded_at and not stale():
                return
            try:
                self.load()
            except Exception as e:
                if not self.tables:  # nothing to match against: fail the document rather than guess
                    raise
                # Keep working with the last good copy and try again in a few minutes.
                self.error = f"{type(e).__name__}: {e}"
                self.loaded_at = time.time() - self.cfg.reference.refresh_minutes * 60 + 300
                log.error("reference refresh failed, keeping the previous data: %s", self.error)

    def load(self) -> None:
        tables = {}
        for name, src in self.cfg.reference.tables.items():
            rows = self._load_table(src)
            if src.rename:
                rows = [{src.rename.get(k, k): v for k, v in r.items()} for r in rows]
            for r in rows:
                for col in src.domain_columns:
                    if "@" in str(r.get(col) or ""):
                        r[col] = str(r[col]).rsplit("@", 1)[1].strip().lower()
                for col in src.list_columns:
                    v = r.get(col)
                    if isinstance(v, str):
                        r[col] = [x.strip() for x in v.split(src.list_separator) if x.strip()]
            tables[name] = rows
            log.info("reference table %s: %d rows", name, len(rows))
        self.tables = tables  # before the index: a lookup holding the new index must see the new rows
        self._index = {}
        self.loaded_at = time.time()
        self.error = None

    def _load_table(self, src: TableSource) -> list[Row]:
        if src.source == "csv":
            with open(self.cfg.resolve_path(src.path or ""), newline="", encoding="utf-8-sig") as f:
                return [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]
        if src.source == "xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(self.cfg.resolve_path(src.path or ""), read_only=True, data_only=True)
            ws = wb[src.sheet] if src.sheet else wb.active
            rows = list(ws.iter_rows(values_only=True))
            head = [str(h).strip() for h in rows[0]]
            return [{h: ("" if v is None else str(v).strip()) for h, v in zip(head, r)} for r in rows[1:]]
        if src.source == "sql":
            import sqlalchemy as sa

            eng = sa.create_engine(src.dsn or "")
            with eng.connect() as conn:
                res = conn.execute(sa.text(src.query or ""))
                return [{k: ("" if v is None else str(v)) for k, v in m.items()} for m in res.mappings()]
        if src.source == "http":
            import httpx

            resp = httpx.get(src.url or "", headers=src.headers, timeout=60)
            resp.raise_for_status()
            return [{k: ("" if v is None else v) for k, v in r.items()} for r in resp.json()]
        if src.source in ("netsuite", "quickbooks"):
            rows = self.connections.get(src.connection).query(src.query or "")
            return [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in rows]
        raise ValueError(src.source)

    def table(self, name: str) -> list[Row]:
        return self.tables.get(name, [])

    def lookup(self, name: str, col: str, value: Any) -> list[Row]:
        """Rows whose column equals the value (ignoring case and punctuation), without a scan."""
        index = self._index
        idx = index.get((name, col))
        if idx is None:
            idx = {}
            for r in self.table(name):
                for v in _values(r, col):
                    code = norm_code(v)
                    if code:
                        idx.setdefault(code, []).append(r)
            index[(name, col)] = idx
        return idx.get(norm_code(value), [])

    def search(self, name: str, text: str, scope: dict[str, Any] | None = None, limit: int = 20) -> list[Row]:
        """Free-text search over a table, for reviewers choosing a record by hand."""
        words = norm_text(text).split()
        out = []
        for r in self.table(name):
            if scope and any(norm_code(r.get(c)) != norm_code(v) for c, v in scope.items()):
                continue
            hay = norm_text(" ".join(str(x) for v in r.values() for x in (v if isinstance(v, list) else [v])))
            if all(w in hay for w in words):
                out.append(r)
                if len(out) >= limit:
                    break
        return out

    def stats(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.tables.items()}


# ----------------------------------------------------------------- scoring

_SUFFIXES = re.compile(
    r"\b(incorporated|inc|llc|l\.l\.c|corp|corporation|co|company|ltd|limited|lp|llp|plc|the)\b\.?", re.I
)
_STREET_WORDS = {
    "street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "lane": "ln",
    "suite": "ste", "highway": "hwy", "parkway": "pkwy", "north": "n", "south": "s", "east": "e",
    "west": "w", "court": "ct", "place": "pl", "building": "bldg",
}


def _cached(fn: Any) -> Any:
    """Catalogs hold the same strings for every document: normalise each one once."""
    cached = lru_cache(maxsize=400_000)(fn)
    return lambda s: cached(s) if isinstance(s, Hashable) else fn(s)


@_cached
def norm_text(s: Any) -> str:
    s = str(s or "").lower()
    s = re.sub(r"[^a-z0-9& ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@_cached
def norm_name(s: Any) -> str:
    return re.sub(r"\s+", " ", _SUFFIXES.sub(" ", norm_text(s))).strip()


@_cached
def norm_code(s: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


@_cached
def norm_street(s: Any) -> str:
    return " ".join(_STREET_WORDS.get(w, w) for w in norm_text(s).split())


def _values(row: Row, col: str) -> list[Any]:
    v = row.get(col)
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _as_address(v: Any) -> dict[str, str]:
    if isinstance(v, dict):
        return {k: str(v.get(k) or "") for k in ("name", "line1", "line2", "city", "state", "postal_code")}
    return {"line1": str(v or ""), "name": "", "line2": "", "city": "", "state": "", "postal_code": ""}


def _street_parts(doc: str, row: str) -> list[tuple[float, float]]:
    parts = [(0.25, fuzz.token_set_ratio(norm_street(doc), norm_street(row)) / 100)]
    num_doc, num_row = re.match(r"\s*(\d+)", doc), re.match(r"\s*(\d+)", row)
    if num_doc and num_row:
        parts.append((0.2, 1.0 if num_doc.group(1) == num_row.group(1) else 0.0))
    return parts


def address_score(doc: Any, row: Row, columns: list[str]) -> float:
    """columns = [line1, city, state, postal_code] (row column names, in that order)."""
    a = _as_address(doc)
    cols = (columns + ["", "", "", ""])[:4]
    r = {k: str(row.get(c, "")) if c else "" for k, c in zip(("line1", "city", "state", "postal_code"), cols)}
    parts: list[tuple[float, float]] = []
    if a["postal_code"] and r["postal_code"]:
        parts.append((0.35, 1.0 if a["postal_code"][:5] == r["postal_code"][:5] else 0.0))
    # The street may be on either line: "Bonded warehouse" / "Port Road 3" is as common as the other way round.
    streets = [a[k] for k in ("line1", "line2") if a[k]]
    if streets and r["line1"]:
        parts += max((_street_parts(s, r["line1"]) for s in streets), key=lambda p: sum(w * s for w, s in p) / sum(w for w, _ in p))
    if a["city"] and r["city"]:
        parts.append((0.1, fuzz.ratio(norm_text(a["city"]), norm_text(r["city"])) / 100))
    if a["state"] and r["state"]:
        parts.append((0.1, 1.0 if norm_text(a["state"])[:2] == norm_text(r["state"])[:2] else 0.0))
    if not parts:
        return 0.0
    return sum(w * s for w, s in parts) / sum(w for w, _ in parts)


def key_score(key: MatchKey, doc_value: Any, row: Row) -> float:
    if key.method == "address":
        return address_score(doc_value, row, key.columns)
    best = 0.0
    for col in key.columns:
        for rv in _values(row, col):
            if key.method == "exact":
                s = 1.0 if str(doc_value).strip() == str(rv).strip() else 0.0
            elif key.method == "normalized":
                s = 1.0 if norm_code(doc_value) and norm_code(doc_value) == norm_code(rv) else 0.0
            elif key.method == "numeric":
                try:
                    s = 1.0 if abs(float(doc_value) - float(rv)) < 0.005 else 0.0
                except (TypeError, ValueError):
                    s = 0.0
            else:  # fuzzy
                a, b = norm_name(doc_value), norm_name(rv)
                # token_set alone scores any subset as 100 ("bolt" vs "hex bolt 1/4-20");
                # blending token_sort penalizes missing/extra words but forgives reordering.
                s = (0.5 * fuzz.token_set_ratio(a, b) + 0.5 * fuzz.token_sort_ratio(a, b)) / 100 if a and b else 0.0
            best = max(best, s)
            if best == 1.0:
                return best
    return best


def _numbers(v: Any) -> set[str]:
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+", str(v))}


def same_numbers(strat: MatchStrategy, ctx: dict, line: dict | None, row: Row) -> bool:
    """Grade 2 and grade 5 bolts are 96% alike as text. Goods accepted on their wording must agree in every number."""
    for k in strat.keys:
        if k.method == "fuzzy" and not is_empty(v := get_path(ctx, k.field, line)):
            texts = [rv for col in k.columns for rv in _values(row, col)]
            if texts and not any(_numbers(v) == _numbers(t) for t in texts):
                return False
    return True


@dataclass
class Candidate:
    strategy: str
    table: str
    row: Row
    score: float
    key_scores: dict[str, float] = field(default_factory=dict)


@dataclass
class MatchResult:
    matcher: str
    status: str  # matched | ambiguous | no_match | missing_input
    chosen: Candidate | None = None
    candidates: list[Candidate] = field(default_factory=list)
    method: str = "deterministic"  # deterministic | llm | learned | reviewer
    reason: str = ""
    learned_id: str | None = None


def _scoped_rows(store: ReferenceStore, strat: MatchStrategy, ctx: dict, line: dict | None) -> list[Row]:
    rows = store.table(strat.table)
    codes = [k for k in strat.keys if k.method in ("exact", "normalized")]
    if len(strat.keys) == 1 and codes:  # a single exact key: only equal rows can score
        v = get_path(ctx, codes[0].field, line)
        hits: dict[int, Row] = {}
        for col in codes[0].columns:
            for r in store.lookup(strat.table, col, v):
                hits[id(r)] = r
        rows = list(hits.values())
    for col, path in strat.scope.items():
        want = get_path(ctx, path, line)
        if is_empty(want):
            continue  # scope unknown (e.g. customer not resolved) - search everything
        rows = [r for r in rows if norm_code(r.get(col)) == norm_code(want)]
    return rows


def applies(strat: MatchStrategy, ctx: dict, line: dict | None = None) -> bool:
    """Whether the strategy's `when` condition holds for this document."""
    if not strat.when:
        return True
    env = {"header": ctx.get("header", {}), "resolved": ctx.get("resolved", {}), "meta": ctx.get("meta", {}), "line": line}
    try:
        return bool(safe_eval(strat.when, env))
    except Exception:  # it compares a value the document does not have
        return False


def score_strategy(
    store: ReferenceStore, strat: MatchStrategy, ctx: dict, line: dict | None, top_k: int = 5
) -> list[Candidate] | None:
    """None when the strategy does not apply, or none of its input fields are on the document."""
    if not applies(strat, ctx, line):
        return None
    present = [(k, get_path(ctx, k.field, line)) for k in strat.keys]
    # A party with a name but no address is matched on its name, not marked down for the missing address.
    present = [(k, v) for k, v in present if not is_empty(v) and not (k.method == "address" and not any(
        _as_address(v)[p] for p in ("line1", "city", "state", "postal_code")))]
    if not present:
        return None
    total_w = sum(k.weight for k, _ in present)
    out = []
    for row in _scoped_rows(store, strat, ctx, line):
        ks = {k.field: key_score(k, v, row) for k, v in present}
        score = sum(k.weight * ks[k.field] for k, _ in present) / total_w
        if score > 0:
            out.append(Candidate(strat.name, strat.table, row, round(score, 4), ks))
    out.sort(key=lambda c: c.score, reverse=True)
    return out[:top_k]


def run_matcher(store: ReferenceStore, m: Matcher, ctx: dict, line: dict | None = None) -> MatchResult:
    pool: list[Candidate] = []
    any_input = False
    for strat in m.strategies:
        cands = score_strategy(store, strat, ctx, line, top_k=m.candidates_for_llm)
        if cands is None:
            continue
        any_input = True
        if cands:
            best = cands[0]
            # Rows that would resolve to the same values (e.g. two lines of one PO) are not rivals.
            same = lambda c: all(c.row.get(v) == best.row.get(v) for v in strat.set.values())  # noqa: E731, B023
            runner_up = max((c.score for c in cands[1:] if not same(c)), default=0.0)
            if best.score >= m.accept_threshold and best.score - runner_up >= 0.03 and (line is None or same_numbers(strat, ctx, line, best.row)):
                return MatchResult(m.name, "matched", best, cands, reason=f"strategy {strat.name}")
        pool.extend(cands)
    if not any_input:
        return MatchResult(m.name, "missing_input", reason="no input fields present on document")
    # de-duplicate by row identity, keep best score per row
    seen: dict[int, Candidate] = {}
    for c in pool:
        k = id(c.row)
        if k not in seen or c.score > seen[k].score:
            seen[k] = c
    pool = sorted(seen.values(), key=lambda c: c.score, reverse=True)[: m.candidates_for_llm]
    if pool and pool[0].score >= m.review_threshold:
        # Only plausible rows go to the tie-break: weak ones cost tokens and invite wrong picks.
        floor = m.review_threshold * 0.75
        shortlist = [c for c in pool if c.score >= floor]
        return MatchResult(m.name, "ambiguous", None, shortlist, reason="no candidate cleared the accept threshold")
    return MatchResult(m.name, "no_match", None, pool, reason="no candidate above review threshold")


def enrich(store: ReferenceStore, m: Matcher, ctx: dict, line: dict | None, target: dict) -> list[str]:
    """Apply enrichments into `target`; returns messages for required enrichments that failed."""
    failed = []
    for e in m.enrich:
        want = {col: get_path(ctx, path, line) for col, path in e.where.items()}
        if any(is_empty(v) for v in want.values()):
            continue  # an upstream value is unresolved and already flagged; don't pile on
        first = next(iter(want))
        hit = next(
            (r for r in store.lookup(e.table, first, want[first])
             if all(norm_code(r.get(c)) == norm_code(v) for c, v in want.items())),
            None,
        )
        if hit is None:
            if e.required:
                failed.append(e.message or f"No {e.table} record for this {m.name}")
            continue
        for dst, col in e.set.items():
            if e.overwrite or is_empty(target.get(dst)):
                target[dst] = col[1:] if col.startswith("=") else hit.get(col)
    return failed
