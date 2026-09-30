"""Beat-the-Market on the S&P 500 (MES 1-min) -- the paper's own market -- and
how much it adds next to BTM on the Nasdaq-100 (MNQ).

PRE-REGISTERED (2026-09-30, before any result): the exact rules of
research_beat_the_market.py / orderflow/btm.py, unchanged, on MES.v.0 1-min,
2023, 2024, 2025, 2026 research periods; costs per MES per side 1 tick +
$0.75 = 0.25 + 0.15 = 0.40 pt. PASS: daily Sharpe > 0 with day-bootstrap
95% CI lower bound > 0 and positive in at least 3 of the 4 years.
Reported (not judged): daily correlation with BTM on MNQ, and the Sharpe of
an equal-notional 50/50 mix.

  py research_btm_es.py
"""
import math
import random
import statistics as st

import databento as db

import research_beat_the_market as B
import research_nso as R
from orderflow import btm
from research_adam_profiles import Y25_main_period, load_year

MES_COST = 0.25 + 0.75 / 5.0
MES_2025 = ["calibration/ohlcv1m_MES.v.0_2024-12-01_2025-09-15.dbn",
            "calibration/ohlcv1m_MES.v.0_2025-09-15_2025-12-10.dbn"]


def load_mes(y):
    if y == "2025":
        recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                       for f in MES_2025 for r in db.DBNStore.from_file(f)})
        return recs, [r[0] for r in recs]
    R.use_period(y)
    return R.load_1m("MES")


def daily(loader, cost):
    days = []
    trade = set()
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = loader(y)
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
    out = {}
    for k, (d, o, c, v) in enumerate(days):
        if k < 15 or d not in trade:
            continue
        sig = btm.sigma([btm.moves(e[1], e[2]) for e in days[k - 14:k]])
        if sig:
            out[d.isoformat()] = btm.day_result(o, days[k - 1][2][-1], c, v, sig, cost)[0]
    return out


def sharpe(xs):
    return st.mean(xs) / st.stdev(xs) * math.sqrt(252)


def main() -> None:
    es = daily(load_mes, MES_COST)
    nq = daily(load_year, B.COST_PTS)
    ks = sorted(es)
    xs = [es[k] for k in ks]
    random.seed(37)
    bs = sorted(sharpe(random.choices(xs, k=len(xs))) for _ in range(2000))
    print(f"\nBTM on MES (S&P 500), {len(xs)} days, net of 0.40 pt/side: Sharpe {sharpe(xs):+.2f} "
          f"CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]  {100 * st.mean(xs) * 252:+.1f}%/yr at 1x")
    pos = 0
    for y in ("2023", "2024", "2025", "2026"):
        yx = [es[k] for k in ks if k.startswith(y)]
        pos += sharpe(yx) > 0
        print(f"   {y}: {len(yx)} days  Sharpe {sharpe(yx):+.2f}")
    print("   VERDICT:", "PASS" if sharpe(xs) > 0 and bs[50] > 0 and pos >= 3 else "FAIL")
    both = sorted(set(es) & set(nq))
    a, b = [nq[k] for k in both], [es[k] for k in both]
    mix = [(x + y) / 2 for x, y in zip(a, b)]
    print(f"\ncommon days {len(both)}: correlation MNQ vs MES {st.correlation(a, b):+.2f}")
    print(f"   Sharpe  MNQ alone {sharpe(a):+.2f}   MES alone {sharpe(b):+.2f}   50/50 mix {sharpe(mix):+.2f}")


if __name__ == "__main__":
    main()
