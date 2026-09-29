"""1-minute and daily bars from a running MT5 terminal (e.g. FTMO US100.cash),
in the same shape research_nso / orderflow.l2 use: (ts_ns, o, h, l, c, v)
with ts = bar OPEN time in real UTC nanoseconds, v = tick volume (CFDs
have no traded volume).

Server clock: FTMO (like most MT5 brokers) runs New York time + 7 h, so the
server's wall clock is always Chicago time + 8 h, across US DST changes.
MT5 returns server wall-clock seconds as if they were UTC; `to_real_ns`
converts them. `server_minus_ct` is checked against the live tick at start.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

from orderflow.core import CT, NS

SERVER_MINUS_CT_H = 8


class MT5Bars:
    def __init__(self, mt5, symbol: str, server_minus_ct_h: int = SERVER_MINUS_CT_H) -> None:
        self.mt5, self.symbol, self.off = mt5, symbol, server_minus_ct_h
        mt5.symbol_select(symbol, True)

    # -- clock -----------------------------------------------------------
    def check_clock(self) -> str:
        """'' if the latest tick, read with the CT+offset rule, is within 10 minutes
        of now; otherwise a warning (market closed, or a different server clock)."""
        tick = self.mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return "no tick"
        tick_ct = datetime.fromtimestamp(tick.time, timezone.utc).replace(tzinfo=None) - timedelta(hours=self.off)
        lag = (datetime.now(CT).replace(tzinfo=None) - tick_ct).total_seconds()
        if -120 <= lag <= 600:
            return ""
        return f"latest tick is {lag / 60:+.0f} min from now under the CT+{self.off}h rule (market closed or clock differs)"

    def to_real_ns(self, server_s: int) -> int:
        ct_wall = datetime.fromtimestamp(server_s, timezone.utc).replace(tzinfo=None) - timedelta(hours=self.off)
        return int(ct_wall.replace(tzinfo=CT).timestamp()) * NS

    def server_dt(self, d: date, hm: str) -> datetime:
        """Server wall-clock datetime (tz=UTC, as MT5 expects) for CT day d at HH:MM."""
        h, m = map(int, hm.split(":"))
        return datetime(d.year, d.month, d.day, h, m, tzinfo=timezone.utc) + timedelta(hours=self.off)

    # -- bars --------------------------------------------------------------
    def m1(self, d: date, a: str = "08:30", b: str = "15:00", closed_only: bool = True) -> list[tuple]:
        """1-min bars opening in [a, b) CT on day d. closed_only drops the bar still forming."""
        r = self.mt5.copy_rates_range(self.symbol, self.mt5.TIMEFRAME_M1,
                                      self.server_dt(d, a), self.server_dt(d, b) - timedelta(seconds=1))
        if r is None or len(r) == 0:
            return []
        out = [(self.to_real_ns(int(x["time"])), float(x["open"]), float(x["high"]), float(x["low"]),
                float(x["close"]), float(x["tick_volume"])) for x in r]
        lo, hi = self.to_real_ns(int(self.server_dt(d, a).timestamp())), self.to_real_ns(int(self.server_dt(d, b).timestamp()))
        out = [x for x in out if lo <= x[0] < hi]
        if closed_only and out and out[-1][0] + 60 * NS > time.time_ns():
            out = out[:-1]
        return out

    def m1_last(self, count: int = 700) -> list[tuple]:
        """The last `count` CLOSED 1-min bars (any session), oldest first."""
        r = self.mt5.copy_rates_from_pos(self.symbol, self.mt5.TIMEFRAME_M1, 0, count + 1)
        if r is None or len(r) == 0:
            return []
        out = [(self.to_real_ns(int(x["time"])), float(x["open"]), float(x["high"]), float(x["low"]),
                float(x["close"]), float(x["tick_volume"])) for x in r]
        if out and out[-1][0] + 60 * NS > time.time_ns():
            out = out[:-1]
        return out

    def daily_before(self, d: date, n: int = 300) -> list[tuple]:
        """D1 bars (ts_ns, o, h, l, c) whose server day is before d. A server
        day starts 17:00 New York = the CME session, so these are session bars."""
        r = self.mt5.copy_rates_from(self.symbol, self.mt5.TIMEFRAME_D1, datetime(d.year, d.month, d.day, tzinfo=timezone.utc), n)
        if r is None:
            return []
        out = [(int(x["time"]) * NS, float(x["open"]), float(x["high"]), float(x["low"]), float(x["close"]))
               for x in r if datetime.fromtimestamp(int(x["time"]), timezone.utc).date() < d]
        return out

    def trading_days(self, a: date, b: date) -> list[date]:
        """Days in [a, b] with an 08:30 CT 1-min bar (market open)."""
        out, d = [], a
        while d <= b:
            if d.weekday() < 5 and self.m1(d, "08:30", "08:35", closed_only=False):
                out.append(d)
            d += timedelta(days=1)
        return out
