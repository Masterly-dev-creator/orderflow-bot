"""Order flow signals, built on closed FootprintBars via @hub.on_bar —
data engine (core.py/aggregator.py/hub.py) untouched, per invariant 5.

VOLUME IMBALANCE (diagonal comparison, standard footprint convention):
  buy imbalance at tick T:  ask_vol[T] vs bid_vol[T-1] (one tick below)
  sell imbalance at tick T: bid_vol[T] vs ask_vol[T+1] (one tick above)
This isolates directional aggression between adjacent price levels, rather
than comparing bid/ask at the SAME price (which mixes both sides normally
at every level and tells you little on its own).
"""
from __future__ import annotations

# Placeholder, like config.py's imbalance_ratio/stack_depth — NOT
# calibrated. Without a floor, a level with ask_vol=1 next to an empty
# level below (bid_vol=0) has an "infinite" ratio and gets flagged as
# noise. Needs real tuning against your data before trusting signals.
MIN_IMBALANCE_VOLUME = 3


def level_imbalances(bar, imbalance_ratio: float,
                      min_volume: int = MIN_IMBALANCE_VOLUME) -> dict[int, str]:
    """Returns {tick: "buy"|"sell"} for every level in `bar` that shows a
    diagonal volume imbalance at or above `imbalance_ratio`. Levels below
    `min_volume` on the driving side are skipped (avoids flagging noise
    from a single-contract level next to an empty one)."""
    imbalances: dict[int, str] = {}
    for tick, lv in bar.levels.items():
        if lv.ask_vol >= min_volume:
            below = bar.levels.get(tick - 1)
            bid_below = below.bid_vol if below else 0
            if bid_below == 0 or lv.ask_vol / bid_below >= imbalance_ratio:
                imbalances[tick] = "buy"
                continue
        if lv.bid_vol >= min_volume:
            above = bar.levels.get(tick + 1)
            ask_above = above.ask_vol if above else 0
            if ask_above == 0 or lv.bid_vol / ask_above >= imbalance_ratio:
                imbalances[tick] = "sell"
    return imbalances
def stacked_imbalances(bar, imbalance_ratio: float, stack_depth: int,
                        min_volume: int = MIN_IMBALANCE_VOLUME) -> list[tuple[int, int, str]]:
    """Finds maximal runs of `stack_depth`+ CONSECUTIVE ticks imbalanced in
    the same direction (standard "stacked imbalance" footprint signal —
    sustained one-directional aggression through a price range, not a
    single noisy level). Returns a list of (start_tick, end_tick,
    direction) for each qualifying run, ticks in ascending order within
    each run. Built on level_imbalances(), so the same min_volume floor
    and uncalibrated imbalance_ratio caveat applies."""
    imb = level_imbalances(bar, imbalance_ratio, min_volume)
    if not imb:
        return []

    stacks: list[tuple[int, int, str]] = []
    ticks = sorted(imb)
    run_start = ticks[0]
    run_dir = imb[ticks[0]]

    def flush(end_tick: int) -> None:
        length = end_tick - run_start + 1
        if length >= stack_depth:
            stacks.append((run_start, end_tick, run_dir))

    prev = ticks[0]
    for tick in ticks[1:]:
        same_run = (tick == prev + 1) and (imb[tick] == run_dir)
        if not same_run:
            flush(prev)
            run_start = tick
            run_dir = imb[tick]
        prev = tick
    flush(prev)

    return stacks
def stack_score(bar, imbalance_ratio: float, stack_depth: int,
                 min_volume: int = MIN_IMBALANCE_VOLUME) -> int:
    """Net directional conviction from stacked imbalances: (# buy stacks)
    minus (# sell stacks) for this bar. Chosen over a bare "has a stack"
    boolean because at typical thresholds most liquid-market bars contain
    AT LEAST ONE stack in either direction (measured on real MNQ data:
    101 of 119 bars had one) — so presence alone doesn't discriminate.
    What DOES discriminate, per that same data: strong-conviction bars
    have MANY stacks, lopsided toward one direction (e.g. a +4598-delta
    bar had 17 buy stacks, 0 sell); flat bars have few stacks, split
    between both directions. This score captures that lopsidedness as a
    single signed number — positive means buy-dominant, negative
    sell-dominant, near zero means no real conviction either way."""
    stacks = stacked_imbalances(bar, imbalance_ratio, stack_depth, min_volume)
    n_buy = sum(1 for _, _, d in stacks if d == "buy")
    n_sell = sum(1 for _, _, d in stacks if d == "sell")
    return n_buy - n_sell
from dataclasses import dataclass


@dataclass
class Divergence:
    kind: str          # "bullish" or "bearish"
    bar_index: int      # index (in the bars list passed to detect_divergence) of the second swing point
    price_a: float
    price_b: float
    cvd_a: int
    cvd_b: int


def find_swings(bars: list, lookback: int = 3) -> list[tuple[int, str, float, int]]:
    """Simple, transparent swing detector: bar i is a swing high if its
    high is the max among bars[i-lookback : i+lookback+1]; swing low is
    the mirror (min of low). Returns (index, "high"|"low", price, cvd)
    for every qualifying bar, in order. `lookback` is another uncalibrated
    parameter, like imbalance_ratio/stack_depth — needs real tuning."""
    swings: list[tuple[int, str, float, int]] = []
    n = len(bars)
    for i in range(lookback, n - lookback):
        window = bars[i - lookback: i + lookback + 1]
        if bars[i].high == max(b.high for b in window):
            swings.append((i, "high", bars[i].high, bars[i].cvd))
        if bars[i].low == min(b.low for b in window):
            swings.append((i, "low", bars[i].low, bars[i].cvd))
    return swings


def detect_divergence(bars: list, lookback: int = 3) -> list[Divergence]:
    """Compares CONSECUTIVE swing points of the same type (high-vs-prior-
    high, low-vs-prior-low) for price/CVD divergence:
      bearish: price higher high, CVD lower high (weakening buy pressure
               on a new price high)
      bullish: price lower low, CVD higher low (weakening sell pressure
               on a new price low)
    Requires at least two swings of the same type to compare."""
    swings = find_swings(bars, lookback)
    highs = [s for s in swings if s[1] == "high"]
    lows = [s for s in swings if s[1] == "low"]
    out: list[Divergence] = []

    for (i_a, _, price_a, cvd_a), (i_b, _, price_b, cvd_b) in zip(highs, highs[1:]):
        if price_b > price_a and cvd_b < cvd_a:
            out.append(Divergence("bearish", i_b, price_a, price_b, cvd_a, cvd_b))

    for (i_a, _, price_a, cvd_a), (i_b, _, price_b, cvd_b) in zip(lows, lows[1:]):
        if price_b < price_a and cvd_b > cvd_a:
            out.append(Divergence("bullish", i_b, price_a, price_b, cvd_a, cvd_b))

    return out
@dataclass
class Trigger:
    bar_index: int
    kind: str            # "bullish" or "bearish"
    reason: str           # human-readable: what combination fired
    stack_score: int
    divergence: "Divergence | None"


# Placeholder, like the other thresholds — needs real tuning.
DEFAULT_TRIGGER_THRESHOLD = 3


def combined_triggers(bars: list, imbalance_ratio: float, stack_depth: int,
                       swing_lookback: int = 3,
                       trigger_threshold: int = DEFAULT_TRIGGER_THRESHOLD) -> list[Trigger]:
    """Cross-validates stack_score against delta divergence: a trigger
    fires only when both signals agree in direction, which is a stronger
    claim than either alone. Two ways to fire:
      1. A divergence's confirming bar ALSO shows a same-direction
         stack_score on that same bar -> strongest combined signal.
      2. Absent a divergence, a stack_score beyond trigger_threshold on
         its own -> weaker, single-signal trigger (kept distinct via
         `reason` so downstream logic can weight them differently).
    """
    divergences = detect_divergence(bars, swing_lookback)
    div_by_bar = {d.bar_index: d for d in divergences}

    triggers: list[Trigger] = []
    for i, bar in enumerate(bars):
        score = stack_score(bar, imbalance_ratio, stack_depth)
        div = div_by_bar.get(i)

        if div is not None:
            div_dir = "bullish" if div.kind == "bullish" else "bearish"
            score_dir = "bullish" if score > 0 else "bearish" if score < 0 else None
            if score_dir == div_dir:
                triggers.append(Trigger(i, div_dir,
                                         f"{div_dir} divergence confirmed by stack_score={score:+d}",
                                         score, div))
                continue

        if score >= trigger_threshold:
            triggers.append(Trigger(i, "bullish",
                                     f"stack_score={score:+d} >= threshold (no divergence)",
                                     score, None))
        elif score <= -trigger_threshold:
            triggers.append(Trigger(i, "bearish",
                                     f"stack_score={score:+d} <= -threshold (no divergence)",
                                     score, None))

    return triggers