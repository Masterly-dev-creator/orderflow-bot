"""Oddmund Groette's Nasdaq IBS mean-reversion rule (quantifiedstrategies.com).

PRE-REGISTERED (2026-10-01, before any result):
  rule    on a Monday or Tuesday, if IBS = (close - low) / (high - low) <= 0.1,
          buy at that day's close; exit at the close of the first day whose
          close > the previous day's high. Long only, one position at a time.
  data    A) FTMO US100.cash daily bars (calibration/turtle_d1, ~2017-2026),
             costs: spread once per round trip + FTMO swap per night held
             (x3 on the triple-swap weekday)
          B) MNQ.v.0 daily bars 2022-2026 (Databento), no swap, 1 tick + $0.75/side
  report  trades, win %, avg %, profit factor, total %; also gross of costs
  PASS    (A, the tradable version): >= 30 trades, avg trade > 0 net, trade-
          bootstrap 95% CI lower bound > 0, profit factor > 1.3

  py research_ibs_nasdaq.py
"""
import json
import random
import statistics as st
from datetime import datetime, timezone

import databento as db

from research_turtle import DIR, load


def run(bars, cost_rt, swap_night=None, triple=None):
    trades, i = [], 1
    while i < len(bars) - 1:
        d, o, h, l, c = bars[i][:5]
        rng = h - l
        if d.weekday() in (0, 1) and rng > 0 and (c - l) / rng <= 0.1:
            entry, nights, j = c, 0, i + 1
            while j < len(bars):
                nights += 3 if (triple is not None and bars[j - 1][0].isoweekday() % 7 == triple) else 1
                if bars[j][4] > bars[j - 1][2]:
                    break
                j += 1
            if j >= len(bars):
                break
            px = bars[j][4]
            swap = (swap_night or 0.0) * nights
            trades.append((d, (px - entry + swap - cost_rt) / entry * 100, (px - entry) / entry * 100))
            i = j + 1
            continue
        i += 1
    return trades


def report(label, tr, judge=False):
    net = [t[1] for t in tr]
    gross = [t[2] for t in tr]
    if not net:
        print(f"{label}: no trades")
        return
    pf = lambda xs: sum(x for x in xs if x > 0) / max(1e-9, -sum(x for x in xs if x < 0))
    random.seed(37)
    bs = sorted(st.mean(random.choices(net, k=len(net))) for _ in range(4000))
    print(f"{label}: {tr[0][0]} .. {tr[-1][0]}, {len(net)} trades")
    print(f"   net   win {100 * sum(x > 0 for x in net) / len(net):.0f}%  avg {st.mean(net):+.3f}%  PF {pf(net):.2f}  "
          f"total {sum(net):+.1f}%  CI [{bs[100]:+.3f}, {bs[-101]:+.3f}]")
    print(f"   gross win {100 * sum(x > 0 for x in gross) / len(gross):.0f}%  avg {st.mean(gross):+.3f}%  PF {pf(gross):.2f}  total {sum(gross):+.1f}%")
    if judge:
        ok = len(net) >= 30 and st.mean(net) > 0 and bs[100] > 0 and pf(net) > 1.3
        print("   VERDICT:", "PASS" if ok else ("INCONCLUSIVE (<30 trades)" if len(net) < 30 else "FAIL"))


def main() -> None:
    m = json.load(open(f"{DIR}/meta.json"))["US100.cash"]
    b = [x[:5] for x in load("US100.cash")]
    report("A) FTMO US100.cash daily, net of spread + swap",
           run(b, m["spread"] * m["point"], m["swap_long"] * m["point"], m["swap_3day"]), judge=True)
    files = ["calibration/ohlcv1d_MNQ.v.0_2023-01-01_2025-01-01.dbn", "calibration/ohlcv1d_MNQ.v.0_2025-01-01_2026-09-25.dbn"]
    mnq = sorted({(datetime.fromtimestamp(r.ts_event / 1e9, timezone.utc).date(), r.open / 1e9, r.high / 1e9,
                   r.low / 1e9, r.close / 1e9) for f in files for r in db.DBNStore.from_file(f)})
    report("B) MNQ futures daily 2023-2026, net of 1 tick + $0.75/side", run(mnq, 2 * (0.25 + 0.375)))


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------- long history (added 2026-10-01)
# PRE-REGISTERED before running: NQ.v.0 daily 2010-06-06 .. 2026-09-30 (Databento, $0.05).
# Continuous futures jump at each quarterly roll, which could fake an exit signal,
# so any trade whose holding window crosses a contract change (instrument_id) is
# DROPPED and counted. Costs 1 tick + $0.75/side on NQ ($20/pt) -> 0.29 pt round trip.
# PASS: >= 30 trades, avg net > 0, trade-bootstrap 95% CI lower bound > 0, PF > 1.3,
# and avg > 0 in both halves (by date).
def long_history():
    import research_nso as R
    path = "calibration/ohlcv1d_NQ.v.0_2010-06-06_2026-09-30.dbn"
    store = R.fetch(path, schema="ohlcv-1d", symbols=["NQ.v.0"], start="2010-06-06", end="2026-09-30")
    rows = sorted((datetime.fromtimestamp(r.ts_event / 1e9, timezone.utc).date(), r.open / 1e9, r.high / 1e9,
                   r.low / 1e9, r.close / 1e9, r.instrument_id) for r in store)
    tr = run([x[:5] for x in rows], 2 * (0.25 + 0.75 / 20))
    inst = {x[0]: x[5] for x in rows}
    dates = [x[0] for x in rows]
    keep, dropped = [], 0
    for t in tr:
        i = dates.index(t[0])
        j = i + 1
        while j < len(rows) and not rows[j][4] > rows[j - 1][2]:
            j += 1
        if len({inst[dates[k]] for k in range(i, min(j, len(rows) - 1) + 1)}) > 1:
            dropped += 1
            continue
        keep.append(t)
    print(f"\nC) NQ futures daily 2010-2026 (trades across a contract roll dropped: {dropped})")
    report("   all", keep)
    h = len(keep) // 2
    for lab, part in (("   first half", keep[:h]), ("   second half", keep[h:])):
        net = [t[1] for t in part]
        print(f"{lab}: {len(net)} trades avg {st.mean(net):+.3f}%  win {100 * sum(x > 0 for x in net) / len(net):.0f}%  "
              f"({part[0][0]} .. {part[-1][0]})")
    net = [t[1] for t in keep]
    random.seed(37)
    bs = sorted(st.mean(random.choices(net, k=len(net))) for _ in range(4000))
    pf = sum(x for x in net if x > 0) / -sum(x for x in net if x < 0)
    ok = (len(net) >= 30 and st.mean(net) > 0 and bs[100] > 0 and pf > 1.3
          and st.mean(t[1] for t in keep[:h]) > 0 and st.mean(t[1] for t in keep[h:]) > 0)
    print("   VERDICT (long history):", "PASS" if ok else "FAIL")
    by_year = {}
    for t in keep:
        by_year.setdefault(t[0].year, []).append(t[1])
    print("   by year: " + "  ".join(f"{y}: {len(v)}x {sum(v):+.1f}%" for y, v in sorted(by_year.items())))


if __name__ == "__main__" and "--long" in __import__("sys").argv:
    long_history()
