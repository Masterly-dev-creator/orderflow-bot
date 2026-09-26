"""python -m tests.test_score_journal  (also pytest-compatible).
Journal scorer on synthetic 1-min bars: entry at the next bar open +1 tick,
target / stop / stop-first-if-both, flat alert, overlapping alerts skipped,
14:55 CT flatten, next-day flat time, pending when data is too recent."""
from datetime import datetime

from orderflow.config import INSTRUMENTS
from orderflow.core import CT
from score_journal import flat_time, score_symbol

NS = 1_000_000_000
MIN = 60 * NS
CFG = INSTRUMENTS["MNQ"]


def ts(h, m, d=21):
    return int(datetime(2025, 11, d, h, m, tzinfo=CT).timestamp()) * NS


def bars(start, rows):
    """rows: (open, high, low, close) per minute from `start`."""
    return [(start + k * MIN, *r) for k, r in enumerate(rows)]


def alert(t, action, stop=10.0, target=20.0, aid="x"):
    return dict(ts=t, symbol="MNQ", action=action, id=aid, stop_points=stop,
                target_points=target, price=100.0, strategy="t")


# flat time: same day before 14:55, next weekday after it (Fri -> Mon)
assert flat_time(ts(9, 0)) == ts(14, 55)
assert flat_time(ts(15, 30)) == ts(14, 55, d=24)            # 2025-11-21 is a Friday

T0 = ts(9, 0)
far = ts(14, 55) + MIN

# 1) long: entry at next bar open 100 (+1 tick = 100.25), target 20 pts -> 120.25
recs = bars(T0, [(100, 101, 99.5, 100.5), (100.5, 121, 100, 120)])
idx = [r[0] for r in recs]
out, pend = score_symbol([alert(T0 - 30 * NS, "buy")], recs + bars(far, [(120, 120, 120, 120)]),
                         idx + [far], CFG, 300, far + MIN)
t = out[0]
assert t["result"] == "target" and t["entry"] == 100.25 and t["exit"] == 120.25 and not pend
assert t["contracts"] == 10                                   # 300 // (10 pt x $2) = 15, capped at 10
assert abs(t["r"] - (20 * 10 * 2 - 2 * 0.75 * 10) / (10 * 10 * 2)) < 1e-9

# 2) short hit by stop; a bar touching both stop and target counts as the stop
recs = bars(T0, [(100, 100, 100, 100), (100, 111, 79, 100)])
out, _ = score_symbol([alert(T0, "sell")], recs, [r[0] for r in recs], CFG, 300, far)
assert out[0]["result"] == "stop" and out[0]["r"] < -1.0     # stop + slippage + commission

# 3) flat alert closes at the next bar open; overlapping alert skipped
recs = bars(T0, [(100, 101, 99, 100), (100, 102, 99, 101), (101, 103, 100, 102), (105, 106, 104, 105)])
al = [alert(T0, "buy", aid="a"), alert(T0 + MIN, "buy", aid="b"), alert(T0 + 3 * MIN - 1, "flat", aid="f")]
out, _ = score_symbol(al, recs, [r[0] for r in recs], CFG, 300, far)
assert [o["id"] for o in out] == ["a"] and out[0]["result"] == "flatten" and out[0]["exit"] == 104.75

# 4) no exit all day -> flat at 14:55 CT
recs = bars(T0, [(100, 101, 99, 100)]) + bars(ts(14, 55), [(103, 103, 103, 103)])
out, _ = score_symbol([alert(T0, "buy")], recs, [r[0] for r in recs], CFG, 300, far)
assert out[0]["result"] == "flatten" and out[0]["exit"] == 102.75

# 5) data does not reach the flat time yet -> pending, not scored
out, pend = score_symbol([alert(T0, "buy")], recs, [r[0] for r in recs], CFG, 300, ts(12, 0))
assert not out and len(pend) == 1

# 6) stop too wide for the risk budget -> recorded as skipped
out, _ = score_symbol([alert(T0, "buy", stop=500)], recs, [r[0] for r in recs], CFG, 300, far)
assert out[0]["r"] is None and "too wide" in out[0]["result"]
print("ALL JOURNAL-SCORER TESTS PASSED — entry/slippage, target, stop-first, flat alert, overlap, 14:55, pending")
