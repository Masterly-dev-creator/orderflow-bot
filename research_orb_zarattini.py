"""Zarattini & Aziz (2023), "Can Day Trading Really Be Profitable?" -- their
5-minute ORB exactly as their public notebook describes, on MNQ 1-min.

PRE-REGISTERED (2026-09-30, before any result):
  data     cached MNQ.v.0 1-min, research_nso sessions 2023, 2024, 2025, 2026
  signal   5th 1-min close (08:34 CT) > 1st open (08:30) -> long; < -> short; = -> flat
  entry    open of the 6th bar (08:35 CT) + 1 tick slippage
  H/L      stop = opening-range low (long) / high (short); target 10R; else the close
  ATR      stop distance = 5% of the 14-day daily ATR (prior days); no target
  exits    stop / target on the 1-min bars (stop first when both; a gap past the
           stop fills at the open); otherwise the 14:59 bar's close
  sizing   1% of equity at risk, leverage capped at 4x notional; compounded
  costs    per MNQ per side 1 tick + $0.75 = 0.625 pt, applied to the notional traded
  PASS (each mode): daily Sharpe > 0 with day-bootstrap 95% CI lower bound > 0,
           and positive in at least 3 of the 4 years

  py research_orb_zarattini.py
"""
import math
import random
import statistics as st

import databento as db

import research_l2_2025 as Y25
import research_nso as R
from research_adam_profiles import Y25_main_period, load_year
from research_powell import daily_atr

TICK, COST = 0.25, 0.25 + 0.75 / 2.0
RISK, MAX_LEV = 0.01, 4.0


def day_trade(bars, atr, mode):
    """-> (daily return on equity, leverage used, R) or None."""
    if len(bars) < 300:
        return None
    o, c5 = bars[0][1], bars[4][4]
    side = 1 if c5 > o else -1 if c5 < o else 0
    if not side:
        return 0.0, 0.0, 0.0
    entry = bars[5][1] + side * TICK
    if mode == "HL":
        stop = min(b[3] for b in bars[:5]) if side > 0 else max(b[2] for b in bars[:5])
    else:
        stop = entry - side * 0.05 * atr
    dist = (entry - stop) * side
    if dist <= 0:
        return 0.0, 0.0, 0.0
    target = entry + side * 10 * dist if mode == "HL" else None
    exit_px = bars[-1][4]
    for b in bars[5:]:
        ts, bo, h, l, c, v = b
        if (l <= stop) if side > 0 else (h >= stop):
            exit_px = (min(bo, stop) if side > 0 else max(bo, stop))
            break
        if target is not None and ((h >= target) if side > 0 else (l <= target)):
            exit_px = target
            break
    lev = min(RISK / (dist / entry), MAX_LEV)
    ret = lev * (((exit_px - entry) * side - 2 * COST) / entry)
    return ret, lev, (exit_px - entry) * side / dist


def main() -> None:
    res = {"HL": {}, "ATR": {}}
    levs = {"HL": [], "ATR": []}
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
            daily = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                            for f in Y25.D1_FILES for r in db.DBNStore.from_file(f)})
        R.use_period(y)
        if y != "2025":
            daily = R.load_1d()
        for d, _, _ in R.sessions():
            bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            atr = daily_atr(daily, d)
            if atr is None or not bars or bars[0][0] != R.ct(d, "08:30"):
                continue
            for mode in res:
                x = day_trade(bars, atr, mode)
                if x:
                    res[mode][d.isoformat()] = x[0]
                    if x[1]:
                        levs[mode].append(x[1])
        print(f"{y} done", flush=True)

    sharpe = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    for mode, lab in (("HL", "H/L stop, 10R target"), ("ATR", "5% ATR stop, hold to close")):
        ks = sorted(res[mode])
        xs = [res[mode][k] for k in ks]
        random.seed(37)
        bs = sorted(sharpe(random.choices(xs, k=len(xs))) for _ in range(2000))
        eq, peak, mdd = 1.0, 1.0, 0.0
        for x in xs:
            eq *= 1 + x
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak)
        yrs = len(xs) / 252
        print(f"\n{lab}: {len(xs)} days  CAGR {100 * (eq ** (1 / yrs) - 1):+.1f}%  Sharpe {sharpe(xs):+.2f} "
              f"CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]  max DD {100 * mdd:.1f}%  "
              f"avg leverage {st.mean(levs[mode]):.2f}x (at the 4x cap {100 * sum(l >= MAX_LEV for l in levs[mode]) / len(levs[mode]):.0f}% of trades)")
        pos = 0
        for y in ("2023", "2024", "2025", "2026"):
            yx = [res[mode][k] for k in ks if k.startswith(y)]
            pos += sharpe(yx) > 0
            print(f"   {y}: Sharpe {sharpe(yx):+.2f}  return {100 * (math.prod(1 + x for x in yx) - 1):+.1f}%")
        print("   VERDICT:", "PASS" if sharpe(xs) > 0 and bs[50] > 0 and pos >= 3 else "FAIL")


if __name__ == "__main__":
    main()
