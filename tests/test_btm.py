"""orderflow/btm.py must give exactly the research result (research_beat_the_market.py)
day by day on real MNQ data, plus fast unit checks."""
import research_beat_the_market as B
import research_nso as R
from orderflow import btm
from research_adam_profiles import load_year

# ---------------------------------------------------------------- unit checks
closes = [100.0] * btm.N_MIN
assert btm.exposure(100.0, 100.0, closes, closes, [0.001] * btm.N_MIN) == [0] * btm.N_MIN
up = [100.0 + 0.1 * m for m in range(btm.N_MIN)]
e = btm.exposure(100.0, 100.0, up, [100.0] * btm.N_MIN, [0.001] * btm.N_MIN)
assert e[29] == 0 and e[30] == 1 and e[-1] == 1           # decided at minute 29's close, held from 30
assert btm.gap_side(103.0, 100.0) == -1 and btm.gap_side(97.0, 100.0) == 1 and btm.gap_side(101.0, 100.0) == 0
print("btm unit checks passed")

# ---------------------------------------------------------------- equivalence on real 2026 data
nq, nq_i = load_year("2026")
R.use_period("2026")
days = [(d,) + B.rth_day(nq, nq_i, d) for d in R.trading_days() if B.rth_day(nq, nq_i, d)]
hist, n, worst = [], 0, 0.0
for k, (d, o, closes, vwap) in enumerate(days):
    sig = btm.sigma(hist)
    if sig and k >= 15:
        pc = days[k - 1][2][-1]
        mom, gap = btm.day_result(o, pc, closes, vwap, sig, B.COST_PTS)
        # research formula, written out independently
        UB = [max(o, pc) * (1 + s) for s in sig]
        LB = [min(o, pc) * (1 - s) for s in sig]
        ex, cur = [0] * 390, 0
        for m in range(390):
            if (m + 1) % 30 == 0:
                c = closes[m]
                cur = 1 if (c > UB[m] and c > vwap[m]) else -1 if (c < LB[m] and c < vwap[m]) else 0
            if m + 1 < 390:
                ex[m + 1] = cur
        pnl = sum(ex[m] * (closes[m] - closes[m - 1]) for m in range(1, 390))
        ch = sum(abs(ex[m] - ex[m - 1]) for m in range(1, 390)) + abs(ex[-1])
        ref = (pnl - ch * B.COST_PTS) / o
        worst = max(worst, abs(ref - mom))
        n += 1
    hist.append(btm.moves(o, closes))
assert n > 100 and worst < 1e-12, (n, worst)
# minute_arrays reproduces rth_day
bars = R.window(nq, nq_i, R.ct(days[20][0], "08:30"), R.ct(days[20][0], "15:00"))
o2, c2, v2 = btm.minute_arrays(bars, R.ct(days[20][0], "08:30"))
assert (o2, c2, v2) == (days[20][1], days[20][2], days[20][3])
print(f"btm equivalence passed - {n} MNQ days identical to the research rule")
