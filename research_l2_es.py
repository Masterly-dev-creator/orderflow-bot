"""L2 (his band rule, research_nso.s1_his_band) run UNCHANGED on ES (MES) --
same rules, same periods as the MNQ tests: 2023, 2024, Apr-Sep 2026.
Question: does L2 also work on ES, so a second alert (ES chart ->
US500.cash) can roughly double the trade count?

Everything identical to the MNQ runs except the instrument: MES 1-min bars
(cached), MES daily bars for the key zones (EMA100/200, daily ATR; ~$0.02),
MES sizing ($300 risk, $5/pt, cap 10, $0.75/side). MNQ shown alongside.
Exploratory for MNQ (seen before); for ES this is the first look.

  py research_l2_es.py
"""
import random
import statistics as st

import research_nso as R
from orderflow.config import INSTRUMENTS

D1_ES = "calibration/ohlcv1d_MES.v.0_" + "{a}_{b}" + ".dbn"


def load_1d_es():
    a, b = R.P["d1"]
    return sorted((r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                  for r in R.fetch(D1_ES.format(a=a, b=b), schema="ohlcv-1d", symbols=["MES.v.0"], start=a, end=b))


def run(sym):
    orig = R.run_bars
    if sym == "MES":                          # size / cost with MES specs; rules untouched
        R.run_bars = lambda bars, fn, mx, cfg=None: orig(bars, fn, mx, INSTRUMENTS["MES"])
    out = {}
    try:
        for period in ("2023", "2024", "2026"):
            R.use_period(period)
            bars, idx = R.load_1m(sym)
            daily = load_1d_es() if sym == "MES" else R.load_1d()
            res = {}
            for d, prev, _ in R.sessions():
                if len(R.window(bars, idx, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
                    continue
                cx = R.Ctx(d, prev, bars, idx, None, None, daily, None, None, lambda t: None, None)
                res[d.isoformat()] = R.s1_his_band(cx)
            out[period] = res
    finally:
        R.run_bars = orig
    return out


def stats(res_by_period, label):
    allr = {k: [p.r_multiple for p in v] for res in res_by_period.values() for k, v in res.items() if v}
    rs = [x for v in allr.values() for x in v]
    random.seed(37)
    keys = list(allr)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in allr[k]]) for _ in range(4000))
    print(f"\n{label}: {len(rs)} trades on {len(keys)} days  win {100 * sum(r > 0 for r in rs) / len(rs):.0f}%  "
          f"avg {st.mean(rs):+.3f}R  95% CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]  total {sum(rs):+.1f}R")
    for period, res in res_by_period.items():
        p = [x.r_multiple for v in res.values() for x in v]
        print(f"   {period}: {len(p):>3} trades  avg {st.mean(p):+.3f}R" if p else f"   {period}: 0 trades")
    return {k for k in allr}


def main() -> None:
    es = run("MES")
    nq = run("MNQ")
    d_es = stats(es, "L2 on ES (MES)")
    d_nq = stats(nq, "L2 on NQ (MNQ)")
    both = d_es & d_nq
    print(f"\ndays with an ES signal {len(d_es)}, NQ {len(d_nq)}, both {len(both)}, "
          f"either {len(d_es | d_nq)}  -> combined trade days x{len(d_es | d_nq) / max(1, len(d_nq)):.2f} vs NQ alone")
    comb = {**{("NQ", k): v for res in nq.values() for k, v in res.items() if v},
            **{("ES", k): v for res in es.values() for k, v in res.items() if v}}
    rs = [p.r_multiple for v in comb.values() for p in v]
    print(f"NQ + ES together: {len(rs)} trades  avg {st.mean(rs):+.3f}R  total {sum(rs):+.1f}R")


if __name__ == "__main__":
    main()
