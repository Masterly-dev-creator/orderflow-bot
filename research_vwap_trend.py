"""Zarattini & Aziz (2023), "VWAP: The Holy Grail for Day Trading Systems"
(QQQ, 2018 - Sep 2023, Sharpe 2.1) on MNQ 1-min 2023-2026 -- mostly after the
paper's sample.

PRE-REGISTERED (2026-09-30, before any result): from the first 1-min close
(08:30 CT bar) on, the position for the next minute is long if that minute's
close > VWAP (RTH, typical price x volume), short if below; flip on every
cross; flat at the close. Costs per MNQ per side 1 tick + $0.75 = 0.625 pt.
1x notional. PASS: daily Sharpe > 0 with day-bootstrap 95% CI lower bound > 0
and positive in >= 3 of the 4 years.

  py research_vwap_trend.py
"""
import math
import random
import statistics as st

import research_beat_the_market as B
import research_nso as R
from research_adam_profiles import Y25_main_period, load_year


def day(o, closes, vwap, cost):
    n = len(closes)
    expo = [0] * n
    for m in range(n - 1):
        expo[m + 1] = 1 if closes[m] > vwap[m] else -1 if closes[m] < vwap[m] else expo[m]
    pnl = sum(expo[m] * (closes[m] - closes[m - 1]) for m in range(1, n))
    ch = sum(abs(expo[m] - expo[m - 1]) for m in range(1, n)) + abs(expo[-1])
    return (pnl - ch * cost) / o, ch


def main() -> None:
    res, gross, flips = {}, {}, []
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
        R.use_period(y)
        for d, _, _ in R.sessions():
            x = B.rth_day(nq, nq_i, d)
            if not x:
                continue
            r, ch = day(*x, B.COST_PTS)
            res[d.isoformat()] = r
            gross[d.isoformat()] = day(*x, 0.0)[0]
            flips.append(ch)
    sh = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    ks = sorted(res)
    xs = [res[k] for k in ks]
    random.seed(37)
    bs = sorted(sh(random.choices(xs, k=len(xs))) for _ in range(2000))
    print(f"{len(ks)} days, {st.mean(flips) / 2:.1f} round trips a day on average")
    print(f"  gross (no costs): Sharpe {sh([gross[k] for k in ks]):+.2f}   {100 * 252 * st.mean(gross[k] for k in ks):+.1f}%/yr")
    print(f"  net:              Sharpe {sh(xs):+.2f} CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]   {100 * 252 * st.mean(xs):+.1f}%/yr")
    pos = 0
    for y in ("2023", "2024", "2025", "2026"):
        yx = [res[k] for k in ks if k.startswith(y)]
        pos += sh(yx) > 0
        print(f"     {y}: net Sharpe {sh(yx):+.2f}")
    print("  VERDICT:", "PASS" if sh(xs) > 0 and bs[50] > 0 and pos >= 3 else "FAIL")


if __name__ == "__main__":
    main()
