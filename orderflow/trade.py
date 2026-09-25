"""Paper bracket trading: entry + stop loss + take profit from a RiskPlan.

Lifecycle (one position per symbol; triggers while flat only):
  1. signal at a bar close -> pending entry (direction, RiskPlan)
  2. next trade (live / MBO replay) or next bar open (bar mode) -> filled
     at that price + `slippage_ticks` against us; stop/target are re-anchored
     to the actual fill using the plan's stop/target DISTANCES
  3. exit on the first of: stop touched (filled at stop - slippage), target
     touched (limit, filled at target), or flatten() (session end / window
     end, at the given price)
Bar mode: if one bar reaches both stop and target, the stop is assumed to
come first (conservative -- the bar does not say which came first).

PnL is $ net of `commission_per_side` per contract per side. Slippage and
commission defaults are ASSUMPTIONS (typical micro-futures retail), not
measured -- set them to your broker's numbers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from orderflow.config import InstrumentConfig
from orderflow.risk import RiskPlan


@dataclass(slots=True)
class Position:
    symbol: str
    direction: int              # +1 long, -1 short
    contracts: int
    entry: float
    stop: float
    target: float
    entry_ts: int
    plan: RiskPlan
    tag: str = ""               # free text, e.g. GEX regime at entry
    exit: float | None = None
    exit_ts: int | None = None
    reason: str = ""            # "stop" | "target" | "flatten"
    pnl_usd: float = 0.0

    @property
    def r_multiple(self) -> float:
        """PnL in units of the planned risk (stop distance x contracts)."""
        risk = abs(self.entry - self.stop) * self.contracts * self._pv
        return self.pnl_usd / risk if risk else 0.0

    _pv: float = field(default=1.0, repr=False)


class BracketManager:
    def __init__(self, cfg: InstrumentConfig, slippage_ticks: int = 1,
                 commission_per_side: float = 0.75) -> None:
        self.cfg = cfg
        self.slip = slippage_ticks * cfg.tick_size
        self.commission = commission_per_side
        self.pending: tuple[int, RiskPlan, str] | None = None
        self.position: Position | None = None
        self.closed: list[Position] = []
        self.handlers: list[Callable[[str, Position], None]] = []   # ("open"/"close", pos)

    def on_event(self, fn: Callable[[str, Position], None]) -> Callable:
        self.handlers.append(fn)
        return fn

    def _emit(self, kind: str, pos: Position) -> None:
        for fn in self.handlers:
            fn(kind, pos)

    @property
    def flat(self) -> bool:
        return self.position is None and self.pending is None

    def signal(self, direction: int, plan: RiskPlan | None, tag: str = "") -> bool:
        """Queue an entry for the next price. Ignored unless flat, and when
        the plan is missing (ATR warm-up) or sized to 0 contracts."""
        if not self.flat or plan is None or plan.contracts <= 0:
            return False
        self.pending = (direction, plan, tag)
        return True

    def fill_now(self, direction: int, plan: RiskPlan | None, price: float, ts: int,
                 tag: str = "") -> bool:
        """Immediate entry at `price` (+ slippage), e.g. a stop-entry that
        triggered inside a bar. Same eligibility rules as signal()."""
        if not self.signal(direction, plan, tag):
            return False
        self._fill(price, ts)
        return True

    def _fill(self, price: float, ts: int) -> None:
        direction, plan, tag = self.pending
        self.pending = None
        entry = price + direction * self.slip
        self.position = Position(
            self.cfg.symbol, direction, plan.contracts, entry,
            entry - direction * plan.stop_points, entry + direction * plan.target_points,
            ts, plan, tag, _pv=self.cfg.point_value)
        self._emit("open", self.position)

    def _close(self, price: float, ts: int, reason: str) -> Position:
        p = self.position
        p.exit, p.exit_ts, p.reason = price, ts, reason
        gross = (price - p.entry) * p.direction * p.contracts * self.cfg.point_value
        p.pnl_usd = gross - 2 * self.commission * p.contracts
        self.position = None
        self.closed.append(p)
        self._emit("close", p)
        return p

    def on_trade(self, price: float, ts: int) -> Position | None:
        """Tick-level: fill a pending entry, or check stop / target."""
        if self.pending is not None:
            self._fill(price, ts)
            return None
        p = self.position
        if p is None:
            return None
        if (price - p.stop) * p.direction <= 0:
            return self._close(p.stop - p.direction * self.slip, ts, "stop")
        if (price - p.target) * p.direction >= 0:
            return self._close(p.target, ts, "target")
        return None

    def on_bar(self, open_: float, high: float, low: float, ts: int) -> Position | None:
        """Bar-level fallback for bar-only data (see module docstring)."""
        if self.pending is not None:
            self._fill(open_, ts)
        p = self.position
        if p is None:
            return None
        hit_stop = low <= p.stop if p.direction > 0 else high >= p.stop
        hit_tgt = high >= p.target if p.direction > 0 else low <= p.target
        if hit_stop:                                   # stop first if both
            return self._close(p.stop - p.direction * self.slip, ts, "stop")
        if hit_tgt:
            return self._close(p.target, ts, "target")
        return None

    def flatten(self, price: float, ts: int) -> Position | None:
        """Exit at `price` (market; slippage against us). Drops a pending entry."""
        self.pending = None
        if self.position is None:
            return None
        return self._close(price - self.position.direction * self.slip, ts, "flatten")


def summarize(trades: list[Position]) -> str:
    if not trades:
        return "no trades"
    wins = [t for t in trades if t.pnl_usd > 0]
    pnl = sum(t.pnl_usd for t in trades)
    by = {r: sum(t.reason == r for t in trades) for r in ("target", "stop", "flatten")}
    avg_r = sum(t.r_multiple for t in trades) / len(trades)
    return (f"{len(trades)} trades, {100 * len(wins) / len(trades):.0f}% winners, "
            f"net ${pnl:,.0f} (avg ${pnl / len(trades):,.1f}, {avg_r:+.2f}R)  "
            f"exits: {by['target']} target / {by['stop']} stop / {by['flatten']} flatten")
