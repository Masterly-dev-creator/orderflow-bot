"""Session indicators, updated per closed bar via @hub.on_bar — the data
engine change here is narrow and additive: FootprintBar.session_id and
FootprintAggregator stamping it (see core.py/aggregator.py docstrings/
comments). No aggregation, book, or bar-construction logic changed."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, time

from orderflow.core import CT, NS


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


class AnchoredVWAP:
    """VWAP anchored at a fixed CT time each day (default 08:30, the RTH
    open) -- the VWAP the entry research used (replays started at 08:30).
    `vwap` is None before today's anchor (e.g. overnight), so nothing that
    depends on it fires on a stale value. Same traded-level weighting as
    SessionVWAP."""

    def __init__(self, anchor_hm: str = "08:30") -> None:
        self.anchor = time.fromisoformat(anchor_hm)
        self.vwap: float | None = None
        self._day = None
        self._pv = 0.0
        self._v = 0

    def update(self, bar) -> None:
        dt = datetime.fromtimestamp(bar.start_ts / NS, CT)
        if dt.time() < self.anchor:
            if dt.date() != self._day:
                self.vwap = None           # new day, before its anchor
            return
        if dt.date() != self._day:
            self._day, self._pv, self._v = dt.date(), 0.0, 0
        for tick, lv in bar.levels.items():
            if lv.total:
                self._pv += tick * bar.tick_size * lv.total
                self._v += lv.total
        self.vwap = self._pv / self._v if self._v else None


def resample(bars, minutes: int):
    """1-min (ts_ns, o, h, l, c[, v]) -> `minutes` bars, keyed by bar open time."""
    step, out = minutes * 60 * 10**9, {}
    for b in bars:
        ts, o, h, l, c = b[:5]
        k = ts - ts % step
        x = out.get(k)
        if x is None:
            out[k] = [k, o, h, l, c]
        else:
            x[2], x[3], x[4] = max(x[2], h), min(x[3], l), c
    return [tuple(v) for _, v in sorted(out.items())]


def adx(bars, n: int = 14) -> list:
    """Wilder ADX(n) per bar (None until ready). Same formula as the research
    check that found the ADX effect (research_l2_2025.py)."""
    out, tr, pdm, mdm = [None], [], [], []
    for i in range(1, len(bars)):
        h, l, pc, ph, pl = bars[i][2], bars[i][3], bars[i - 1][4], bars[i - 1][2], bars[i - 1][3]
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        up, dn = h - ph, pl - l
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
        out.append(None)
    atr, dxs, a = None, [], None
    for i in range(len(tr)):
        if i < n - 1:
            continue
        if atr is None:
            atr, sp, sm = sum(tr[:n]), sum(pdm[:n]), sum(mdm[:n])
        else:
            atr, sp, sm = atr - atr / n + tr[i], sp - sp / n + pdm[i], sm - sm / n + mdm[i]
        p, m = (100 * sp / atr, 100 * sm / atr) if atr else (0.0, 0.0)
        dx = 100 * abs(p - m) / (p + m) if p + m else 0.0
        dxs.append(dx)
        if len(dxs) == n:
            a = sum(dxs) / n
        elif len(dxs) > n:
            a = (a * (n - 1) + dx) / n
        out[i + 1] = a
    return out


def adx_before(bars_1m, ts_ns: int, minutes: int = 5, n: int = 14):
    """ADX of the last COMPLETED `minutes` bar that closed at or before ts_ns."""
    b = resample(bars_1m, minutes)
    a = adx(b, n)
    step = minutes * 60 * 10**9
    idx = [i for i, x in enumerate(b) if x[0] + step <= ts_ns]
    return a[idx[-1]] if idx else None
