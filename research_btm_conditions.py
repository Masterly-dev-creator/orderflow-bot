"""Beat-the-Market paper, section 4 (Zarattini, Aziz & Barbon): do its
conditioning findings (found on SPY 2007-2024) hold for BTM on the Nasdaq-100
(MNQ 2023-2026)?

PRE-REGISTERED (2026-09-30, before any result). BTM daily return at 1x,
net of costs, all days (0 on days it does not trade), as in the paper:
  C1 VIX     Sharpe on days with VIX open >= 20 is higher than on VIX < 20
             (paper: Sharpe rises with VIX). CBOE VIX history.
  C2 RSI     regression of the daily return (bps) on the 5-day RSI of the
             previous RTH close has a NEGATIVE slope with t <= -1.65
  C3 NR4     after an NR4 day (yesterday's RTH range the smallest of the last
             4), mean return higher than on other days, Welch t >= 1.65
  C4 Wed     Wednesday mean higher than the other days, Welch t >= 1.65
  Each claim HOLDS only if the direction matches and (for C2-C4) |t| >= 1.65.

  py research_btm_conditions.py
"""
import csv
import math
import statistics as st
from datetime import datetime

import research_beat_the_market as B
import research_nso as R
from orderflow import btm
from research_adam_profiles import Y25_main_period, load_year


def welch(a, b):
    return (st.mean(a) - st.mean(b)) / math.sqrt(st.variance(a) / len(a) + st.variance(b) / len(b))


def rsi(closes, n=5):
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = st.mean(gains[:n]), st.mean(losses[:n])
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def main() -> None:
    vix = {datetime.strptime(r["DATE"], "%m/%d/%Y").date(): float(r["OPEN"])
           for r in csv.DictReader(open("calibration/VIX_History.csv"))}
    days, trade = [], set()
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
        R.use_period(y)
        trade |= {d for d, _, _ in R.sessions()}
        seen = {e[0] for e in days}
        for d in R.trading_days():
            x = B.rth_day(nq, nq_i, d)
            if x and d not in seen:
                bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
                days.append((d,) + x + (max(b[2] for b in bars) - min(b[3] for b in bars),))
    days.sort()
    rows = []                                  # (date, ret bps, vix, rsi5 prev, nr4 prev)
    for k, (d, o, c, v, rng) in enumerate(days):
        if k < 20 or d not in trade:
            continue
        sig = btm.sigma([btm.moves(e[1], e[2]) for e in days[k - 14:k]])
        if not sig:
            continue
        r = btm.day_result(o, days[k - 1][2][-1], c, v, sig, B.COST_PTS)[0] * 1e4
        prev_closes = [e[2][-1] for e in days[k - 20:k]]
        nr4 = days[k - 1][4] < min(e[4] for e in days[k - 4:k - 1])
        rows.append((d, r, vix.get(d), rsi(prev_closes), nr4))
    sh = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    print(f"{len(rows)} days, BTM on MNQ at 1x, daily returns in bps (net)\n")
    hi = [r for d, r, vx, *_ in rows if vx is not None and vx >= 20]
    lo = [r for d, r, vx, *_ in rows if vx is not None and vx < 20]
    c1 = sh(hi) > sh(lo)
    print(f"C1 VIX >= 20: {len(hi)} days Sharpe {sh(hi):+.2f} (mean {st.mean(hi):+.1f} bps)   "
          f"VIX < 20: {len(lo)} days Sharpe {sh(lo):+.2f} (mean {st.mean(lo):+.1f})  -> {'HOLDS' if c1 else 'does not hold'}")
    xs, ys = [x[3] for x in rows], [x[1] for x in rows]
    mx, my = st.mean(xs), st.mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    beta = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    resid = [y - my - beta * (x - mx) for x, y in zip(xs, ys)]
    se = math.sqrt(sum(e * e for e in resid) / (len(xs) - 2) / sxx)
    print(f"C2 RSI5 slope {beta:+.3f} bps per RSI point, t {beta / se:+.2f} (paper: -3.25)  -> "
          f"{'HOLDS' if beta / se <= -1.65 else 'does not hold'}")
    a = [r for _, r, _, _, n in rows if n]
    b = [r for _, r, _, _, n in rows if not n]
    t3 = welch(a, b)
    print(f"C3 after NR4: {len(a)} days mean {st.mean(a):+.1f} bps vs {st.mean(b):+.1f}, t {t3:+.2f} (paper 22 vs 12)  -> "
          f"{'HOLDS' if t3 >= 1.65 else 'does not hold'}")
    w = [r for d, r, *_ in rows if d.weekday() == 2]
    nw = [r for d, r, *_ in rows if d.weekday() != 2]
    t4 = welch(w, nw)
    print(f"C4 Wednesday: {len(w)} days mean {st.mean(w):+.1f} bps vs {st.mean(nw):+.1f}, t {t4:+.2f} (paper 18 vs ~11)  -> "
          f"{'HOLDS' if t4 >= 1.65 else 'does not hold'}")
    for wd, nm in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri")):
        x = [r for d, r, *_ in rows if d.weekday() == wd]
        print(f"     {nm}: {len(x)} days mean {st.mean(x):+.1f} bps  Sharpe {sh(x):+.2f}")


if __name__ == "__main__":
    main()
