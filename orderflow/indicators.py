"""Session indicators, updated per closed bar via @hub.on_bar — the data
engine change here is narrow and additive: FootprintBar.session_id and
FootprintAggregator stamping it (see core.py/aggregator.py docstrings/
comments). No aggregation, book, or bar-construction logic changed."""
from __future__ import annotations
from dataclasses import dataclass


@dataclass
class SessionVWAP:
    """Volume-weighted average price, anchored to the same session that
    resets CVD (bar.session_id, set by FootprintAggregator). Computed
    from each bar's actual traded price levels, not an OHLC average."""
    vwap: float = 0.0
    upper_1sd: float = 0.0
    lower_1sd: float = 0.0
    upper_2sd: float = 0.0
    lower_2sd: float = 0.0
    _pv: float = 0.0        # sum(price * volume)
    _p2v: float = 0.0       # sum(price^2 * volume) — for volume-weighted variance
    _v: int = 0             # total volume
    _session_id: int | None = None

    def _reset(self, session_id: int) -> None:
        self._session_id = session_id
        self.vwap = 0.0
        self.upper_1sd = self.lower_1sd = 0.0
        self.upper_2sd = self.lower_2sd = 0.0
        self._pv = self._p2v = 0.0
        self._v = 0

    def update(self, bar) -> None:
        if bar.session_id != self._session_id:
            self._reset(bar.session_id)
        for tick, lv in bar.levels.items():
            price = tick * bar.tick_size
            vol = lv.total
            if vol == 0:
                continue
            self._pv += price * vol
            self._p2v += price * price * vol
            self._v += vol
        if self._v == 0:
            return
        self.vwap = self._pv / self._v
        variance = max(0.0, self._p2v / self._v - self.vwap ** 2)
        sd = variance ** 0.5
        self.upper_1sd = self.vwap + sd
        self.lower_1sd = self.vwap - sd
        self.upper_2sd = self.vwap + 2 * sd
        self.lower_2sd = self.vwap - 2 * sd