"""Net Drift: running net options premium since an intraday anchor.

  net call premium = sum(premium of calls bought at the ask)
                   - sum(premium of calls sold at the bid)
  net put premium  = same for puts
  drift            = net call premium - net put premium   (+ = bullish flow)

Built on OptionFlow's OptionTrade events (aggressor side from the trade
record, verified 100% against BBO -- see options.py). Only OUTRIGHT trades
count: decomposed spread legs carry no per-leg price, so they have no
premium to add. Premium is in dollars (price x size x multiplier), so NQ
and MNQ options combine directly.

This follows the common definition used by options-flow tools (e.g. the
"Net Drift" view popularised by flow traders); if a specific source
defines it differently (anchor, filters), adjust here.
"""
from __future__ import annotations

from datetime import datetime, time

from orderflow.core import CT, NS
from orderflow.options import OptionTrade


class NetDrift:
    """Feed OptionTrade events via on_trade (e.g. engine.flow.on_trade).
    Resets at `anchor_hm` CT each day; trades before today's anchor are
    ignored. `max_dte` (e.g. 0) keeps only near expiries. With
    record=True, (ts, net_call, net_put) is kept after every counted trade."""

    def __init__(self, anchor_hm: str = "08:30", max_dte: int | None = None,
                 record: bool = False) -> None:
        self.anchor = time.fromisoformat(anchor_hm)
        self.max_dte = max_dte
        self.record = record
        self.net_call = 0.0
        self.net_put = 0.0
        self.history: list[tuple[int, float, float]] = []
        self._day = None

    @property
    def drift(self) -> float:
        return self.net_call - self.net_put

    def on_trade(self, t: OptionTrade) -> None:
        if t.source != "outright" or t.price is None or t.sign == 0:
            return
        dt = datetime.fromtimestamp(t.ts / NS, CT)
        if dt.time() < self.anchor:
            return
        if dt.date() != self._day:
            self._day, self.net_call, self.net_put = dt.date(), 0.0, 0.0
        if self.max_dte is not None and (t.contract.expiry_date - dt.date()).days > self.max_dte:
            return
        prem = t.sign * t.premium_usd
        if t.contract.cp == "C":
            self.net_call += prem
        else:
            self.net_put += prem
        if self.record:
            self.history.append((t.ts, self.net_call, self.net_put))

    def at(self, ts: int) -> float:
        """Recorded drift as of `ts` (last counted trade at or before it; 0
        if none yet today). Needs record=True."""
        import bisect
        i = bisect.bisect_right(self.history, (ts, float("inf"), float("inf")))
        if i == 0:
            return 0.0
        t0, c, p = self.history[i - 1]
        if datetime.fromtimestamp(t0 / NS, CT).date() != datetime.fromtimestamp(ts / NS, CT).date():
            return 0.0
        return c - p
