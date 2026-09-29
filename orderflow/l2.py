"""L2 -- his band rule -- as a bar-by-bar engine, so the bot can run it on
any 1-minute feed (MT5 US100.cash live, Databento MNQ in research).

A line-for-line port of research_nso.s1_his_band (primary variant), the
version tested on 2023 / 2024 / 2026:
  bands   VWAP anchored at 08:30 CT (typical price x volume), +/- 1 and 3
          standard deviations; ATR = mean 1-min range of the last 14 bars
  armed   price reached the 3rd band AND >= 10 closes between the 1st and
          3rd band (the bands are "destroyed")
  signal  a close back inside the 1st band, then a retest bar that touches
          the 1st band and closes back inside it -> fade toward VWAP at the
          next open; 09:00-14:30 CT (bar open time); the side resets
  filters the extreme must sit within 0.10 x daily ATR(14) of a key level
          (daily EMA100 / EMA200, prior-day and prior-week RTH high / low);
          stop = 1st band +/- ATR, target = VWAP, skip if target < 1R
  limits  max 3 trades per day; band state only updates while FLAT (as in
          the research loop, which evaluated signals only when flat)

`Levels` builds the key levels from daily bars and RTH bars; the engine
itself is pure (no I/O), so research and live use the same code.
"""
from __future__ import annotations

import statistics as st
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from orderflow.core import CT, NS

M1, M3, DANCE, MAX_DAY = 1.0, 3.0, 10, 3


@dataclass(slots=True)
class L2Signal:
    direction: int          # -1 short (upper bands), +1 long
    close: float            # signal bar close
    stop: float             # 1st band +/- ATR (price)
    target: float           # VWAP at the signal bar (price)
    extreme: float          # stretch extreme that passed the key-zone check
    ts: int                 # signal bar open time, ns


@dataclass(slots=True)
class _Side:
    hit3: bool = False
    dance: int = 0
    ext: float | None = None
    back: bool = False


def ema_last(xs: list[float], n: int) -> float:
    k, e = 2 / (n + 1), None
    for x in xs:
        e = x if e is None else e + k * (x - e)
    return e


@dataclass
class Levels:
    """Key levels for one session (research_nso.Ctx logic)."""
    values: list[float]
    zone: float

    @classmethod
    def build(cls, d: date, daily: list[tuple], rth_prev: list[tuple], rth_week: list[tuple]) -> "Levels":
        """daily: (ts_ns, o, h, l, c) bars strictly BEFORE session day d (needs 200+);
        rth_prev: the previous trading day's 08:30-15:00 bars; rth_week: the
        previous calendar week's (Mon-Fri) 08:30-15:00 bars. Bars are
        (ts, o, h, l, c[, v])."""
        closes = [x[4] for x in daily]
        trs = [max(daily[i][2], daily[i - 1][4]) - min(daily[i][3], daily[i - 1][4]) for i in range(1, len(daily))]
        datr = st.mean(trs[-14:])
        vals = [ema_last(closes, 100), ema_last(closes, 200)]
        for seg in (rth_prev, rth_week):
            if seg:
                vals += [max(b[2] for b in seg), min(b[3] for b in seg)]
        return cls(vals, 0.10 * datr)

    def near(self, px: float) -> bool:
        return any(abs(px - v) <= self.zone for v in self.values)


@dataclass
class L2Engine:
    levels: Levels
    tick: float = 0.25
    max_per_day: int = MAX_DAY
    pv: float = 0.0
    vv: float = 0.0
    p2: float = 0.0
    ranges: list[float] = field(default_factory=list)
    sides: dict = field(default_factory=lambda: {-1: _Side(), 1: _Side()})
    trades: int = 0                   # fills today (caller reports them via filled())
    last: tuple | None = None         # (vwap, sd, atr) after the latest bar

    def filled(self) -> None:
        self.trades += 1

    def on_bar(self, bar: tuple, flat: bool) -> L2Signal | None:
        """Feed one CLOSED 1-min RTH bar (ts_open_ns, o, h, l, c, v) in order,
        starting with the 08:30 CT bar. `flat` = no open position. Returns a
        signal to act on at the next bar's open, or None."""
        ts, o, h, l, c, v = bar[:6]
        tp = (h + l + c) / 3
        self.pv, self.vv, self.p2 = self.pv + tp * v, self.vv + v, self.p2 + tp * tp * v
        vw = self.pv / self.vv if self.vv else c
        sd = max(0.0, self.p2 / self.vv - vw * vw) ** 0.5 if self.vv else 0.0
        self.ranges.append(h - l)
        atr = st.mean(self.ranges[-14:])
        self.last = (vw, sd, atr)
        if not flat or self.trades >= self.max_per_day:
            return None
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        for side in (-1, 1):                               # -1: upper bands -> short
            k = self.sides[side]
            if side < 0:
                b1, b3 = vw + M1 * sd, vw + M3 * sd
                k.hit3 |= h >= b3 and sd > 0
                if b1 <= c <= b3:
                    k.dance += 1
                k.ext = h if k.ext is None else max(k.ext, h)
                inside = c < b1
            else:
                b1, b3 = vw - M1 * sd, vw - M3 * sd
                k.hit3 |= l <= b3 and sd > 0
                if b3 <= c <= b1:
                    k.dance += 1
                k.ext = l if k.ext is None else min(k.ext, l)
                inside = c > b1
            if not ("09:00" <= hm <= "14:30") or not (k.hit3 and k.dance >= DANCE):
                continue
            if not k.back:
                k.back = inside
                continue
            touch = h >= b1 - self.tick if side < 0 else l <= b1 + self.tick
            if touch and inside:
                ext = k.ext
                self.sides[side] = _Side()
                if not self.levels.near(ext):
                    continue
                stop = b1 + atr if side < 0 else b1 - atr
                if (stop - c) * side >= 0 or abs(vw - c) < abs(c - stop):
                    continue
                return L2Signal(side, c, stop, vw, ext, ts)
        return None


def previous_week(d: date) -> list[date]:
    """Mon-Fri of the calendar week before d (research_nso.Ctx)."""
    wk0 = d - timedelta(days=d.weekday() + 7)
    return [wk0 + timedelta(days=k) for k in range(5)]
