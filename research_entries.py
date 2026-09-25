"""Entry-filter research on the 19 cached MNQ sessions, bar-level, free.
Reads calibration/bt_*.csv (written by run_bracket_eval.py: OHLC, delta,
VWAP, stack_score, ATR/stop/target/contracts per bar, GEX).

Method, fixed BEFORE looking at filter results:
  * time split: DEV = first 10 sessions (2025-10-13..11-25),
    HOLDOUT = last 9 (11-26..12-10). Filters are judged on DEV only; the
    HOLDOUT is looked at once, for the pre-registered list below.
  * pre-registered candidates (no searching over thresholds):
      base      |stack_score| >= 3, direction = sign (current rule)
      vwap      trade only on the VWAP side of the direction
      delta     bar delta has the same sign as the score
      mom15     close vs close 15 bars earlier agrees with the direction
      skip15    no entries in the first 15 minutes (08:30-08:44 CT)
      score5    |stack_score| >= 5
      long      longs only
      combos    vwap+delta, vwap+mom15, vwap+skip15
  * bar-level fills: entry at the next bar's open (+1 tick), SL/TP from the
    trigger bar's ATR plan, stop first if a bar touches both, flat at the
    last bar. Validated against the tick-level run before use.
"""
import csv
import glob
import os
import random
import statistics as st

from orderflow.config import INSTRUMENTS
from orderflow.risk import RiskPlan
from orderflow.trade import BracketManager

CFG = INSTRUMENTS["MNQ"]
N_DEV = 10


def load():
    out = {}
    for f in sorted(glob.glob("calibration/bt_*.csv")):
        if f.endswith("_trades.csv"):
            continue
        with open(f, newline="") as fh:
            out[os.path.basename(f)[3:13]] = list(csv.DictReader(fh))
    return dict(sorted(out.items()))


RULES = {
    "base":         lambda b, i, d: True,
    "vwap":         lambda b, i, d: (float(b[i]["close"]) - float(b[i]["vwap"])) * d > 0,
    "delta":        lambda b, i, d: int(b[i]["delta"]) * d > 0,
    "mom15":        lambda b, i, d: i >= 15 and (float(b[i]["close"]) - float(b[i - 15]["close"])) * d > 0,
    "skip15":       lambda b, i, d: i >= 15,
    "score5":       lambda b, i, d: abs(int(b[i]["stack_score"])) >= 5,
    "long":         lambda b, i, d: d > 0,
}
RULES["vwap+delta"] = lambda b, i, d: RULES["vwap"](b, i, d) and RULES["delta"](b, i, d)
RULES["vwap+mom15"] = lambda b, i, d: RULES["vwap"](b, i, d) and RULES["mom15"](b, i, d)
RULES["vwap+skip15"] = lambda b, i, d: RULES["vwap"](b, i, d) and RULES["skip15"](b, i, d)


def simulate(bars, rule, threshold=3):
    m = BracketManager(CFG, slippage_ticks=1, commission_per_side=0.75)
    for i, b in enumerate(bars):
        m.on_bar(float(b["open"]), float(b["high"]), float(b["low"]), i)
        sc = int(b["stack_score"])
        if abs(sc) < threshold or not b["atr"] or int(b["contracts"] or 0) <= 0:
            continue
        d = 1 if sc > 0 else -1
        if not rule(bars, i, d):
            continue
        sp, tp, n = float(b["stop_points"]), float(b["target_points"]), int(b["contracts"])
        c = float(b["close"])
        m.signal(d, RiskPlan(d, c, c - d * sp, c + d * tp, sp, tp, n, n * sp * CFG.point_value,
                             float(b["atr"]), float(b["gex_vol_mult"])))
    if bars:
        m.flatten(float(bars[-1]["close"]), len(bars))
    return m.closed


def stats(by_session):
    r = [p.r_multiple for ps in by_session.values() for p in ps]
    if not r:
        return "  0 trades"
    keys = [k for k, v in by_session.items() if v]
    random.seed(5)
    boots = sorted(st.mean([p.r_multiple for k in random.choices(keys, k=len(keys))
                            for p in by_session[k]] or [0]) for _ in range(3000))
    pnl = sum(p.pnl_usd for ps in by_session.values() for p in ps)
    return (f"{len(r):>4} trades  win {100 * sum(x > 0 for x in r) / len(r):3.0f}%  avg {st.mean(r):+.3f}R"
            f"  CI [{boots[75]:+.2f}, {boots[-76]:+.2f}]  net ${pnl:>+8,.0f}")


def main() -> None:
    sessions = load()
    keys = list(sessions)
    dev, hold = keys[:N_DEV], keys[N_DEV:]
    print(f"DEV {dev[0]}..{dev[-1]} ({len(dev)})   HOLDOUT {hold[0]}..{hold[-1]} ({len(hold)})")

    # validation: bar-level base vs the tick-level run on all 19
    tick = []
    for f in glob.glob("calibration/bt_*_trades.csv"):
        with open(f, newline="") as fh:
            tick += [float(t["r_multiple"]) for t in csv.DictReader(fh)]
    bar_all = {k: simulate(sessions[k], RULES["base"]) for k in keys}
    print(f"\nvalidation, all 19: tick-level {len(tick)} trades avg {st.mean(tick):+.3f}R | "
          f"bar-level{stats(bar_all)}")

    print(f"\n{'rule':<12} DEV")
    dev_res = {}
    for name, rule in RULES.items():
        res = {k: simulate(sessions[k], rule) for k in dev}
        dev_res[name] = res
        print(f"{name:<12}{stats(res)}")

    print(f"\n{'rule':<12} HOLDOUT (looked at once)")
    for name, rule in RULES.items():
        print(f"{name:<12}{stats({k: simulate(sessions[k], rule) for k in hold})}")


if __name__ == "__main__":
    main()
