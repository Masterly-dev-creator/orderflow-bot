"""python -m tests.test_filters  (also pytest-compatible).
Short-gamma fade veto and the 08:30-anchored VWAP it depends on."""
from datetime import datetime

from orderflow.core import CT, FootprintBar, LevelFootprint
from orderflow.filters import short_gamma_fade_veto
from orderflow.indicators import AnchoredVWAP

# ---------------------------------------------------------------- veto
assert short_gamma_fade_veto(-1, 105.0, 100.0, "short").startswith("short-gamma fade veto: short")
assert short_gamma_fade_veto(1, 95.0, 100.0, "short").startswith("short-gamma fade veto: long")
assert short_gamma_fade_veto(1, 105.0, 100.0, "short") == ""       # with the move: allowed
assert short_gamma_fade_veto(-1, 95.0, 100.0, "short") == ""
assert short_gamma_fade_veto(-1, 105.0, 100.0, "long") == ""       # long gamma: never vetoed
assert short_gamma_fade_veto(-1, 105.0, None, "short") == ""       # no RTH VWAP yet
assert short_gamma_fade_veto(-1, 105.0, 100.0, None) == ""         # no GEX (MGC/M6E/MES)
assert short_gamma_fade_veto(1, 100.0, 100.0, "short") == ""       # exactly at VWAP


# ---------------------------------------------------------------- anchored VWAP
def bar(y, mo, d, h, mi, levels, tick=0.25):
    ts = int(datetime(y, mo, d, h, mi, tzinfo=CT).timestamp()) * 1_000_000_000
    b = FootprintBar("T", 0, ts, tick)
    for t, (bid, ask) in levels.items():
        b.levels[t] = LevelFootprint(bid, ask)
    return b


v = AnchoredVWAP()
v.update(bar(2025, 11, 20, 8, 29, {400: (100, 100)}))       # pre-open: ignored
assert v.vwap is None
v.update(bar(2025, 11, 20, 8, 30, {400: (5, 5)}))           # 100.00 x10
v.update(bar(2025, 11, 20, 8, 31, {404: (0, 10)}))          # 101.00 x10
assert v.vwap == 100.5
v.update(bar(2025, 11, 20, 18, 0, {420: (0, 20)}))          # evening, same CT date: still accumulates
assert abs(v.vwap - (1000 + 1010 + 2100) / 40) < 1e-9
v.update(bar(2025, 11, 21, 2, 0, {430: (5, 5)}))            # next date, before its anchor: None
assert v.vwap is None
v.update(bar(2025, 11, 21, 8, 30, {440: (1, 1)}))           # fresh day starts at the anchor
assert v.vwap == 110.0
print("ALL FILTER TESTS PASSED — veto logic, anchored VWAP reset and pre-anchor None")
