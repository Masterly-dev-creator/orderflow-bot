"""Beat-the-Market (noise-area momentum) on FTMO gold, XAUUSD.

PRE-REGISTERED (2026-10-01, before any gold result): the BTM rules of
orderflow/btm.py at 5-min resolution (MT5 keeps ~1.4 years of 5-min gold but
only ~70 days of 1-min):
  session  08:30-15:00 CT (78 five-min bars), open = the 08:30 bar's open,
           previous close = the prior session's last close
  noise    sigma[k] = mean |close_k / open - 1| over the previous 14 sessions
  bands    UB/LB from max/min(open, prev close) x (1 +/- sigma[k])
  signal   long above UB and VWAP, short below LB and VWAP, else flat; read
           at the close of every 6th bar (each 30 min, first at 09:00 CT),
           held until the next check; flat at the close. Momentum part only.
  VWAP     session VWAP from 08:30 with TICK volume (CFD)
  costs    half the median FTMO spread per side
  CHECK    the same 5-min code on MNQ must land near the 1-min result (1.56)
  PASS     gold daily Sharpe > 0, day-bootstrap 95% CI lower bound > 0,
           Sharpe > 0 in both halves of the sample

  py research_btm_gold.py
"""
import math
import random
import statistics as st
from datetime import datetime

import research_beat_the_market as B
import research_nso as R
from orderflow.core import CT, NS
from research_adam_profiles import Y25_main_period, load_year
from research_vwap_wave_gold import load_gold

N5 = 78


def sessions_5m(bars, idx, days):
    out = []
    for d in days:
        seg = R.window(bars, idx, R.ct(d, "08:30"), R.ct(d, "15:00"))
        if len(seg) < 70 or seg[0][0] != R.ct(d, "08:30"):
            continue
        by = {(b[0] - R.ct(d, "08:30")) // (5 * 60 * NS): b for b in seg}
        closes, vwap, pv, vv, last = [], [], 0.0, 0.0, seg[0]
        for k in range(N5):
            b = by.get(k, (0, last[4], last[4], last[4], last[4], 0.0))
            last = b
            pv += (b[2] + b[3] + b[4]) / 3 * b[5]
            vv += b[5]
            closes.append(b[4])
            vwap.append(pv / vv if vv else b[4])
        out.append((d, seg[0][1], closes, vwap))
    return out


def btm5(sess, cost):
    res, moves = {}, []
    for k, (d, o, c, v) in enumerate(sess):
        moves.append([abs(x / o - 1) for x in c])
        if k < 15:
            continue
        sig = [st.mean(m[i] for m in moves[k - 14:k]) for i in range(N5)]
        pc = sess[k - 1][2][-1]
        expo, cur = [0] * N5, 0
        for i in range(N5):
            if (i + 1) % 6 == 0:
                ub, lb = max(o, pc) * (1 + sig[i]), min(o, pc) * (1 - sig[i])
                cur = 1 if (c[i] > ub and c[i] > v[i]) else -1 if (c[i] < lb and c[i] < v[i]) else 0
            if i + 1 < N5:
                expo[i + 1] = cur
        pnl = sum(expo[i] * (c[i] - c[i - 1]) for i in range(1, N5))
        ch = sum(abs(expo[i] - expo[i - 1]) for i in range(1, N5)) + abs(expo[-1])
        res[d.isoformat()] = (pnl - ch * cost) / o
    return res


def sharpe(xs):
    return st.mean(xs) / st.stdev(xs) * math.sqrt(252) if len(xs) > 2 and st.stdev(xs) else float("nan")


def main() -> None:
    # sanity check: the 5-min implementation on MNQ 2023-2026
    mnq = {}
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
        R.use_period(y)
        b5 = R.resample(nq, 5)
        i5 = [b[0] for b in b5]
        mnq.update(btm5(sessions_5m(b5, i5, list(R.trading_days())), B.COST_PTS))
    print(f"CHECK  MNQ, same 5-min code: {len(mnq)} days, Sharpe {sharpe(list(mnq.values())):+.2f}  (1-min result: +1.56)")

    bars, idx, spread = load_gold()
    days = sorted({datetime.fromtimestamp(b[0] / NS, CT).date() for b in bars if True})
    days = [d for d in days if d.weekday() < 5]
    res = btm5(sessions_5m(bars, idx, days), spread / 2)
    ks = sorted(res)
    xs = [res[k] for k in ks]
    random.seed(37)
    bs = sorted(sharpe(random.choices(xs, k=len(xs))) for _ in range(2000))
    h = len(ks) // 2
    s1, s2 = sharpe(xs[:h]), sharpe(xs[h:])
    eq, peak, mdd = 1.0, 1.0, 0.0
    for x in xs:
        eq *= 1 + x
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak)
    print(f"\nGOLD   XAUUSD {ks[0]} .. {ks[-1]}: {len(xs)} days, active {100 * sum(x != 0 for x in xs) / len(xs):.0f}%")
    print(f"       Sharpe {sharpe(xs):+.2f}  CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]  {100 * 252 * st.mean(xs):+.1f}%/yr at 1x  "
          f"max DD {100 * mdd:.1f}%  halves {s1:+.2f} / {s2:+.2f}")
    b_hold = [(sess[2][-1] / sess[1] - 1) for sess in sessions_5m(bars, idx, days)]
    print(f"       (gold intraday open->close buy-and-hold, same days: Sharpe {sharpe(b_hold):+.2f})")
    ok = sharpe(xs) > 0 and bs[50] > 0 and s1 > 0 and s2 > 0
    print("       VERDICT:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
