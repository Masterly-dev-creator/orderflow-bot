"""Zarattini, Aziz & Barbon (2024), "Beat the Market: An Effective Intraday
Momentum Strategy for the S&P500 ETF (SPY)" + Concretum's night-gap reversal,
replicated on MNQ 1-min (the authors' code logic, pasted 2026-09-30).

PRE-REGISTERED (2026-09-30, before any result):
  data     cached MNQ.v.0 1-min, RTH 08:30-15:00 CT, 2023, 2024, 2025, 2026
           periods (holidays out; roll weeks traded-out but kept for history)
  noise    move_open(m) = |close_m / open - 1|; sigma(m) = mean of move_open at
           the same minute over the previous 14 days (>= 13 needed)
  bands    UB = max(open, prev RTH close) x (1 + sigma), LB = min(...) x (1 - sigma)
  signal   +1 if close > UB and close > VWAP; -1 if close < LB and close < VWAP; else 0
  trading  evaluated only every 30 min from the open (10:00, 10:30 ... ET); the
           position is held until the next check; a 0 at a check = flat until
           the next one; everything flat at the close. P&L = exposure x 1-min changes.
  gap      |open / prev close - 1| > 2% -> fade it from the open to 10:00 ET
  costs    per MNQ contract per side: 1 tick slippage + $0.75 = 0.625 pt
  sizing   (a) 1 x notional, (b) the paper's: 2% daily vol target, max 4x,
           vol = stdev of the last 14 daily close-to-close returns
  PASS (momentum part, 1x): >= 250 days, daily Sharpe > 0 with day-bootstrap
           95% CI lower bound > 0, and Sharpe > 0 in at least 3 of the 4 years

  py research_beat_the_market.py
"""
import math
import random
import statistics as st
from datetime import date

import research_nso as R
from orderflow.core import NS
from research_adam_profiles import Y25_main_period, load_year

import os
COST_PTS = (0.25 + 0.75 / 2.0) * float(os.environ.get("BTM_COST_MULT", "1"))   # per contract per side, index points
LAG = int(os.environ.get("BTM_LAG", "0"))   # stress test: act LAG extra minutes late
N_MIN = 390


def rth_day(nq, nq_i, d):
    """390 closes/opens/vwap per minute 08:30..14:59 CT (forward-filled), or None."""
    bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    if len(bars) < 380 or bars[0][0] != R.ct(d, "08:30"):
        return None
    base = R.ct(d, "08:30")
    by = {(b[0] - base) // (60 * NS): b for b in bars}
    closes, vwap, pv, vv, last = [], [], 0.0, 0.0, bars[0]
    for m in range(N_MIN):
        b = by.get(m, None)
        if b is None:
            b = (0, last[4], last[4], last[4], last[4], 0.0)
        last = b
        pv += (b[2] + b[3] + b[4]) / 3 * b[5]
        vv += b[5]
        closes.append(b[4])
        vwap.append(pv / vv if vv else b[4])
    return bars[0][1], closes, vwap


def year_days(y):
    nq, nq_i = load_year(y)
    if y == "2025":
        Y25_main_period()
    R.use_period(y)
    trade_set = {d for d, _, _ in R.sessions()}
    out = []
    for d in R.trading_days():
        x = rth_day(nq, nq_i, d)
        if x:
            out.append((d, d in trade_set) + x)
    return out


def main() -> None:
    days = []
    for y in ("2023", "2024", "2025", "2026"):
        yd = year_days(y)
        seen = {d for d, *_ in days}
        days += [x for x in yd if x[0] not in seen]
        print(f"{y}: {len(yd)} RTH days", flush=True)
    days.sort()
    mom, gap, comb, lev = {}, {}, {}, {}
    moves = []                               # per day: list of move_open per minute
    for k, (d, tradable, o, closes, vwap) in enumerate(days):
        moves.append([abs(c / o - 1) for c in closes])
        if k < 15 or not tradable:
            continue
        prev = days[k - 1]
        pc = prev[3][-1]
        hist = moves[k - 14:k]
        if len(hist) < 13:
            continue
        sigma = [st.mean(h[m] for h in hist) for m in range(N_MIN)]
        UB = [max(o, pc) * (1 + s) for s in sigma]
        LB = [min(o, pc) * (1 - s) for s in sigma]
        sig = [1 if (closes[m] > UB[m] and closes[m] > vwap[m]) else -1 if (closes[m] < LB[m] and closes[m] < vwap[m]) else 0
               for m in range(N_MIN)]
        # decisions at min_from_open % 30 == 0 (their min_from_open starts at 1) -> m = 29, 59, ...
        expo, cur = [0] * N_MIN, 0
        for m in range(N_MIN):
            if (m + 1) % 30 == 0:
                cur = sig[m]
            if m + 1 + LAG < N_MIN:
                expo[m + 1 + LAG] = cur
        pnl = sum(expo[m] * (closes[m] - closes[m - 1]) for m in range(1, N_MIN))
        changes = sum(abs(expo[m] - expo[m - 1]) for m in range(1, N_MIN)) + abs(expo[-1])
        r_mom = (pnl - changes * COST_PTS) / o
        on = o / pc - 1
        g = -int(math.copysign(1, on)) if abs(on) > 0.02 else 0
        r_gap = (g * (closes[29] - o) - 2 * abs(g) * COST_PTS) / o
        rets = [days[j][3][-1] / days[j - 1][3][-1] - 1 for j in range(k - 14, k)]
        vol = st.stdev(rets)
        L = min(0.02 / vol, 4) if vol > 0 else 4
        key = d.isoformat()
        mom[key], gap[key], comb[key], lev[key] = r_mom, r_gap, r_mom + r_gap, L * (r_mom + r_gap)

    def sharpe(xs):
        return st.mean(xs) / st.stdev(xs) * math.sqrt(252) if len(xs) > 2 and st.stdev(xs) > 0 else float("nan")

    def show(label, dd):
        ks = sorted(dd)
        xs = [dd[k] for k in ks]
        random.seed(37)
        bs = sorted(sharpe(random.choices(xs, k=len(xs))) for _ in range(2000))
        eq, peak, mdd = 1.0, 1.0, 0.0
        for x in xs:
            eq *= 1 + x
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak)
        yrs = len(xs) / 252
        print(f"  {label:<34} {len(xs)} days  {100 * (eq ** (1 / yrs) - 1):+6.1f}%/yr  Sharpe {sharpe(xs):+.2f} "
              f"CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]  max DD {100 * mdd:4.1f}%  active {100 * sum(x != 0 for x in xs) / len(xs):.0f}% of days")
        for y in ("2023", "2024", "2025", "2026"):
            yx = [dd[k] for k in ks if k.startswith(y)]
            if yx:
                print(f"      {y}: Sharpe {sharpe(yx):+.2f}  return {100 * sum(yx):+.1f}%")
        return sharpe(xs), bs[50], [sharpe([dd[k] for k in ks if k.startswith(y)]) for y in ("2023", "2024", "2025", "2026")]

    print("\nMNQ 1-min, net of 0.625 pt per contract per side:")
    s, lo, ys = show("momentum (noise area), 1x", mom)
    show("night-gap reversal, 1x", {k: v for k, v in gap.items()})
    show("momentum + gap, 1x", comb)
    show("momentum + gap, paper sizing (<= 4x)", lev)
    ok = len(mom) >= 250 and s > 0 and lo > 0 and sum(x > 0 for x in ys) >= 3
    print("\nVERDICT (momentum, 1x):", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
