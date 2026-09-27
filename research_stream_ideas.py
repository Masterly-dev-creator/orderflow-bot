"""Ideas from the NeverStoppedOut streams of 2026-09-23 / 24, checked on
cached 1-min bars (2023, 2024, Apr-Sep 2026). EXPLORATORY and descriptive:
no entries, nothing tuned -- only "is what he says true on past days?".

  A. "Trendy Asia/London -> choppy New York": overnight move = |close 08:29
     - open 17:00 prior day| in units of the 20-day median overnight move.
     Split days into overnight terciles; compare New York (08:30-10:30 CT)
     range and 15-min ORB first-breakout success (same rule as
     research_followups.py) across terciles.
  B. "Open outside yesterday's value area -> the market seeks value that
     way": value area = the 70% of prior RTH volume around the POC, built
     from 1-min bars (each bar's volume at its close, 1-point buckets). For
     opens below VAL / inside / above VAH: how often does RTH close below
     the open, and does price get back into yesterday's value area?

  C. ORB width (18 Sep: "small ORB -> play the ORB breakout"; 23 Sep: "wide
     ORB -> bearish day, ATR rises"): 15-min range width vs its 20-day
     median, terciles -> first-breakout success, RTH range, close vs open.
  D. "Between X:30 and X:40 price goes against the hourly candle" (18 Sep):
     for every RTH clock hour 09:00-13:00 CT, the share of hours where each
     10-minute slice moves against the hour's own direction.

  py research_stream_ideas.py
"""
import statistics as st
from collections import defaultdict
from datetime import timedelta

import research_nso as R
import research_followups as F


def value_area(bars, share=0.70):
    vol = defaultdict(float)
    for b in bars:
        vol[round(b[4])] += b[5]
    if not vol:
        return None
    prices = sorted(vol)
    poc = max(prices, key=lambda p: vol[p])
    total, acc = sum(vol.values()), vol[poc]
    lo = hi = prices.index(poc)
    while acc < share * total and (lo > 0 or hi < len(prices) - 1):
        down = vol[prices[lo - 1]] if lo > 0 else -1
        up = vol[prices[hi + 1]] if hi < len(prices) - 1 else -1
        if up >= down:
            hi += 1
            acc += vol[prices[hi]]
        else:
            lo -= 1
            acc += vol[prices[lo]]
    return prices[lo], poc, prices[hi]


def main() -> None:
    rows = []                                          # (d, overnight_rel, ny_range_rel, first_ok, open_side, closed_down, back_in_va)
    orb_rows = []                                      # (orb_rel, first_ok, rth_range_rel, closed_down)
    slices = defaultdict(lambda: [0, 0])               # minute offset -> [hours, against]
    for period in ("2023", "2024", "2026"):
        R.use_period(period)
        nq, nq_i = R.load_1m("MNQ")
        on_hist, ny_hist, orb_hist, rng_hist = [], [], [], []
        for d, prev, _ in R.sessions():
            rth = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            orb = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "08:45"))
            if len(rth) < 300 or len(orb) < 10:
                continue
            w = max(b[2] for b in orb) - min(b[3] for b in orb)
            rng = max(b[2] for b in rth) - min(b[3] for b in rth)
            if len(orb_hist) >= 20:
                att = F.orb_attempts(nq, nq_i, d)
                orb_rows.append((w / st.median(orb_hist[-20:]), att[0][2] if att else None,
                                 rng / st.median(rng_hist[-20:]), rth[-1][4] < rth[0][1]))
            orb_hist.append(w)
            rng_hist.append(rng)
            by_min = {b[0]: b for b in rth}
            for hh in range(9, 14):
                t0 = R.ct(d, f"{hh:02d}:00")
                pts = [by_min.get(t0 + k * R.MIN) for k in range(0, 61, 10)]
                if any(p is None for p in pts[:-1]):
                    continue
                end = by_min.get(t0 + 59 * R.MIN)
                if end is None:
                    continue
                hour_dir = end[4] - pts[0][1]
                if hour_dir == 0:
                    continue
                for k in range(6):
                    a = pts[k][1]
                    b = (pts[k + 1][1] if k < 5 else end[4])
                    slices[k * 10][0] += 1
                    slices[k * 10][1] += (b - a) * hour_dir < 0
        for d, prev, _ in R.sessions():
            rth = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            prev_rth = R.window(nq, nq_i, R.ct(prev, "08:30"), R.ct(prev, "15:00"))
            night = R.window(nq, nq_i, R.ct(prev, "17:00"), R.ct(d, "08:30"))
            if len(rth) < 300 or len(prev_rth) < 300 or len(night) < 300:
                continue
            on_move = abs(night[-1][4] - night[0][1])
            ny = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "10:30"))
            ny_range = max(b[2] for b in ny) - min(b[3] for b in ny)
            if len(on_hist) >= 20:
                att = F.orb_attempts(nq, nq_i, d)
                first_ok = att[0][2] if att else None
                va = value_area(prev_rth)
                op, cl = rth[0][1], rth[-1][4]
                side = "below VAL" if op < va[0] else "above VAH" if op > va[2] else "inside"
                back = any(va[0] <= b[4] <= va[2] for b in rth) if side != "inside" else None
                rows.append((d, on_move / st.median(on_hist[-20:]), ny_range / st.median(ny_hist[-20:]),
                             first_ok, side, cl < op, back))
            on_hist.append(on_move)
            ny_hist.append(ny_range)
        print(f"{period}: {len(rows)} days so far", flush=True)

    print(f"\n{len(rows)} sessions (2023, 2024, Apr-Sep 2026; first 20 of each period used as warm-up)\n")
    rows.sort(key=lambda r: r[1])
    n = len(rows)
    terc = [rows[:n // 3], rows[n // 3:2 * n // 3], rows[2 * n // 3:]]
    print("A. Overnight move (vs its 20-day median) -> New York 08:30-10:30")
    for name, part in zip(("quiet night", "normal night", "trendy night"), terc):
        brk = [r[3] for r in part if r[3] is not None]
        print(f"   {name:<13} {len(part):>3} days  overnight x{st.median(r[1] for r in part):.2f}  "
              f"NY range x{st.median(r[2] for r in part):.2f} of normal  "
              f"first ORB breakout success {100 * sum(brk) / len(brk):3.0f}% ({len(brk)})")

    print("\nB. RTH open vs yesterday's value area (70% of volume)")
    for side in ("below VAL", "inside", "above VAH"):
        part = [r for r in rows if r[4] == side]
        down = 100 * sum(r[5] for r in part) / len(part)
        extra = ""
        if side != "inside":
            extra = f"  traded back into yesterday's value area {100 * sum(r[6] for r in part) / len(part):3.0f}%"
        print(f"   open {side:<9} {len(part):>3} days  closed below the open {down:3.0f}%{extra}")

    orb_rows.sort(key=lambda r: r[0])
    n = len(orb_rows)
    print("\nC. 15-min ORB width (vs its 20-day median)")
    for name, part in zip(("small ORB", "normal ORB", "wide ORB"), (orb_rows[:n // 3], orb_rows[n // 3:2 * n // 3],
                                                                    orb_rows[2 * n // 3:])):
        brk = [r[1] for r in part if r[1] is not None]
        print(f"   {name:<10} {len(part):>3} days  width x{st.median(r[0] for r in part):.2f}  "
              f"first breakout success {100 * sum(brk) / len(brk):3.0f}%  "
              f"day range x{st.median(r[2] for r in part):.2f}  closed below the open {100 * sum(r[3] for r in part) / len(part):3.0f}%")

    print("\nD. 10-minute slices moving AGAINST their clock hour (09:00-13:59 CT)")
    for k in sorted(slices):
        h, a = slices[k]
        print(f"   :{k:02d}-:{k + 10:02d}  {h} hours  against the hour {100 * a / h:4.1f}%")


if __name__ == "__main__":
    main()
