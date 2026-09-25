"""python -m tests.test_trade  (also pytest-compatible).
Paper bracket lifecycle: pending -> fill with slippage, SL/TP re-anchored to
the fill, stop/target/flatten exits, PnL net of commission, R multiples,
bar-mode same-bar ambiguity, and the hub's per-trade hook ordering."""
from orderflow.config import InstrumentConfig
from orderflow.risk import RiskPlan
from orderflow.trade import BracketManager, summarize

CFG = InstrumentConfig("MNQ", "MNQZ5", 0.25, point_value=2.0)


def plan(direction, stop_pts=10.0, tgt_pts=20.0, n=3):
    return RiskPlan(direction, 100.0, 100.0 - direction * stop_pts, 100.0 + direction * tgt_pts,
                    stop_pts, tgt_pts, n, n * stop_pts * 2.0, 5.0, 1.0)


# ---- long: fill with 1 tick slippage, target hit
m = BracketManager(CFG, slippage_ticks=1, commission_per_side=0.75)
events = []
m.on_event(lambda k, p: events.append(k))
assert m.signal(1, plan(1))
assert not m.signal(-1, plan(-1)), "ignored while an entry is pending"
m.on_trade(101.0, 1)                                   # fill at 101.25 (slippage)
p = m.position
assert p.entry == 101.25 and p.stop == 91.25 and p.target == 121.25   # re-anchored to fill
assert not m.signal(1, plan(1)), "ignored while in a position"
assert m.on_trade(120.0, 2) is None                    # not yet
done = m.on_trade(121.25, 3)
assert done.reason == "target" and done.exit == 121.25
assert abs(done.pnl_usd - (20.0 * 3 * 2.0 - 2 * 0.75 * 3)) < 1e-9     # $120 - $4.50
assert abs(done.r_multiple - done.pnl_usd / (10.0 * 3 * 2.0)) < 1e-9
assert events == ["open", "close"] and m.flat

# ---- short: stop hit, filled 1 tick worse than the stop
m.signal(-1, plan(-1))
m.on_trade(100.0, 4)                                   # short fill 99.75
p = m.position
assert p.entry == 99.75 and p.stop == 109.75 and p.target == 79.75
done = m.on_trade(109.75, 5)
assert done.reason == "stop" and done.exit == 110.0
assert abs(done.pnl_usd - (-(110.0 - 99.75) * 3 * 2.0 - 4.5)) < 1e-9

# ---- flatten at window/session end, and a dropped pending entry
m.signal(1, plan(1))
m.on_trade(100.0, 6)
done = m.flatten(104.0, 7)
assert done.reason == "flatten" and done.exit == 103.75
m.signal(1, plan(1))
assert m.flatten(100.0, 8) is None and m.flat, "pending entry dropped"

# ---- no plan / zero size -> no trade
assert not m.signal(1, None)
assert not m.signal(1, plan(1, n=0))

# ---- bar mode: fills at next bar open; both levels in one bar -> stop first
b = BracketManager(CFG, slippage_ticks=0, commission_per_side=0.0)
b.signal(1, plan(1))
assert b.on_bar(100.0, 105.0, 95.0, 10) is None         # filled at 100, range inside
assert b.position.entry == 100.0
done = b.on_bar(100.0, 125.0, 85.0, 11)                  # touches both
assert done.reason == "stop" and done.exit == 90.0
b.signal(-1, plan(-1))
b.on_bar(100.0, 101.0, 99.0, 12)
assert b.on_bar(95.0, 96.0, 80.0, 13).reason == "target"

# fill_now: immediate stop-entry fill with slippage; refused when not flat
f = BracketManager(CFG, slippage_ticks=1, commission_per_side=0.0)
assert f.fill_now(1, plan(1), 100.0, 20) and f.position.entry == 100.25
assert not f.fill_now(-1, plan(-1), 100.0, 21)
assert not BracketManager(CFG).fill_now(1, None, 100.0, 22)

assert summarize([]) == "no trades"
s = summarize(m.closed)
assert s.startswith("3 trades") and "1 target / 1 stop / 1 flatten" in s

# ---- hub hook: trade handlers see each trade before bar aggregation
from datetime import datetime  # noqa: E402

from orderflow.core import CT  # noqa: E402
from orderflow.hub import MarketDataHub  # noqa: E402


class Rec:
    def __init__(self, side, price, size, ts):
        self.action, self.side, self.price, self.size = "T", side, round(price * 1e9), size
        self.order_id, self.ts_event = 0, ts


T0 = int(datetime(2025, 11, 18, 12, 0, tzinfo=CT).timestamp() * 1e9)
hub = MarketDataHub()
hub.register(InstrumentConfig("TEST", "TEST", 0.25))
seen = []
hub.on_trade(lambda s, t: seen.append(("trade", t.price)))
hub.on_bar(lambda s, bar: seen.append(("bar", bar.close)))
hub.process_record("TEST", Rec("B", 5000.0, 1, T0))
hub.process_record("TEST", Rec("B", 5001.0, 1, T0 + 61 * 10**9))   # next minute closes bar 0
assert seen == [("trade", 5000.0), ("trade", 5001.0), ("bar", 5000.0)], seen
print("ALL TRADE TESTS PASSED — fills, slippage, SL/TP re-anchoring, exits, PnL, R, bar mode, hub hook")
