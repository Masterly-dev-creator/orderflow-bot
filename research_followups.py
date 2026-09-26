"""Follow-ups from the NeverStoppedOut live stream of 2026-09-25. EXPLORATORY:
every period used here has been looked at before, so nothing below is a
pass/fail verdict -- it can only suggest what to track in the forward test.
Uses cached bars only (no downloads, no GEX).

  1. L2 trade management: all-out (as tested) vs half off at +1R with the
     rest's stop moved to the entry (his last trade). Same L2 entries; both
     versions re-simulated on 1-min bars from the fill, stop first when a bar
     touches both, flat 14:55 CT. R is gross (commissions ignored for both).
  2. Friday fake-outs: 15-min opening range 08:30-08:44 CT; a breakout = a
     5-min close beyond it from 08:45; SUCCESS = price reaches the edge +/- 1 x
     the range width before a 5-min close back inside (by 15:00), FAKE = back
     inside first. First breakout of each day, by weekday.
  3. His chop rule: every breakout attempt of the day (a 5-min close outside
     after being inside, 08:45-14:30 starts), resolved as above. Success rate
     of attempt #1, #2, #3+, and of any attempt after two failures that day.

  py research_followups.py
"""
import statistics as st
from collections import defaultdict
from datetime import datetime

import research_nso as R
from orderflow.core import CT, NS

MIN = R.MIN


# ---------------------------------------------------------------- 1. L2 management
def replay(bars, dirn, entry, stop, target, managed):
    """R of one trade from its fill bar onwards (bars = 1-min from the fill bar)."""
    risk = abs(entry - stop)
    one_r = entry + dirn * risk
    half_done, cur_stop, booked = False, stop, 0.0
    for ts, o, h, l, c, v in bars:
        if datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M") >= "14:55":
            rest = (o - entry) * dirn / risk
            return booked + (0.5 if half_done else 1.0) * rest
        hit_stop = (l <= cur_stop) if dirn > 0 else (h >= cur_stop)
        if hit_stop:                                      # stop first (pessimistic)
            rest = (cur_stop - entry) * dirn / risk
            return booked + (0.5 if half_done else 1.0) * rest
        if managed and not half_done and ((h >= one_r) if dirn > 0 else (l <= one_r)):
            half_done, booked, cur_stop = True, 0.5, entry
            # same bar: target beyond 1R can still be hit below
        if (h >= target) if dirn > 0 else (l <= target):
            rest = (target - entry) * dirn / risk
            return booked + (0.5 if half_done else 1.0) * rest
    last = bars[-1][4]
    return booked + (0.5 if half_done else 1.0) * (last - entry) * dirn / risk


def curve_stats(rs):
    eq = peak = dd = 0.0
    streak = worst = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        streak = streak + 1 if r < 0 else 0
        worst = max(worst, streak)
    return eq, dd, worst


# ---------------------------------------------------------------- 2/3. ORB attempts
def orb_attempts(nq, nq_i, d):
    """[(attempt_no, side, success)] for one session."""
    rng = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "08:45"))
    if len(rng) < 10:
        return []
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    w = hi - lo
    if w <= 0:
        return []
    b5 = R.resample(R.window(nq, nq_i, R.ct(d, "08:45"), R.ct(d, "15:00")), 5)
    out, i = [], 0
    while i < len(b5):
        ts, o, h, l, c, v = b5[i]
        if datetime.fromtimestamp((ts + 5 * MIN) / NS, CT).strftime("%H:%M") > "14:30":
            break
        side = 1 if c > hi else -1 if c < lo else 0
        if side == 0:
            i += 1
            continue
        goal = hi + w if side > 0 else lo - w
        res, j = None, i
        while j < len(b5):                     # the breakout bar itself can already reach the goal
            _, _, hj, lj, cj, _ = b5[j]
            if (hj >= goal) if side > 0 else (lj <= goal):
                res = True
                break
            if j > i and (lo <= cj <= hi):
                res = False
                break
            j += 1
        if res is None:                        # neither by 15:00: count as not a success
            res = False
        out.append((len(out) + 1, side, res))
        if res:
            break                              # the day trended: no more "attempts"
        i = j + 1                              # continue after the close back inside
    return out


def main() -> None:
    mgmt = {"all-out": [], "half@1R+BE": []}
    daily_pairs = []                           # (date, base_R_sum, managed_R_sum)
    by_wd = defaultdict(lambda: [0, 0])        # weekday -> [first breakouts, successes]
    by_no = defaultdict(lambda: [0, 0])
    after2 = [0, 0]
    ndays = 0
    for period in ("2023", "2024", "2026"):
        R.use_period(period)
        nq, nq_i = R.load_1m("MNQ")
        daily = R.load_1d()
        base_n = len(mgmt["all-out"])
        for d, prev, _ in R.sessions():
            rth = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            if len(rth) < 300:
                continue
            ndays += 1
            # --- 1
            cx = R.Ctx(d, prev, nq, nq_i, None, None, daily, None, None, lambda t: None, None)
            day_b = day_m = 0.0
            for p in R.s1_his_band(cx):
                fill = [b for b in rth if b[0] >= p.entry_ts]
                rb = replay(fill, p.direction, p.entry, p.stop, p.target, False)
                rm = replay(fill, p.direction, p.entry, p.stop, p.target, True)
                mgmt["all-out"].append(rb)
                mgmt["half@1R+BE"].append(rm)
                day_b, day_m = day_b + rb, day_m + rm
            if day_b or day_m:
                daily_pairs.append((d, day_b, day_m))
            # --- 2 / 3
            att = orb_attempts(nq, nq_i, d)
            if att:
                by_wd[d.weekday()][0] += 1
                by_wd[d.weekday()][1] += att[0][2]
            fails = 0
            for no, side, ok in att:
                k = min(no, 3)
                by_no[k][0] += 1
                by_no[k][1] += ok
                if fails >= 2:
                    after2[0] += 1
                    after2[1] += ok
                fails = fails + 1 if not ok else 0
        print(f"{period}: L2 trades {len(mgmt['all-out']) - base_n}", flush=True)

    print(f"\n{ndays} sessions (2023 + 2024 + Apr-Sep 2026)\n")
    print("1. L2 management (same entries, gross R)")
    for k, rs in mgmt.items():
        eq, dd, streak = curve_stats(rs)
        print(f"   {k:<11} {len(rs):>3} trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  "
              f"avg {st.mean(rs):+.3f}R  sd {st.pstdev(rs):.2f}  total {eq:+.1f}R  "
              f"max drawdown {dd:.1f}R  longest losing run {streak}")
    worst_b = min(x[1] for x in daily_pairs)
    worst_m = min(x[2] for x in daily_pairs)
    print(f"   worst day: all-out {worst_b:+.2f}R, managed {worst_m:+.2f}R")

    names = ["Mon", "Tue", "Wed", "Thu", "Fri"]
    print("\n2. First ORB breakout of the day by weekday (success = +1 range width before closing back inside)")
    for wd in range(5):
        n, s = by_wd[wd]
        print(f"   {names[wd]}  {n:>3} breakouts  success {100 * s / n:3.0f}%  fake {100 * (n - s) / n:3.0f}%")
    n_all = sum(v[0] for v in by_wd.values())
    s_all = sum(v[1] for v in by_wd.values())
    print(f"   all  {n_all:>3} breakouts  success {100 * s_all / n_all:3.0f}%")

    print("\n3. Breakout attempts within a day")
    for k in (1, 2, 3):
        n, s = by_no[k]
        print(f"   attempt #{k}{'+' if k == 3 else ' '}  {n:>3}  success {100 * s / n:3.0f}%" if n else f"   #{k}: none")
    if after2[0]:
        print(f"   any attempt after 2 failures that day: {after2[0]}  success {100 * after2[1] / after2[0]:3.0f}%")


if __name__ == "__main__":
    main()
