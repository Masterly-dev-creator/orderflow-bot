"""NeverStoppedOut-style framework, MY objective interpretation (his exact
rules were not available -- built from his video titles: ORB, support &
resistance, trend/flags, multiple timeframes, Stochastic RSI).

PRE-REGISTERED (written before any of these sessions' data was loaded):
  sessions  weekdays 2025-01-02..02-28 and 06-02..07-31 (untouched by every
            earlier test), excluding 01-09 (national day of mourning), 01-20,
            02-17, 06-19, 07-03, 07-04 and the June roll week 06-09..06-13;
            MNQ.v.0 (front month) ohlcv-1m
  trend     15-min bars; UP = last completed close > EMA20 and EMA20 rising
            (vs the previous 15-min bar); DOWN = mirror; else no trade
  setup     opening range 08:30-08:44 CT; ARMED by a 1-min close beyond it in
            the trend direction, 08:45-11:00
  entry     5-min Stochastic RSI (RSI 14, stoch 14, %K 3, %D 3): long when %K
            crosses above %D with %K < 20 (short: crosses below, %K > 80), at a
            5-min close after arming and before 11:30, and price has not
            closed back beyond the opposite side of the range; fill at the
            next 1-min open
  exits     stop 1 tick beyond the opposite side of the range, target 2R;
            flat 14:55; stop first if a bar touches both
  S/R       skip if the prior session's RTH high (long) / low (short) lies
            between entry and entry + 1R
  costs     $300 risk (floor contracts, skip if 0), 1 tick slippage,
            $0.75/side, one trade per day
  PASS      avg R > 0 AND session-bootstrap 95% CI lower bound > 0, >= 30
            trades (fewer = INCONCLUSIVE)
  diagnostics (not deciding): no Stoch RSI (enter at the break), no trend
  filter, no S/R filter

  python research_framework.py --cost
  python research_framework.py
"""
import argparse
import bisect
import os
import random
import statistics as st
from datetime import date, datetime, time, timedelta

from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS
from orderflow.risk import RiskPlan
from orderflow.trade import BracketManager

CFG = INSTRUMENTS["MNQ"]
TICK = CFG.tick_size
PATH = "calibration/ohlcv1m_MNQ.v.0_2024-12-01_2025-08-01.dbn"
RANGES = [(date(2025, 1, 2), date(2025, 2, 28)), (date(2025, 6, 2), date(2025, 7, 31))]
EXCLUDE = {date(2025, 1, 9), date(2025, 1, 20), date(2025, 2, 17), date(2025, 6, 19),
           date(2025, 7, 3), date(2025, 7, 4)} | {date(2025, 6, d) for d in range(9, 14)}


def sessions():
    for a, b in RANGES:
        d = a
        while d <= b:
            if d.weekday() < 5 and d not in EXCLUDE:
                yield d
            d += timedelta(days=1)


def ct(d, hm):
    return int(datetime.combine(d, time.fromisoformat(hm), tzinfo=CT).timestamp()) * NS


def load():
    import databento as db
    if not os.path.exists(PATH):
        from orderflow.adapters import fetch_to_cache
        fetch_to_cache(db.Historical(), PATH, dataset="GLBX.MDP3", schema="ohlcv-1m",
                       stype_in="continuous", symbols=["MNQ.v.0"], start="2024-12-01", end="2025-08-01")
    recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                   for r in db.DBNStore.from_file(PATH)})
    return recs, [r[0] for r in recs]


def resample(recs, minutes):
    """Clock-aligned OHLC bars from 1-min records: {bucket_start_ns: [o,h,l,c,end_ns]}."""
    step = minutes * 60 * NS
    out = {}
    for ts, o, h, l, c in recs:
        k = ts - ts % step
        b = out.get(k)
        if b is None:
            out[k] = [o, h, l, c, k + step]
        else:
            b[1], b[2], b[3] = max(b[1], h), min(b[2], l), c
    return dict(sorted(out.items()))


def ema(values, n):
    k, e, out = 2 / (n + 1), None, []
    for v in values:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def stoch_rsi(closes, rsi_n=14, st_n=14, k_n=3, d_n=3):
    """Wilder RSI -> stochastic of RSI -> %K (SMA k_n) and %D (SMA d_n)."""
    rsi, avg_g, avg_l = [], None, None
    for i in range(len(closes)):
        if i == 0:
            rsi.append(None)
            continue
        ch = closes[i] - closes[i - 1]
        g, l = max(ch, 0.0), max(-ch, 0.0)
        if i <= rsi_n:
            avg_g = (avg_g or 0) + g / rsi_n
            avg_l = (avg_l or 0) + l / rsi_n
            rsi.append(None if i < rsi_n else (100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)))
            continue
        avg_g = (avg_g * (rsi_n - 1) + g) / rsi_n
        avg_l = (avg_l * (rsi_n - 1) + l) / rsi_n
        rsi.append(100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l))
    raw = []
    for i in range(len(rsi)):
        w = [x for x in rsi[max(0, i - st_n + 1):i + 1] if x is not None]
        if len(w) < st_n:
            raw.append(None)
            continue
        lo, hi = min(w), max(w)
        raw.append(50.0 if hi == lo else 100 * (rsi[i] - lo) / (hi - lo))

    def sma(xs, n):
        out = []
        for i in range(len(xs)):
            w = xs[max(0, i - n + 1):i + 1]
            out.append(None if len(w) < n or any(x is None for x in w) else sum(w) / n)
        return out
    k = sma(raw, k_n)
    return k, sma(k, d_n)


def run_session(d, recs, idx, bars15, ema15, bars5, k5, d5, prev_hilo,
                use_stoch=True, use_trend=True, use_sr=True):
    o_ns, or_end, arm_end, entry_end, flat = (ct(d, h) for h in ("08:30", "08:45", "11:00", "11:30", "14:55"))
    i0, i1 = bisect.bisect_left(idx, o_ns), bisect.bisect_left(idx, flat)
    day = recs[i0:i1]
    if len(day) < 300:
        return None
    orb = [r for r in day if r[0] < or_end]
    or_hi, or_lo = max(r[2] for r in orb), min(r[3] for r in orb)

    k15, ends15 = bars15["keys"], bars15["ends"]

    def trend_at(ts):
        i = bisect.bisect_right(ends15, ts) - 1          # last 15-min bar completed by ts
        if i < 1:
            return 0
        c, e, e_prev = bars15["bars"][k15[i]][3], ema15[i], ema15[i - 1]
        return 1 if c > e and e > e_prev else -1 if c < e and e < e_prev else 0

    m = BracketManager(CFG, 1, 0.75)
    armed = 0
    pending = None                                         # (dirn, stop, n) to fill at next bar open
    done = False
    for ts, o, h, l, c in day:
        if pending is not None:
            dirn, stop = pending
            entry = o + dirn * TICK
            r_pts = abs(entry - stop)
            n = int(300 // (r_pts * CFG.point_value)) if r_pts > 0 else 0
            ok = n > 0
            if ok and use_sr:
                lvl = prev_hilo[0] if dirn > 0 else prev_hilo[1]
                if lvl is not None and 0 < (lvl - entry) * dirn < r_pts:
                    ok = False
            if ok:
                sp = round(r_pts / TICK) * TICK
                plan = RiskPlan(dirn, o, o - dirn * sp, o + dirn * 2 * sp, sp, 2 * sp,
                                min(n, 10), min(n, 10) * sp * CFG.point_value, 0.0, 1.0)
                m.fill_now(dirn, plan, o, ts)
            pending, done = None, True
        m.on_bar(o, h, l, ts)
        if done or ts < or_end:
            continue
        close_ts = ts + 60 * NS
        if not armed and ts < arm_end:
            tr = trend_at(close_ts)
            if (tr > 0 or not use_trend) and c > or_hi:
                armed = 1
            elif (tr < 0 or not use_trend) and c < or_lo:
                armed = -1
            if armed and not use_stoch:
                pending = (armed, or_lo - TICK if armed > 0 else or_hi + TICK)
            continue
        if armed and use_stoch and close_ts <= entry_end and close_ts % (5 * 60 * NS) == 0:
            if (armed > 0 and c < or_lo) or (armed < 0 and c > or_hi):
                done = True                                 # setup failed
                continue
            j = bars5["pos"].get(close_ts - 5 * 60 * NS, -1)
            if j >= 1 and None not in (k5[j], d5[j], k5[j - 1], d5[j - 1]):
                up = k5[j - 1] <= d5[j - 1] and k5[j] > d5[j] and k5[j] < 20
                dn = k5[j - 1] >= d5[j - 1] and k5[j] < d5[j] and k5[j] > 80
                if (armed > 0 and up) or (armed < 0 and dn):
                    pending = (armed, or_lo - TICK if armed > 0 else or_hi + TICK)
        if armed and use_stoch and close_ts > entry_end:
            done = True
    m.flatten(day[-1][4], day[-1][0])
    return m.closed


def report(results, label):
    by = {s: [p.r_multiple for p in ps] for s, ps in results.items() if ps}
    rs = [x for v in by.values() for x in v]
    if not rs:
        return f"  {label:<26} 0 trades", 0, 0.0, 0.0
    random.seed(29)
    keys = list(by)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    pnl = sum(p.pnl_usd for ps in results.values() for p in ps)
    return (f"  {label:<26}{len(rs):>4} trades {len(keys):>3} sess  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%"
            f"  avg {st.mean(rs):+.3f}R  CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]  net ${pnl:>+8,.0f}",
            len(rs), st.mean(rs), boots[100])


def indexed(bars):
    keys = list(bars)
    return {"bars": bars, "keys": keys, "ends": [bars[k][4] for k in keys],
            "pos": {k: i for i, k in enumerate(keys)}}


def main() -> None:
    recs, idx = load()
    b15 = resample(recs, 15)
    bars15 = indexed(b15)
    e15 = ema([b[3] for b in b15.values()], 20)
    b5 = resample(recs, 5)
    bars5 = indexed(b5)
    k5, d5 = stoch_rsi([b[3] for b in b5.values()])
    variants = {"PRIMARY": {}, "no Stoch RSI": dict(use_stoch=False),
                "no trend filter": dict(use_trend=False), "no S/R filter": dict(use_sr=False)}
    out = {v: {} for v in variants}
    for d in sessions():
        # prior session's RTH high/low (08:30-15:00 CT of the previous trading day with data)
        pd_ = d - timedelta(days=1)
        while True:
            a, b = bisect.bisect_left(idx, ct(pd_, "08:30")), bisect.bisect_left(idx, ct(pd_, "15:00"))
            if b - a > 200 or (d - pd_).days > 5:
                break
            pd_ -= timedelta(days=1)
        rth = recs[a:b]
        hilo = (max(r[2] for r in rth), min(r[3] for r in rth)) if rth else (None, None)
        for v, kw in variants.items():
            r = run_session(d, recs, idx, bars15, e15, bars5, k5, d5, hilo, **kw)
            if r is not None:
                out[v][d.isoformat()] = r
    n_s = len(out["PRIMARY"])
    print(f"{n_s} sessions evaluated")
    for v in variants:
        print(report(out[v], v + (" (pre-registered)" if v == "PRIMARY" else ""))[0])
    _, n, avg, lo = report(out["PRIMARY"], "")
    verdict = ("INCONCLUSIVE" if n < 30 else "PASS" if avg > 0 and lo > 0 else "FAIL")
    print(f"\nVERDICT: {verdict}  ({n} trades, avg {avg:+.3f}R, CI lower {lo:+.3f})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    if a.cost:
        import databento as db
        c = 0.0 if os.path.exists(PATH) else db.Historical().metadata.get_cost(
            dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous", symbols=["MNQ.v.0"],
            start="2024-12-01", end="2025-08-01")
        print(f"{len(list(sessions()))} sessions; ohlcv-1m cost ${c:.2f}")
    else:
        main()
