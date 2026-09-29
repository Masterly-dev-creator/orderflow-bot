"""Von's daily NQ trade plans (@VoNQTradePlans, Substack): his "major" levels +
his flush-and-reclaim rule, tested mechanically on NQ futures 1-min bars.

PRE-REGISTERED (written before any of his past plans were collected):
  levels   calibration/von_levels.csv (collected by Cowork from his archive):
           session_date,level,kind,post_date,post_title -- MAJOR levels only,
           kind = support | resistance, session_date = the day the plan is FOR
  bars     MNQ futures 1-min (Databento), the contract his levels are on: per
           day, the listed contract (M/U/Z) whose 08:30 open is closest to the
           middle of his levels (handles the TradingView NQ1! roll)
  LONG     09:00-14:30 CT, for any major level L: a bar trades below L - 2
           (the flush), then within 30 bars a bar CLOSES above L + 5 (accepts
           over it with a buffer) -> long at the next bar's open; stop = lowest
           low since the flush - 0.5; target = the next major level above the
           entry; skip if target < 1R.
  SHORT    mirror image (pop above L + 2, then a close below L - 5; stop =
           highest high since the pop + 0.5; target = next major level below).
           He "shies away from shorts", so shorts are also reported separately.
  common   one position at a time, max 3 trades a day, fill next open + 1 tick,
           $300 risk (cap 10 MNQ), $0.75/side, flat 14:55 CT (research_nso).
  PASS     longs+shorts together: >= 30 trades, avg R > 0, session-bootstrap
           95% CI lower bound > 0, avg R > 0 in both halves (by date).
           Longs alone reported for information (his main play).

  py research_von_levels.py --cost      price the missing futures bars first
  py research_von_levels.py
"""
import argparse
import csv
import os
import random
import statistics as st
from collections import defaultdict
from datetime import date, datetime, timedelta

import research_nso as R
from orderflow.core import CT, NS

LEVELS = "calibration/von_levels.csv"
CONTRACTS = {"H": 3, "M": 6, "U": 9, "Z": 12}


def load_levels():
    per_day = defaultdict(list)
    for r in csv.DictReader(open(LEVELS, newline="", encoding="utf-8")):
        try:
            per_day[date.fromisoformat(r["session_date"].strip())].append(float(r["level"]))
        except (ValueError, KeyError):
            continue
    return {d: sorted(set(v)) for d, v in per_day.items() if v}


def contracts_for(d: date):
    """The two nearest quarterly MNQ contracts trading on day d (front + next)."""
    out, y = [], d.year
    for yy in (y, y + 1):
        for code, m in CONTRACTS.items():
            expiry = date(yy, m, 15) + timedelta(days=(4 - date(yy, m, 15).weekday()) % 7)   # 3rd Friday-ish
            if expiry >= d:
                out.append((expiry, f"MNQ{code}{str(yy)[-1]}"))
    return [s for _, s in sorted(out)[:2]]


def bars_path(sym, a, b):
    return f"calibration/ohlcv1m_{sym}_{a}_{b}.dbn"


def fetch_raw(sym, a, b, cost_only=False):
    import databento as db
    path = bars_path(sym, a, b)
    if cost_only:
        return 0.0 if os.path.exists(path) else db.Historical().metadata.get_cost(
            dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="raw_symbol", symbols=[sym], start=a, end=b)
    if not os.path.exists(path):
        from orderflow.adapters import fetch_to_cache
        fetch_to_cache(db.Historical(), path, dataset="GLBX.MDP3", stype_in="raw_symbol",
                       schema="ohlcv-1m", symbols=[sym], start=a, end=b)
    recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                   for r in db.DBNStore.from_file(path)})
    return recs, [x[0] for x in recs]


def signal_fn(levels):
    def sig(i, b, s):
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        arm = s.setdefault("arm", {})                  # (L, side) -> [bars_left, extreme]
        for L in levels:                               # arm flushes / pops
            if l < L - 2:
                k = arm.get((L, 1))
                arm[(L, 1)] = [30, min(l, k[1]) if k else l]
            if h > L + 2:
                k = arm.get((L, -1))
                arm[(L, -1)] = [30, max(h, k[1]) if k else h]
        for (L, side), k in list(arm.items()):
            if side > 0:
                k[1] = min(k[1], l)
            else:
                k[1] = max(k[1], h)
            k[0] -= 1
            if k[0] < 0:
                del arm[(L, side)]
                continue
            if not ("09:00" <= hm <= "14:30"):
                continue
            if (side > 0 and c > L + 5) or (side < 0 and c < L - 5):
                del arm[(L, side)]
                stop = k[1] - 0.5 if side > 0 else k[1] + 0.5
                nxt = [x for x in levels if (x > c + 1 if side > 0 else x < c - 1)]
                if not nxt:
                    continue
                tgt = min(nxt) if side > 0 else max(nxt)
                if abs(tgt - c) < abs(c - stop):
                    continue
                return side, stop, tgt, "long" if side > 0 else "short"
        return None
    return sig


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    lv = load_levels()
    days = sorted(d for d in lv if d < datetime.now(CT).date())    # finished sessions only
    print(f"{len(days)} plan days ({days[0]} .. {days[-1]}), {sum(len(v) for v in lv.values())} major levels")
    a0, b0 = (days[0] - timedelta(days=1)).isoformat(), (days[-1] + timedelta(days=1)).isoformat()
    syms = sorted({s for d in days for s in contracts_for(d)})
    if a.cost:
        tot = sum(fetch_raw(s, a0, b0, cost_only=True) for s in syms)
        print(f"futures 1-min for {syms} {a0}..{b0}: ${tot:.2f} (0 if cached)")
        return
    data = {s: fetch_raw(s, a0, b0) for s in syms}
    res = {}
    for d in days:
        L = lv[d]
        mid = (L[0] + L[-1]) / 2
        best = None
        for s in contracts_for(d):
            recs, idx = data[s]
            rth = R.window(recs, idx, R.ct(d, "08:30"), R.ct(d, "15:00"))
            if len(rth) >= 300 and (best is None or abs(rth[0][1] - mid) < best[0]):
                best = (abs(rth[0][1] - mid), s, rth)
        if best is None:
            print(f"{d}: no futures bars, skipped")
            continue
        res[d.isoformat()] = R.run_bars(best[2], signal_fn(L), 3)
    rs = [p.r_multiple for ps in res.values() for p in ps]
    longs = [p.r_multiple for ps in res.values() for p in ps if p.direction > 0]
    shorts = [p.r_multiple for ps in res.values() for p in ps if p.direction < 0]
    by = {k: [p.r_multiple for p in v] for k, v in res.items() if v}
    random.seed(37)
    keys = list(by)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000)) if keys else [0]
    half = sorted(res)[len(res) // 2] if res else ""
    h1 = [x for k, v in by.items() if k < half for x in v]
    h2 = [x for k, v in by.items() if k >= half for x in v]
    f = lambda xs: f"{len(xs)} trades, win {100 * sum(x > 0 for x in xs) / len(xs):.0f}%, avg {st.mean(xs):+.3f}R" if xs else "0 trades"
    print(f"\nall:    {f(rs)}  95% CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]")
    print(f"longs:  {f(longs)}\nshorts: {f(shorts)}")
    print(f"halves: {st.mean(h1) if h1 else float('nan'):+.3f}R / {st.mean(h2) if h2 else float('nan'):+.3f}R")
    ok = len(rs) >= 30 and st.mean(rs) > 0 and boots[100] > 0 and h1 and h2 and st.mean(h1) > 0 and st.mean(h2) > 0
    print("VERDICT:", "PASS" if ok else ("INCONCLUSIVE (<30 trades)" if len(rs) < 30 else "FAIL"))


if __name__ == "__main__":
    main()
