"""Trades, reconstructed order book, footprint bars, session handling.

THE AGGRESSOR CONVENTION — get this backwards and every delta flips sign:

  Databento MBO (GLBX.MDP3):
  * action 'T' (trade): `side` IS the aggressor. This is the SOLE source
    of trade volume, price, and delta in this engine.
  * action 'F' (fill): reports a RESTING order's size being reduced.
    Confirmed via diagnose_volume.py against real Databento data: an
    ordinary trade is reported BOTH as a 'T' (aggressor side) AND as an
    'F' against the resting order on the other side (almost always a
    DIFFERENT order_id than the 'T'). Treating 'F' as a second trade
    source double-counted volume by ~2x across an entire session
    (measured: our F-derived volume alone was ~72,865 against a 74,532
    trades-schema total for the same window — i.e. nearly 100% overlap
    with the T-derived total). So 'F' updates book depth ONLY and never
    emits a Trade; 'T' alone drives every bar.
  * Feed ONLY the mbo schema — feeding trade/mbo together would
    independently double-count volume for the same reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from zoneinfo import ZoneInfo

from sortedcontainers import SortedDict

CT = ZoneInfo("America/Chicago")
NS = 1_000_000_000


class Side(Enum):
    BUY = "B"    # aggressor lifted the ask
    SELL = "S"   # aggressor hit the bid


@dataclass(slots=True)
class Trade:
    ts: int              # unix ns
    tick: int            # price in integer ticks — no float drift
    price: float
    size: int
    aggressor: Side

    @property
    def delta(self) -> int:
        return self.size if self.aggressor is Side.BUY else -self.size


@dataclass(slots=True)
class LevelFootprint:
    bid_vol: int = 0     # sell-aggressed volume at this price
    ask_vol: int = 0     # buy-aggressed volume at this price

    @property
    def total(self) -> int:
        return self.bid_vol + self.ask_vol


@dataclass(slots=True)
class FootprintBar:
    symbol: str
    bar_index: int
    start_ts: int
    tick_size: float
    open: float = 0.0
    high: float = float("-inf")
    low: float = float("inf")
    close: float = 0.0
    best_bid: float = 0.0
    best_ask: float = 0.0
    cvd: int = 0          # cumulative session delta at bar close
    session_id: int = 0   # session-start timestamp this bar belongs to —
                           # set by FootprintAggregator; lets external
                           # consumers (e.g. SessionVWAP) detect a session
                           # rollover directly instead of inferring it from
                           # cvd/delta behavior
    levels: dict[int, LevelFootprint] = field(default_factory=dict)

    def add(self, t: Trade) -> None:
        if self.open == 0.0:
            self.open = t.price
        if t.price > self.high:
            self.high = t.price
        if t.price < self.low:
            self.low = t.price
        self.close = t.price
        lv = self.levels.get(t.tick)
        if lv is None:
            lv = self.levels[t.tick] = LevelFootprint()
        if t.aggressor is Side.BUY:
            lv.ask_vol += t.size
        else:
            lv.bid_vol += t.size

    @property
    def delta(self) -> int:
        return sum(lv.ask_vol - lv.bid_vol for lv in self.levels.values())

    @property
    def volume(self) -> int:
        return sum(lv.total for lv in self.levels.values())


class OrderBook:
    """L3 orders aggregated to L2 price levels, keyed by integer tick.
    `apply()` takes normalized primitives (never databento types) and
    returns a Trade only for 'T' events (see module docstring); 'F'
    updates book depth but never emits a Trade."""

    __slots__ = ("orders", "bids", "asks")

    def __init__(self) -> None:
        self.orders: dict[int, list] = {}              # id -> [resting 'B'/'A', tick, size]
        self.bids: SortedDict[int, int] = SortedDict()  # ascending
        self.asks: SortedDict[int, int] = SortedDict()

    def best_bid(self) -> int | None:
        return self.bids.peekitem(-1)[0] if self.bids else None

    def best_ask(self) -> int | None:
        return self.asks.peekitem(0)[0] if self.asks else None

    def _level(self, side: str, tick: int, delta: int) -> None:
        book = self.bids if side == "B" else self.asks
        new = book.get(tick, 0) + delta
        if new > 0:
            book[tick] = new
        elif tick in book:
            del book[tick]

    def apply(self, action: str, side: str, tick: int, size: int,
              order_id: int, ts: int) -> Trade | None:
        o = self.orders.get(order_id)

        if action == "A":                               # new order
            self.orders[order_id] = [side, tick, size]
            self._level(side, tick, size)

        elif action == "C":                             # cancel; `size` = qty removed
            if o is None:
                return None
            removed = size if 0 < size < o[2] else o[2]
            o[2] -= removed
            self._level(o[0], o[1], -removed)
            if o[2] <= 0:
                del self.orders[order_id]

        elif action == "M":                             # modify; `size` = new total
            if o is None:
                return None
            self._level(o[0], o[1], -o[2])
            o[0], o[1], o[2] = side, tick, size
            self._level(side, tick, size)

        elif action == "F":                             # resting order filled
            if o is None:
                return None
            filled = min(size, o[2])
            o[2] -= filled
            self._level(o[0], o[1], -filled)
            if o[2] <= 0:
                del self.orders[order_id]
            # Book accounting only — NOT a separate trade. See module
            # docstring: real MBO pairs every ordinary fill with its own
            # 'T' record, which already reports this execution's
            # volume/price/side. Emitting a Trade here too double-counts.
            return None

        elif action == "T":                             # trade, side = aggressor
            agg = Side.BUY if side == "B" else Side.SELL
            return Trade(ts, tick, tick, size, agg)

        elif action == "R":                             # book cleared (session/auction)
            self.orders.clear()
            self.bids.clear()
            self.asks.clear()

        return None