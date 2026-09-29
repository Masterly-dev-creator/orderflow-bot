"""L2 engine + MT5 feed. The full equivalence with the tested research rule
(563 sessions, trade for trade) is research_l2_engine_check.py; these are
the fast unit checks."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from orderflow.core import CT, NS
from orderflow.l2 import L2Engine, Levels, ema_last, previous_week
from orderflow.mt5_feed import MT5Bars

# ---------------------------------------------------------------- levels
daily = [(i * 86400 * NS, 100.0, 101.0 + (i % 3), 99.0 - (i % 2), 100.0 + i * 0.1) for i in range(250)]
lv = Levels.build(date(2026, 9, 28), daily, [(0, 0, 110.0, 95.0, 0)], [(0, 0, 120.0, 90.0, 0)])
assert len(lv.values) == 6 and lv.values[2:] == [110.0, 95.0, 120.0, 90.0]
assert abs(lv.values[0] - ema_last([x[4] for x in daily], 100)) < 1e-9
assert lv.near(110.0 + lv.zone * 0.9) and not lv.near(105.0)
assert previous_week(date(2026, 9, 28)) == [date(2026, 9, 21 + k) for k in range(5)]   # Mon 28 -> Mon-Fri 21-25
print("levels passed")

# ---------------------------------------------------------------- engine
def bar(hm, o, h, l, c, v=100.0, d=date(2026, 9, 28)):
    t = datetime(d.year, d.month, d.day, int(hm[:2]), int(hm[3:]), tzinfo=CT)
    return (int(t.timestamp()) * NS, o, h, l, c, v)

eng = L2Engine(Levels([1e9], 1.0))                      # no key level near -> can never trade
assert eng.on_bar(bar("08:30", 100, 101, 99, 100), flat=True) is None
assert eng.last[0] == 100.0                             # VWAP of one bar = typical price
# not flat -> VWAP still updates, band state does not
before = (eng.sides[-1].dance, eng.sides[-1].ext)
eng.on_bar(bar("08:31", 100, 130, 99, 125), flat=False)
assert (eng.sides[-1].dance, eng.sides[-1].ext) == before and eng.last[0] > 100.0
# max trades per day blocks the band logic too
eng.trades = eng.max_per_day
assert eng.on_bar(bar("08:32", 125, 126, 124, 125), flat=True) is None and eng.sides[-1].ext == before[1]
print("engine passed")

# ---------------------------------------------------------------- MT5 feed clock
fake = SimpleNamespace(symbol_select=lambda s, on: True)
feed = MT5Bars(fake, "US100.cash")
# server wall clock 16:30 on 28 Sep = 08:30 CT (CDT, UTC-5) = 13:30 UTC
srv = int(datetime(2026, 9, 28, 16, 30, tzinfo=timezone.utc).timestamp())
assert feed.to_real_ns(srv) == int(datetime(2026, 9, 28, 13, 30, tzinfo=timezone.utc).timestamp()) * NS
assert feed.server_dt(date(2026, 9, 28), "08:30") == datetime(2026, 9, 28, 16, 30, tzinfo=timezone.utc)
# winter (CST, UTC-6): server 16:30 on 7 Dec = 08:30 CT = 14:30 UTC
srv = int(datetime(2026, 12, 7, 16, 30, tzinfo=timezone.utc).timestamp())
assert feed.to_real_ns(srv) == int(datetime(2026, 12, 7, 14, 30, tzinfo=timezone.utc).timestamp()) * NS
print("ALL L2 TESTS PASSED - levels, engine state rules, MT5 server clock (summer + winter)")
