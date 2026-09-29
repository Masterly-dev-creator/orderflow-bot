"""Two ORB ideas not tested before (Reddit r/Daytrading thread, 2026-09-29).

PRE-REGISTERED (written before running):
TEST 1  5-min ORB with a 1-min retest -- 2023, 2024, Apr-Sep 2026 (563 days)
  range   08:30-08:34 CT high / low (five 1-min bars)
  break   first 1-min CLOSE outside the range after 08:35 (side s); one
          setup per day -- the first breakout only
  cancel  a 1-min close back inside the range before the retest, or no
          retest within 30 bars -> no trade that day
  retest  a later bar touches the broken edge (long: low <= range high;
          short: high >= range low) and closes outside it -> enter next open
  exits   stop = range midpoint, target = 2R; entries 08:35-11:00 CT
TEST 2  15-min ORB breakout on NEGATIVE-gamma days -- Apr-Sep 2026 (106 days)
  range   08:30-08:44 CT; regime = our GEX regime at the signal bar
  break   first 5-min CLOSE outside the range, 08:45-11:00 CT, only while the
          regime is "short" (negative gamma) -> enter next open
  exits   stop = range midpoint, target = 2R
  info    the same rule on long-gamma days and on all days (no verdict)
common    research_nso.run_bars: fill next open + 1 tick, $300 risk (cap 10
          MNQ), $0.75/side, flat 14:55 CT, one trade a day
PASS      >= 30 trades, avg R > 0, session-bootstrap 95% CI lower bound > 0,
          avg R > 0 in both halves (by date)

  py research_orb_tests.py
"""
import random
import statistics as st
from datetime import datetime

import research_nso as R
from orderflow.core import CT, NS


def orb5_retest(bars):
    rng = [b for b in bars if datetime.fromtimestamp(b[0] / NS, CT).strftime("%H:%M") < "08:35"]
    if len(rng) < 4:
        return []
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    mid = (hi + lo) / 2

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if hm < "08:35" or s.get("done"):
            return None
        if "side" not in s:
            if c > hi or c < lo:
                s.update(side=1 if c > hi else -1, left=30)
            return None
        side = s["side"]
        if lo <= c <= hi:                                 # closed back inside: failed breakout
            s["done"] = True
            return None
        s["left"] -= 1
        if s["left"] < 0 or hm > "11:00":
            s["done"] = True
            return None
        touch = l <= hi if side > 0 else h >= lo
        outside = c > hi if side > 0 else c < lo
        if touch and outside:
            s["done"] = True
            return side, mid, ("R", 2.0), "orb5 retest"
        return None
    return R.run_bars(bars, sig, 1)


def orb15_gamma(bars, regime, want):
    rng = [b for b in bars if datetime.fromtimestamp(b[0] / NS, CT).strftime("%H:%M") < "08:45"]
    if len(rng) < 10:
        return []
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    mid = (hi + lo) / 2
    b5 = {}

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        t = datetime.fromtimestamp(ts / NS, CT)
        hm = t.strftime("%H:%M")
        if hm < "08:45" or s.get("done") or hm > "11:00":
            return None
        if t.minute % 5 != 4:                             # act on the close of each 5-min bar
            return None
        if not (c > hi or c < lo):
            return None
        s["done"] = True
        reg = regime(ts + R.MIN)
        if want != "all" and reg != want:
            return None
        return (1 if c > hi else -1), mid, ("R", 2.0), f"orb15|{reg}"
    return R.run_bars(bars, sig, 1)


def report(label, res):
    by = {k: [p.r_multiple for p in v] for k, v in res.items() if v}
    rs = [x for v in by.values() for x in v]
    if not rs:
        print(f"  {label:<34}   0 trades")
        return
    random.seed(37)
    keys = sorted(by)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    half = keys[len(keys) // 2]
    h1 = [x for k in keys if k < half for x in by[k]]
    h2 = [x for k in keys if k >= half for x in by[k]]
    ok = len(rs) >= 30 and st.mean(rs) > 0 and boots[100] > 0 and st.mean(h1) > 0 and st.mean(h2) > 0
    verdict = "INCONCLUSIVE (<30)" if len(rs) < 30 else ("PASS" if ok else "FAIL")
    print(f"  {label:<34} {len(rs):>4} trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  avg {st.mean(rs):+.3f}R  "
          f"CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]  halves {st.mean(h1):+.2f}/{st.mean(h2):+.2f}  {verdict}")


def main() -> None:
    # ---- test 1
    res1 = {}
    for period in ("2023", "2024", "2026"):
        R.use_period(period)
        nq, nq_i = R.load_1m("MNQ")
        for d, prev, _ in R.sessions():
            bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            if len(bars) >= 300:
                res1[d.isoformat()] = orb5_retest(bars)
    print("TEST 1  5-min ORB + 1-min retest (2023, 2024, Apr-Sep 2026)")
    report("all", res1)
    for yr in ("2023", "2024", "2026"):
        report(f"  {yr} (info)", {k: v for k, v in res1.items() if k.startswith(yr)})

    # ---- test 2
    from orderflow.adapters import options_backfill
    from orderflow.gex import GexTracker
    from orderflow.options import OptionsEngine
    R.use_period("2026")
    nq, nq_i = R.load_1m("MNQ")
    res = {"short": {}, "long": {}, "all": {}}
    for d, prev, fut in R.sessions():
        bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
        if len(bars) < 300:
            continue
        eng = OptionsEngine()
        options_backfill(eng, prev.isoformat(), schemas=("definition", "statistics"))
        tr = GexTracker(eng, fut)
        regimes = {}
        for b in bars:
            c_ = tr.update(b[0] + R.MIN, b[4])
            regimes[b[0] + R.MIN] = c_.regime if c_ else None
        for want in res:
            res[want][d.isoformat()] = orb15_gamma(bars, lambda t, G=regimes: G.get(t), want)
    print("\nTEST 2  15-min ORB breakout by gamma regime (Apr-Sep 2026)")
    report("NEGATIVE gamma (pre-registered)", res["short"])
    report("positive gamma (info)", res["long"])
    report("all days (info)", res["all"])


if __name__ == "__main__":
    main()
