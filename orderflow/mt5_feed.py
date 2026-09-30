"""1-minute and daily bars from a running MT5 terminal (e.g. FTMO US100.cash),
in the same shape research_nso / orderflow.l2 use: (ts_ns, o, h, l, c, v)
with ts = bar OPEN time in real UTC nanoseconds, v = tick volume (CFDs
have no traded volume).

Server clock: MT5 returns server wall-clock seconds as if they were UTC;
`to_real_ns` converts them. FTMO-style servers run UTC+2 / UTC+3, but brokers
differ on WHEN they switch:
  rule "us"  switches with US DST -> always Chicago + 8 h (the assumption so far)
  rule "eu"  switches with EU DST (EET/EEST) -> Chicago + 7 h for ~1 week in
             late Oct / early Nov and ~2-3 weeks in March
The two rules agree most of the year, so `sync_clock()` (run at every session
start) measures the live tick and picks the rule that matches; each bar is then
converted with the offset in force at its own time, so history spanning a
switch stays correct. If neither rule matches, `sync_clock` says so and the
bots do not trade.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from orderflow.core import CT, NS

SERVER_MINUS_CT_H = 8                    # rule "us"
EU_SERVER_TZ = ZoneInfo("Europe/Athens")  # EET/EEST = UTC+2/+3 on EU DST dates (rule "eu")


class MT5Bars:
    def __init__(self, mt5, symbol: str, server_minus_ct_h: int = SERVER_MINUS_CT_H, rule: str = "us") -> None:
        self.mt5, self.symbol, self.off, self.rule = mt5, symbol, server_minus_ct_h, rule
        mt5.symbol_select(symbol, True)

    # -- clock -----------------------------------------------------------
    def server_utc_offset(self, utc: datetime, rule: str | None = None) -> timedelta:
        """Server wall clock minus real UTC at real time `utc` (tz-aware)."""
        if (rule or self.rule) == "eu":
            return utc.astimezone(EU_SERVER_TZ).utcoffset()
        return utc.astimezone(CT).utcoffset() + timedelta(hours=self.off)

    def sync_clock(self, max_tick_age_s: float = 600) -> str:
        """Pick the clock rule from the live tick. '' if a rule matches (switching rule if
        needed); otherwise a reason not to trade (stale tick / unknown server clock)."""
        tick = self.mt5.symbol_info_tick(self.symbol)
        if tick is None or not tick.time:
            return "no tick: cannot check the server clock"
        now = datetime.now(timezone.utc)
        measured = tick.time - now.timestamp()                  # server offset minus tick age
        matches = [r for r in ("us", "eu")
                   if -60 <= self.server_utc_offset(now, r).total_seconds() - measured <= max_tick_age_s]
        if not matches:
            return (f"server clock is UTC{measured / 3600:+.2f} h (tick age unknown): matches neither the US "
                    f"nor the EU DST rule -- not trading")
        if self.rule not in matches:
            self.rule = matches[0]
            print(f"MT5 clock: server follows the {self.rule.upper()} DST rule "
                  f"(now Chicago +{(self.server_utc_offset(now) - now.astimezone(CT).utcoffset()) / timedelta(hours=1):.0f} h)",
                  flush=True)
        return ""

    def check_clock(self) -> str:
        """'' if the latest tick, read with the current rule, is within 10 minutes of now."""
        tick = self.mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return "no tick"
        lag = (time.time_ns() - self.to_real_ns(int(tick.time))) / NS
        if -120 <= lag <= 600:
            return ""
        return f"latest tick is {lag / 60:+.0f} min from now under the {self.rule.upper()} clock rule (market closed or clock differs)"

    def to_real_ns(self, server_s: int) -> int:
        wall = datetime.fromtimestamp(server_s, timezone.utc)   # server wall clock, labelled UTC
        guess = wall - timedelta(hours=3)                       # close enough to pick the offset in force
        return int((wall - self.server_utc_offset(guess)).timestamp()) * NS

    def server_dt(self, d: date, hm: str) -> datetime:
        """Server wall-clock datetime (tz=UTC, as MT5 expects) for CT day d at HH:MM."""
        h, m = map(int, hm.split(":"))
        real = datetime(d.year, d.month, d.day, h, m, tzinfo=CT).astimezone(timezone.utc)
        return real + self.server_utc_offset(real)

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
