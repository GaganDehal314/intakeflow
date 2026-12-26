"""Where the goods come from: which warehouse, which bin, how many now and how many later.

One order is worked off the same shelf: what line 3 takes is gone for line 9. The customer's own warehouse comes first,
then the one that can fill most lines alone, so that an order leaves in as few parcels as possible. A line is split over
warehouses only when no single one has enough.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from .units import number, plain


@dataclass
class Pick:
    warehouse: str
    bin: str
    quantity: Decimal


@dataclass
class Supply:
    wanted: Decimal
    picks: list[Pick] = field(default_factory=list)
    short: Decimal = Decimal(0)
    ready: date | None = None  # when all of it can leave

    def as_dict(self) -> dict[str, Any]:
        return {"picks": [{"warehouse": p.warehouse, "bin": p.bin, "quantity": plain(p.quantity)} for p in self.picks], "short": plain(self.short),
                "ready": self.ready.isoformat() if self.ready else None}

    @property
    def text(self) -> str:
        return "; ".join(f"{p.warehouse}{f' {p.bin}' if p.bin else ''}: {plain(p.quantity)}" for p in self.picks)


class Shelves:
    """Free stock (on hand less reserved) by item and warehouse. `rows` need item_number, warehouse, on_hand; reserved and bin are optional."""

    def __init__(self, rows: Iterable[dict[str, Any]]):
        self.free: dict[str, dict[str, Decimal]] = defaultdict(dict)
        self.bin: dict[tuple[str, str], str] = {}
        for r in rows:
            item, wh = str(r["item_number"]), str(r["warehouse"])
            n = (number(r.get("on_hand")) or Decimal(0)) - (number(r.get("reserved")) or Decimal(0))
            self.free[item][wh] = self.free[item].get(wh, Decimal(0)) + max(n, Decimal(0))
            self.bin.setdefault((item, wh), str(r.get("bin") or ""))

    def available(self, item: str) -> dict[str, Decimal]:
        return dict(self.free.get(item, {}))

    def total(self, item: str) -> Decimal:
        return sum(self.free.get(item, {}).values(), Decimal(0))

    def allocate(self, wants: list[tuple[int, str, Decimal]], home: str = "", today: date | None = None, lead_days: dict[str, int | None] | None = None) -> dict[int, Supply]:
        """wants: (line, item, quantity). Works on a copy: asking twice does not take the goods twice."""
        left = {item: dict(self.free.get(item, {})) for _, item, _ in wants}
        fills: dict[str, int] = defaultdict(int)
        for _, item, q in wants:
            for wh, n in left[item].items():
                fills[wh] += n >= q
        rank = sorted({wh for w in left.values() for wh in w}, key=lambda wh: (wh != home, -fills[wh], wh))
        today = today or date.today()
        out: dict[int, Supply] = {}
        for line, item, q in wants:
            s = Supply(q)
            have = left[item]
            whole = next((wh for wh in rank if have.get(wh, 0) >= q), None)
            need = q
            for wh in [whole] if whole else sorted((w for w in rank if have.get(w, 0) > 0), key=lambda w: (w != home, -have[w])):
                take = min(need, have[wh])
                have[wh] -= take
                need -= take
                s.picks.append(Pick(wh, self.bin.get((item, wh), ""), take))
                if need <= 0:
                    break
            s.short = need
            lead = (lead_days or {}).get(item)
            s.ready = today if need <= 0 else (today + timedelta(days=lead) if lead is not None else None)
            out[line] = s
        return out
