"""python tests/test_signals.py  (also pytest-compatible)."""
from dataclasses import dataclass

from orderflow.core import FootprintBar, LevelFootprint
from orderflow.signals import (
    level_imbalances,
    stacked_imbalances,
    stack_score,
    find_swings,
    detect_divergence,
)

# --- level_imbalances ---

bar = FootprintBar("TEST", 0, 0, 0.25)

# tick 100: ask_vol=12, tick 99 (below): bid_vol=3 -> ratio 4.0 -> buy imbalance @ ratio>=3
bar.levels[100] = LevelFootprint(bid_vol=1, ask_vol=12)
bar.levels[99] = LevelFootprint(bid_vol=3, ask_vol=1)

# tick 110: bid_vol=15, tick 111 (above): ask_vol=2 -> ratio 7.5 -> sell imbalance
bar.levels[110] = LevelFootprint(bid_vol=15, ask_vol=1)
bar.levels[111] = LevelFootprint(bid_vol=1, ask_vol=2)

# tick 120: ask_vol=2 (below min_volume=3) -> must NOT be flagged even
# though tick 119 has bid_vol=0 (infinite ratio) — this is exactly the
# noise case min_volume exists to filter
bar.levels[120] = LevelFootprint(bid_vol=0, ask_vol=2)

imb = level_imbalances(bar, imbalance_ratio=3.0)

assert imb.get(100) == "buy", imb
assert imb.get(110) == "sell", imb
assert 120 not in imb, imb
assert len(imb) == 2, imb

print("ALL TESTS PASSED — diagonal volume imbalance detection verified")

# --- stacked_imbalances ---

bar2 = FootprintBar("TEST", 0, 0, 0.25)

# Build a 3-tick consecutive buy stack: ticks 200,201,202 each have a
# strong buy imbalance vs the tick below them
bar2.levels[199] = LevelFootprint(bid_vol=2, ask_vol=1)
bar2.levels[200] = LevelFootprint(bid_vol=1, ask_vol=10)   # ratio vs 199: 10/2=5
bar2.levels[201] = LevelFootprint(bid_vol=1, ask_vol=8)    # ratio vs 200: 8/1=8
bar2.levels[202] = LevelFootprint(bid_vol=1, ask_vol=6)    # ratio vs 201: 6/1=6
bar2.levels[203] = LevelFootprint(bid_vol=5, ask_vol=1)    # not part of stack (no imbalance)

# An isolated buy imbalance elsewhere, too short to count as a stack (depth 1 < 3)
bar2.levels[300] = LevelFootprint(bid_vol=1, ask_vol=9)    # ratio vs 299 (missing/0): flagged
bar2.levels[301] = LevelFootprint(bid_vol=5, ask_vol=1)    # breaks the run — not imbalanced

stacks = stacked_imbalances(bar2, imbalance_ratio=3.0, stack_depth=3)

assert stacks == [(200, 202, "buy")], stacks

print("ALL TESTS PASSED — stacked imbalance detection verified")

# --- stack_score ---

# Reuse bar2: one 3-tick buy stack, no sell stack -> score should be +1
assert stack_score(bar2, imbalance_ratio=3.0, stack_depth=3) == 1

# A bar with two buy stacks and one sell stack -> net score +1
bar3 = FootprintBar("TEST", 0, 0, 0.25)
# buy stack A: ticks 10-12
bar3.levels[9] = LevelFootprint(bid_vol=2, ask_vol=1)
bar3.levels[10] = LevelFootprint(bid_vol=1, ask_vol=10)
bar3.levels[11] = LevelFootprint(bid_vol=1, ask_vol=8)
bar3.levels[12] = LevelFootprint(bid_vol=1, ask_vol=6)
# buy stack B: ticks 20-22
bar3.levels[19] = LevelFootprint(bid_vol=2, ask_vol=1)
bar3.levels[20] = LevelFootprint(bid_vol=1, ask_vol=9)
bar3.levels[21] = LevelFootprint(bid_vol=1, ask_vol=7)
bar3.levels[22] = LevelFootprint(bid_vol=1, ask_vol=5)
# sell stack: ticks 30-32
bar3.levels[30] = LevelFootprint(bid_vol=10, ask_vol=1)
bar3.levels[31] = LevelFootprint(bid_vol=8, ask_vol=1)
bar3.levels[32] = LevelFootprint(bid_vol=6, ask_vol=1)
bar3.levels[33] = LevelFootprint(bid_vol=2, ask_vol=1)

assert stack_score(bar3, imbalance_ratio=3.0, stack_depth=3) == 1  # 2 buy - 1 sell

print("ALL TESTS PASSED — stack_score (net conviction) verified")

# --- swing detection and delta divergence ---

class FakeBar:
    """Minimal stand-in — detect_divergence only reads .high/.low/.cvd."""
    def __init__(self, high, low, cvd):
        self.high, self.low, self.cvd = high, low, cvd


# Bearish case: price makes a HIGHER high (100 -> 105) while CVD makes a
# LOWER high (50 -> 30) -> weakening buy pressure on the new high.
# Trailing bar added so the swing @ i=6 has a full lookback=2 window.
bearish_bars = [
    FakeBar(90, 85, 10), FakeBar(95, 88, 30), FakeBar(100, 92, 50),   # swing high @ i=2: price=100, cvd=50
    FakeBar(96, 90, 40), FakeBar(92, 88, 35),                        # dip between highs
    FakeBar(98, 90, 20), FakeBar(105, 95, 30), FakeBar(99, 92, 25),  # swing high @ i=6: price=105, cvd=30
    FakeBar(94, 88, 20),                                              # trailing bar for i=6's window
]
divs = detect_divergence(bearish_bars, lookback=2)
bearish = [d for d in divs if d.kind == "bearish"]
assert len(bearish) == 1, divs
assert bearish[0].price_a == 100 and bearish[0].price_b == 105
assert bearish[0].cvd_a == 50 and bearish[0].cvd_b == 30

# Bullish case: price makes a LOWER low (50 -> 45) while CVD makes a
# HIGHER low (-50 -> -20) -> weakening sell pressure on the new low.
bullish_bars = [
    FakeBar(65, 60, 10), FakeBar(58, 52, -20), FakeBar(55, 50, -50),   # swing low @ i=2: price=50, cvd=-50
    FakeBar(58, 53, -30), FakeBar(60, 56, -25),                        # bounce between lows
    FakeBar(56, 51, -10), FakeBar(50, 45, -20), FakeBar(53, 48, -15),  # swing low @ i=6: price=45, cvd=-20
    FakeBar(55, 50, -10),                                               # trailing bar for i=6's window
]
divs2 = detect_divergence(bullish_bars, lookback=2)
bullish = [d for d in divs2 if d.kind == "bullish"]
assert len(bullish) == 1, divs2
assert bullish[0].price_a == 50 and bullish[0].price_b == 45
assert bullish[0].cvd_a == -50 and bullish[0].cvd_b == -20

print("ALL TESTS PASSED — swing detection and delta divergence verified")
from orderflow.signals import combined_triggers, Trigger

# Build a small bar series where bar 6 is both a confirmed bullish
# divergence point (reusing the bullish_bars swing structure) AND has a
# positive stack_score, by giving it real footprint levels forming a buy
# stack. bullish_bars entries are FakeBar (no .levels), so build proper
# FootprintBar objects instead, carrying the same high/low/cvd structure.
trig_bars = []
hlcvd = [(65, 60, 10), (58, 52, -20), (55, 50, -50), (58, 53, -30),
         (60, 56, -25), (56, 51, -10), (50, 45, -20), (53, 48, -15), (55, 50, -10)]
for i, (h, l, cvd) in enumerate(hlcvd):
    b = FootprintBar("TEST", i, 0, 0.25)
    b.high, b.low, b.cvd = h, l, cvd
    trig_bars.append(b)

# Give bar index 6 (the confirming swing low, price=45, cvd=-20) a real
# buy stack so its stack_score is positive
trig_bars[6].levels[199] = LevelFootprint(bid_vol=2, ask_vol=1)
trig_bars[6].levels[200] = LevelFootprint(bid_vol=1, ask_vol=10)
trig_bars[6].levels[201] = LevelFootprint(bid_vol=1, ask_vol=8)
trig_bars[6].levels[202] = LevelFootprint(bid_vol=1, ask_vol=6)

triggers = combined_triggers(trig_bars, imbalance_ratio=3.0, stack_depth=3, swing_lookback=2)
confirmed = [t for t in triggers if t.divergence is not None]
assert len(confirmed) == 1, triggers
assert confirmed[0].bar_index == 6 and confirmed[0].kind == "bullish"
assert "confirmed by stack_score" in confirmed[0].reason

print("ALL TESTS PASSED — combined stack_score + divergence triggers verified")