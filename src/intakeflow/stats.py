"""Figures for the dashboard: volume, how much went through untouched, what held documents up."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from .config import TenantConfig
from .models import Job, utcnow

DONE = {"exported"}
WAITING = {"needs_review", "delivery_failed", "failed"}


def field_name(path: str) -> str:
    """lines[3].unit_price -> unit_price, header.po_number -> po_number"""
    return re.sub(r"^(header\.|lines\[\d+\]\.)", "", path)


def summarize(jobs: list[Job], cfg: TenantConfig, days: int, now: datetime | None = None) -> dict[str, Any]:
    tz = ZoneInfo(cfg.timezone)
    today = (now or utcnow()).astimezone(tz).date()
    docs = [j for j in jobs if j.status not in ("ignored", "received", "processing")]
    done = [j for j in docs if j.status in DONE]
    untouched = [j for j in done if not (j.meta.get("held") or j.corrections or j.meta.get("approved_by"))]
    as_read = [j for j in done if not j.corrections and not j.feedback]
    points = [f for j in docs for f in j.feedback if f.status == "done"]
    edited = [j for j in done if j.corrections]

    by_day = {today - timedelta(days=i): {"straight_through": 0, "reviewed": 0, "open": 0, "rejected": 0} for i in range(days)}
    free = {j.id for j in untouched}
    for j in docs:
        d = by_day.get(j.created_at.astimezone(tz).date())
        if d is not None:
            d["straight_through" if j.id in free else "reviewed" if j.status in DONE else "open" if j.status in WAITING else "rejected"] += 1

    corrected: Counter[tuple[str, str]] = Counter()
    held: Counter[str] = Counter()
    for j in docs:
        corrected.update({(j.document_type or "", field_name(c)) for c in j.corrections})
        held.update(j.meta.get("held") or [])

    costs = [c for j in jobs if (c := j.meta.get("llm_usage", {}).get("cost_usd")) is not None]
    seconds = [j.meta["seconds"] for j in docs if j.meta.get("seconds")]
    types = []
    for name in dict.fromkeys(j.document_type or "unknown" for j in docs):
        mine = [j for j in docs if (j.document_type or "unknown") == name]
        types.append({"document_type": name, "documents": len(mine), "exported": sum(j.status in DONE for j in mine),
                      "straight_through": sum(j.id in free for j in mine), "edited": sum(bool(j.corrections) for j in mine if j.status in DONE)})
    return {
        "days": days,
        "documents": len(docs),
        "ignored": sum(j.status == "ignored" for j in jobs),
        "exported": len(done),
        "straight_through": len(untouched),
        "exported_after_edits": len(edited),
        "right_first_time": len(as_read),
        "feedback": {"points": len(points), "followed": sum(bool(f.followed) for f in points), "kept_as_rules": sum(bool(f.rule) for f in points)},
        "approve_every_document": cfg.review.approve_every_document,
        "waiting": sum(j.status in WAITING for j in docs),
        # Counts only documents nobody had to open, so it understates rather than overstates.
        "minutes_saved": round(len(untouched) * cfg.dashboard.minutes_per_document),
        "minutes_per_document": cfg.dashboard.minutes_per_document,
        "cost_usd": round(sum(costs), 4) if costs else None,
        "cost_per_document": round(sum(costs) / len(docs), 4) if costs and docs else None,
        "median_seconds": round(median(seconds), 1) if seconds else None,
        "by_day": [{"date": d.isoformat(), **v} for d, v in sorted(by_day.items())],
        "by_type": sorted(types, key=lambda t: -t["documents"]),
        "corrected_fields": [{"document_type": t, "field": f, "count": n} for (t, f), n in corrected.most_common(8)],
        "held_for": [{"code": c, "count": n} for c, n in held.most_common(8)],
    }
