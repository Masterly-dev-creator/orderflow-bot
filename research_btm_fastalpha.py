"""Zarattini & Pagani (Feb 2026), "Improving Performance with Fast Alphas":
the 5-minute pullback execution overlay applied to Beat-the-Market on MNQ.

PRE-REGISTERED (2026-09-30, before any result):
  baseline  BTM exactly as research_beat_the_market.py / orderflow/btm.py
  overlay   when a 30-min check changes the target position, the change is not
            executed at once: a BUY (going longer: enter long, cover a short,
            flip short->long) waits for the close of a 5-min bar (08:30-aligned)
            that went DOWN; a SELL waits for a 5-min bar that went UP. If the
            5-min bar ending at the check itself qualifies, it executes then.
            A later check replaces the pending target (cancelled if it equals
            the current position). The end-of-day flat is unchanged (at the close).
  data      MNQ 1-min 2023-2026 (same days, same 0.625 pt/side costs)
  ADOPT if  overlay daily Sharpe > baseline Sharpe overall AND in >= 3 of 4 years

  py research_btm_fastalpha.py
"""
import math
import statistics as st

import research_beat_the_market as B
import research_nso as R
from orderflow import btm
from research_adam_profiles import Y25_main_period, load_year


def exposure_overlay(o, pc, closes, vwap, sig):
    n = len(closes)
    expo, cur, pending = [0] * n, 0, None
    for m in range(n):
        if (m + 1) % 30 == 0:
            t = btm.signal_at(m, o, pc, closes, vwap, sig)
            pending = None if t == cur else t
        if pending is not None and (m + 1) % 5 == 0:
            r5 = closes[m] - (closes[m - 5] if m >= 5 else o)
            buy = pending > cur
            if (buy and r5 < 0) or (not buy and r5 > 0):
                cur, pending = pending, None
        if m + 1 < n:
            expo[m + 1] = cur
    return expo


def pnl(o, closes, expo, cost):
    p = sum(expo[m] * (closes[m] - closes[m - 1]) for m in range(1, len(closes)))
    ch = sum(abs(expo[m] - expo[m - 1]) for m in range(1, len(closes))) + abs(expo[-1])
    return (p - ch * cost) / o


def main() -> None:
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
                days.append((d,) + x)
    days.sort()
    base, over = {}, {}
    for k, (d, o, c, v) in enumerate(days):
        if k < 15 or d not in trade:
            continue
        sig = btm.sigma([btm.moves(e[1], e[2]) for e in days[k - 14:k]])
        if not sig:
            continue
        pc = days[k - 1][2][-1]
        base[d.isoformat()] = pnl(o, c, btm.exposure(o, pc, c, v, sig), B.COST_PTS)
        over[d.isoformat()] = pnl(o, c, exposure_overlay(o, pc, c, v, sig), B.COST_PTS)
    sh = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    ks = sorted(base)
    print(f"{len(ks)} days, MNQ, net of 0.625 pt/side")
    print(f"  baseline BTM        Sharpe {sh([base[k] for k in ks]):+.2f}  {100 * 252 * st.mean(base[k] for k in ks):+.1f}%/yr")
    print(f"  + fast-alpha timing Sharpe {sh([over[k] for k in ks]):+.2f}  {100 * 252 * st.mean(over[k] for k in ks):+.1f}%/yr")
    better = 0
    for y in ("2023", "2024", "2025", "2026"):
        b = [base[k] for k in ks if k.startswith(y)]
        o_ = [over[k] for k in ks if k.startswith(y)]
        better += sh(o_) > sh(b)
        print(f"     {y}: baseline {sh(b):+.2f}   overlay {sh(o_):+.2f}")
    ok = sh([over[k] for k in ks]) > sh([base[k] for k in ks]) and better >= 3
    print("  VERDICT:", "ADOPT" if ok else "DO NOT ADOPT", f"(better in {better}/4 years)")


if __name__ == "__main__":
    main()
