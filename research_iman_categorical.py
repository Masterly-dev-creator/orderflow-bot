"""Iman Trading's "categorical trading", as a mechanical approximation.

PRE-REGISTERED (written before any 1-second data was loaded; his own
stated rules, from the "Categorical Trading" video, 2026-09-29):
  data     MNQ.v.0 ohlcv-1s, 08:30-09:00 CT, every session of 2023, 2024,
           Apr-Sep 2026 (research_nso periods); 20-second bars built from it
  window   signals 08:33-08:50 CT (his 09:33-09:50 ET); flat by 09:00
  regime   consolidation = efficiency ratio over the last 10 bars < 0.3
           (|close - close 10 bars ago| / sum of |bar-to-bar changes|);
           direction -> no trade (he skips it)
  entry    long if close < middle of the last 15 bars' range, short if above
           ("mean reversion inside consolidation"); fill next bar open +/- 1 tick
  bracket  stop = target = 0.5 x ATR(14) of the 20-s bars (1:1), >= 1 tick
  skip     close within 1 ATR of the RTH high / low so far; or the last bar's
           range > 2 x ATR ("no trade after a huge candle")
  exits    simulated on 1-second bars; stop first if one second touches both
  common   one position at a time, max 5 trades a day; R per contract net of
           $0.75/side commission (MNQ $2/pt)
  PASS     >= 30 trades, avg R > 0, session-bootstrap 95% CI lower bound > 0,
           avg R > 0 in both halves (by date)

  py research_iman_categorical.py --cost
  py research_iman_categorical.py
"""
import argparse
import os
import random
import statistics as st
from datetime import datetime, timezone

import research_nso as R
from orderflow.core import CT, NS

TICK, PT_USD, COMM_RT = 0.25, 2.0, 1.50
DIR = "calibration/iman_1s"


def day_path(d):
    return f"{DIR}/mnq1s_{d.isoformat()}.dbn"


def fetch_day(d, cost_only=False):
    import databento as db
    s, e = R.ct(d, "08:30") // NS, R.ct(d, "09:00") // NS
    start = datetime.fromtimestamp(s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    end = datetime.fromtimestamp(e, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    if cost_only:
        return 0.0 if os.path.exists(day_path(d)) else db.Historical().metadata.get_cost(
            dataset="GLBX.MDP3", schema="ohlcv-1s", stype_in="continuous", symbols=["MNQ.v.0"], start=start, end=end)
    if not os.path.exists(day_path(d)):
        from orderflow.adapters import fetch_to_cache
        os.makedirs(DIR, exist_ok=True)
        fetch_to_cache(db.Historical(), day_path(d), dataset="GLBX.MDP3", stype_in="continuous",
                       schema="ohlcv-1s", symbols=["MNQ.v.0"], start=start, end=end)
    return sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                   for r in db.DBNStore.from_file(day_path(d))})


def bars20(sec):
    out = {}
    for ts, o, h, l, c in sec:
        k = ts - ts % (20 * NS)
        b = out.get(k)
        if b is None:
            out[k] = [k, o, h, l, c]
        else:
            b[2], b[3], b[4] = max(b[2], h), min(b[3], l), c
    return [tuple(x) for x in sorted(out.values())]


def run_day(sec):
    b20 = bars20(sec)
    trades, pos_until = [], 0
    for i in range(15, len(b20) - 1):
        ts, o, h, l, c = b20[i]
        close_ts = ts + 20 * NS
        hm = datetime.fromtimestamp(close_ts / NS, CT).strftime("%H:%M:%S")
        if not ("08:33:00" <= hm <= "08:50:00") or close_ts < pos_until or len(trades) >= 5:
            continue
        closes = [x[4] for x in b20[i - 10:i + 1]]
        path = sum(abs(closes[k] - closes[k - 1]) for k in range(1, len(closes)))
        er = abs(closes[-1] - closes[0]) / path if path else 1.0
        if er >= 0.3:
            continue                                          # direction: skip
        rngs = [x[2] - x[3] for x in b20[i - 13:i + 1]]
        atr = st.mean(rngs)
        if atr <= 0 or (h - l) > 2 * atr:
            continue
        rth_hi = max(x[2] for x in b20[:i + 1])
        rth_lo = min(x[3] for x in b20[:i + 1])
        if c >= rth_hi - atr or c <= rth_lo + atr:
            continue                                          # near high / low of day
        box = b20[i - 14:i + 1]
        mid = (max(x[2] for x in box) + min(x[3] for x in box)) / 2
        side = 1 if c < mid else -1 if c > mid else 0
        if not side:
            continue
        dist = max(TICK, round(0.5 * atr / TICK) * TICK)
        entry_ts = b20[i + 1][0]
        entry = b20[i + 1][1] + side * TICK
        stop, tgt = entry - side * dist, entry + side * dist
        exit_px, exit_ts = None, None
        for s_ in sec:
            if s_[0] < entry_ts:
                continue
            if datetime.fromtimestamp(s_[0] / NS, CT).strftime("%H:%M") >= "09:00":
                exit_px, exit_ts = s_[1], s_[0]
                break
            if (s_[3] <= stop) if side > 0 else (s_[2] >= stop):
                exit_px, exit_ts = stop, s_[0]
                break
            if (s_[2] >= tgt) if side > 0 else (s_[3] <= tgt):
                exit_px, exit_ts = tgt, s_[0]
                break
        if exit_px is None:
            exit_px, exit_ts = sec[-1][4], sec[-1][0]
        pts = (exit_px - entry) * side
        trades.append(((pts * PT_USD - COMM_RT) / (dist * PT_USD), pts / dist))   # (net R, gross R)
        pos_until = exit_ts + NS
    return trades


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    days = []
    for period in ("2023", "2024", "2026"):
        R.use_period(period)
        days += [d for d, _, _ in R.sessions()]
    if a.cost:
        print(f"{len(days)} sessions, uncached 1-s windows: ${sum(fetch_day(d, cost_only=True) for d in days):.2f}")
        return
    by, gross_all = {}, []
    for n, d in enumerate(days, 1):
        sec = fetch_day(d)
        if len(sec) < 600:
            continue
        tr = run_day(sec)
        by[d.isoformat()] = [x[0] for x in tr]
        gross_all.extend(x[1] for x in tr)
        if n % 50 == 0:
            print(f"{n}/{len(days)} days", flush=True)
    rs = [x for v in by.values() for x in v]
    keys = sorted(k for k, v in by.items() if v)
    random.seed(37)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    half = keys[len(keys) // 2]
    h1 = [x for k in keys if k < half for x in by[k]]
    h2 = [x for k in keys if k >= half for x in by[k]]
    print(f"\n{len(rs)} trades on {len(keys)} days  win {100 * sum(r > 0 for r in rs) / len(rs):.0f}%  "
          f"avg {st.mean(rs):+.3f}R net  95% CI [{boots[100]:+.3f}, {boots[-101]:+.3f}]  "
          f"halves {st.mean(h1):+.3f} / {st.mean(h2):+.3f}")
    print(f"before commissions: avg {st.mean(gross_all):+.3f}R  (so costs take {st.mean(gross_all) - st.mean(rs):.3f}R a trade)")
    for yr in ("2023", "2024", "2026"):
        y = [x for k, v in by.items() if k.startswith(yr) for x in v]
        if y:
            print(f"   {yr}: {len(y)} trades  avg {st.mean(y):+.3f}R")
    ok = len(rs) >= 30 and st.mean(rs) > 0 and boots[100] > 0 and st.mean(h1) > 0 and st.mean(h2) > 0
    print("VERDICT:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
