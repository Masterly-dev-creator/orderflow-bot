"""EXPLORATORY (not a pre-registered test -- all years already used):
what was the Beat-the-Market position when each L2 trade was opened, and
how did L2 do in each case? Also the daily correlation of the two.

  py research_l2_vs_btm.py
"""
import statistics as st

import databento as db

import research_beat_the_market as B
import research_l2_2025 as Y25
import research_nso as R
from orderflow import btm
from orderflow.core import NS
from research_adam_profiles import Y25_main_period, load_year


def main() -> None:
    groups = {"opposite": [], "same": [], "flat": []}
    l2_day, btm_day = {}, {}
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
            daily = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                            for f in Y25.D1_FILES for r in db.DBNStore.from_file(f)})
        R.use_period(y)
        if y != "2025":
            daily = R.load_1d()
        days = [d for d in R.trading_days()]
        arr = {d: B.rth_day(nq, nq_i, d) for d in days}
        good = [d for d in days if arr[d]]
        trade_set = {d for d, _, _ in R.sessions()}
        for k, d in enumerate(good):
            if d not in trade_set or k < 15:
                continue
            hist = [btm.moves(arr[p][0], arr[p][1]) for p in good[k - 14:k]]
            sig = btm.sigma(hist)
            o, closes, vwap = arr[d]
            pc = arr[good[k - 1]][1][-1]
            expo = btm.exposure(o, pc, closes, vwap, sig)
            btm_day[d] = btm.day_result(o, pc, closes, vwap, sig, B.COST_PTS)[0]
            if len(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
                continue
            cx = R.Ctx(d, good[k - 1], nq, nq_i, None, None, daily, None, None,
                       lambda t: None, None)
            for p in R.s1_his_band(cx):
                m = int((p.entry_ts - R.ct(d, "08:30")) // (60 * NS))
                e = expo[m] if 0 <= m < len(expo) else 0
                g = "flat" if e == 0 else ("same" if e == p.direction else "opposite")
                groups[g].append(p.r_multiple)
                l2_day[d] = l2_day.get(d, 0.0) + p.r_multiple
        print(f"{y} done", flush=True)
    print("\nL2 trades by the BTM position at L2's entry minute:")
    for g, rs in groups.items():
        if rs:
            print(f"  BTM {g:<8}: {len(rs):>3} L2 trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  avg {st.mean(rs):+.3f}R")
    both = sorted(set(l2_day) & set(btm_day))
    print(f"\ndays with an L2 trade: {len(both)}; correlation of L2 day R with BTM day return: "
          f"{st.correlation([l2_day[d] for d in both], [btm_day[d] for d in both]):+.2f}")


if __name__ == "__main__":
    main()
