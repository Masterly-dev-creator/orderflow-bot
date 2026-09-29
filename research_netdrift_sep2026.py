"""Net Drift on the TikTok trader's own month: 1-24 September 2026.

PRE-REGISTERED (written before any September options data was loaded):
  drift    orderflow/netdrift.py: net call premium - net put premium, aggressor
           trades, all NQ/MNQ options, anchored 08:30 CT ("since the open")
  signal   at each 15-min mark 09:00, 09:15 ... 14:00 CT: s = sign(drift)
           ("which side is in control")
  outcome  MNQ move over the next 60 minutes in direction s (points), and
           whether it was > 0 (hit)
  PASS     hit rate clearly above 50%: session-bootstrap 95% CI lower bound
           > 50%, AND mean move > 0 with CI lower bound > 0, AND hit rate
           > 50% in both halves (1-11 Sep, 14-24 Sep)
  also     his two examples (8 Sep, 16 Sep): drift path vs price, printed
Data: option definition + tbbo per day (~$1.62 for the month, cached);
MNQ 1-min already cached (continuous front month).

  py research_netdrift_sep2026.py
"""
import random
import statistics as st
from datetime import date, datetime, timedelta

import research_nso as R
from orderflow.adapters import options_backfill
from orderflow.core import CT, NS
from orderflow.netdrift import NetDrift
from orderflow.options import OptionsEngine

DAYS = [date(2026, 9, d) for d in (1, 2, 3, 4, 8, 9, 10, 11, 14, 15, 16, 17, 18, 21, 22, 23, 24)]
MARKS = [f"{h:02d}:{m:02d}" for h in range(9, 15) for m in (0, 15, 30, 45) if f"{h:02d}:{m:02d}" <= "14:00"]


def boot(by, f, seed=7):
    keys = [k for k, v in by.items() if v]
    random.seed(seed)
    b = sorted(f([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    return f([x for k in keys for x in by[k]]), b[100], b[-101]


def main() -> None:
    R.use_period("2026")
    nq, nq_i = R.load_1m("MNQ")
    by_move, by_hit, examples = {}, {}, {}
    for d in DAYS:
        eng = OptionsEngine()
        nd = NetDrift(record=True)
        eng.flow.on_trade(nd.on_trade)
        options_backfill(eng, d.isoformat(), schemas=("definition", "tbbo"))
        bars = {b[0]: b for b in R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))}
        if len(bars) < 300:
            print(d, "no MNQ bars, skipped")
            continue
        mv, ht = [], []
        for hm in MARKS:
            t = R.ct(d, hm)
            s = nd.at(t)
            s = 1 if s > 0 else -1 if s < 0 else 0
            a, b = bars.get(t - 60 * NS), bars.get(t + 59 * 60 * NS)      # close at t, close at t+60
            if s == 0 or a is None or b is None:
                continue
            m = (b[4] - a[4]) * s
            mv.append(m)
            ht.append(1.0 if m > 0 else 0.0)
        by_move[d], by_hit[d] = mv, ht
        if d in (date(2026, 9, 8), date(2026, 9, 16)):
            examples[d] = [(hm, nd.at(R.ct(d, hm)), bars.get(R.ct(d, hm) - 60 * NS, (0,) * 5)[4]) for hm in
                           ("08:45", "09:30", "10:30", "11:30", "12:30", "13:00", "13:30", "14:00", "14:30")]
        print(f"{d}: {len(mv)} marks, hit {100 * st.mean(ht):.0f}%, avg move {st.mean(mv):+.1f} pts, "
              f"drift at 14:00 ${nd.at(R.ct(d, '14:00')) / 1e6:+.1f}M", flush=True)

    hit, hlo, hhi = boot(by_hit, st.mean)
    mean, mlo, mhi = boot(by_move, st.mean)
    first = [x for d, v in by_hit.items() if d <= date(2026, 9, 11) for x in v]
    second = [x for d, v in by_hit.items() if d >= date(2026, 9, 14) for x in v]
    n = sum(len(v) for v in by_hit.values())
    print(f"\n{len(by_hit)} sessions, {n} observations (15-min marks, next 60 min)")
    print(f"hit rate {100 * hit:.1f}%  95% CI [{100 * hlo:.1f}, {100 * hhi:.1f}]")
    print(f"avg move in drift direction {mean:+.1f} pts  95% CI [{mlo:+.1f}, {mhi:+.1f}]")
    print(f"halves: 1-11 Sep {100 * st.mean(first):.0f}%  |  14-24 Sep {100 * st.mean(second):.0f}%")
    ok = hlo > 0.5 and mlo > 0 and st.mean(first) > 0.5 and st.mean(second) > 0.5
    print("VERDICT:", "PASS" if ok else "FAIL")
    for d, rows in examples.items():
        print(f"\nhis example {d}: time CT, net drift, MNQ")
        for hm, dr, px in rows:
            print(f"   {hm}  ${dr / 1e6:+7.2f}M  {px:,.2f}")


if __name__ == "__main__":
    main()
