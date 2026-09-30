"""Chris Drysdale's VWAP Wave system -- the four core setups, mechanical core only.
(His entries also use order-flow confirmation -- cumulative delta, TickStrike,
NYSE TICK, VIX -- which cannot be coded; this tests the levels + rules.)

PRE-REGISTERED (2026-09-30, before any result; rules from "Master the VWAP Wave
System: 4 Setups" and "The Only VWAP Strategy You'll Ever Need"):
  data    MNQ.v.0 and MES.v.0 1-min, research_nso sessions 2023-2026; 5-min
          candles for the setups, 1-min bars for fills and exits
  VWAP    Globex session VWAP (his toolkit): anchored 17:00 CT the evening
          before, typical price x volume, +/- 1 volume-weighted standard
          deviation = value area high / low (U / L)
  window  signal candles closing 09:00-11:00 CT (he trades 10:00-12:00 ET live);
          one position at a time, 3 trades a day, flat 14:55 CT
  terms   outside-up = a 5-min close > U (outside-down mirror); ACCEPTANCE
          outside = 3 consecutive closes outside (15 min). buffer b = 10% of
          (U - VWAP), the "few points" beyond a candle
  S1 price-discovery continuation: after acceptance above U, the FIRST candle
     whose low <= U is the back-test; the first of the next 3 candles that
     closes green and above U is the "sign of strength" -> long next open;
     stop = back-test candle low - b; target 1.5R. Mirror for shorts.
  S2 fade value-area extremes: >= 6 of the last 8 closes inside the bands and
     VWAP touched within the last 12 candles (balance, "travelled into value");
     a candle with high >= U and close < U (rejection) -> short next open;
     stop = its high + b; target = VWAP at entry. Mirror at L.
  S3 return to value: after acceptance above U, 2 consecutive closes back
     inside; then a candle testing U from below (high >= U, close < U) ->
     short next open; stop = its high + b; target = VWAP at entry. Mirror.
  S4 VWAP bounce: after acceptance above U and a break back into value, the
     FIRST candle with low <= VWAP and close > VWAP -> long next open;
     stop = its low - b; target = U at entry. Mirror.
  costs   1 tick slippage on entry; $0.75/side (MNQ $2/pt, MES $5/pt); stop
          first when one bar touches both
  PASS (each setup, each market): >= 30 trades, avg R > 0, session-bootstrap
          95% CI lower bound > 0, avg R > 0 in >= 3 of the 4 years
  (8 setup x market tests: a PASS should also survive the multiple-test view)

  py research_vwap_wave.py
"""
import math
import random
import statistics as st
from datetime import timedelta

import databento as db

import research_nso as R
from orderflow.core import NS
from research_adam_profiles import Y25_main_period, load_year
from research_btm_es import MES_2025

MIN = 60 * NS
SPEC = {"MNQ": dict(tick=0.25, pv=2.0), "MES": dict(tick=0.25, pv=5.0)}


def load(mkt, y):
    if mkt == "MNQ":
        return load_year(y)
    if y == "2025":
        recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                       for f in MES_2025 for r in db.DBNStore.from_file(f)})
        return recs, [r[0] for r in recs]
    R.use_period(y)
    return R.load_1m("MES")


def vwap_bands(bars):
    """Per 1-min bar: (vwap, sd) cumulative from the first bar."""
    pv = pv2 = vv = 0.0
    out = []
    for ts, o, h, l, c, v in bars:
        tp = (h + l + c) / 3
        v = max(v, 1e-9)
        pv += tp * v
        pv2 += tp * tp * v
        vv += v
        m = pv / vv
        out.append((m, math.sqrt(max(pv2 / vv - m * m, 0.0))))
    return out


def day_trades(d, prev, nq, nq_i, spec):
    eth = R.window(nq, nq_i, R.ct(prev, "17:00"), R.ct(d, "15:00"))
    if len(eth) < spec.get("min_bars", 600):
        return []
    vb = vwap_bands(eth)
    rth0 = R.ct(d, "08:30")
    groups = {}
    for j, bar in enumerate(eth):
        if bar[0] >= rth0:
            groups.setdefault((bar[0] - rth0) // (5 * MIN), []).append(j)
    c5 = []                                    # (t, o, h, l, c, vwap, U, L)
    for g in sorted(groups):
        seg = groups[g]
        m, sd = vb[seg[-1]]
        c5.append((rth0 + g * 5 * MIN, eth[seg[0]][1], max(eth[j][2] for j in seg),
                   min(eth[j][3] for j in seg), eth[seg[-1]][4], m, m + sd, m - sd))
    tick, pv = spec["tick"], spec["pv"]
    comm_pts = 1.5 / pv
    trades, busy_until, n_today = [], 0, 0
    run_side = run_len = 0
    acc = 0                                    # last accepted outside side (+1 above U, -1 below L)
    inside_run, broke_in = 0, False
    s1_used = s3_used = s4_used = False
    s1_test = None
    for q, (t5, o, h, l, c, m, U, L) in enumerate(c5):
        side = 1 if c > U else -1 if c < L else 0
        if side:
            run_len = run_len + 1 if side == run_side else 1
            run_side, inside_run = side, 0
            if run_len == 3 and side != acc or (run_len == 3 and side == acc and broke_in):
                acc, broke_in = side, False                 # a (new) acceptance outside
                s1_used = s3_used = s4_used = False
                s1_test = None
        else:
            run_len, run_side = 0, 0
            inside_run += 1
            if acc:
                broke_in = True
        close_ts = t5 + 5 * MIN
        if not (R.ct(d, "09:00") <= close_ts <= R.ct(d, "11:00")) or close_ts < busy_until                 or n_today >= 3 or q + 1 >= len(c5):
            continue
        b = 0.10 * (U - m)
        sig = None                             # (setup, dir, stop, "R"/"px", k or price)
        # S1 price-discovery continuation: first back-test of the band, then first sign of strength
        if acc and not s1_used and (not broke_in or s1_test is not None or inside_run == 1):   # test candle may close just inside
            if s1_test is None and ((l <= U) if acc > 0 else (h >= L)):
                s1_test = (q, l if acc > 0 else h)
            elif s1_test is not None:
                if q - s1_test[0] > 3:
                    s1_used = True
                elif (c > o and c > U) if acc > 0 else (c < o and c < L):
                    sig = ("S1", acc, s1_test[1] - acc * b, "R", 1.5)
                    s1_used = True
        # S2 fade value-area extremes on a balance day
        if sig is None and q >= 12:
            inside8 = sum(1 for x in c5[q - 7:q + 1] if x[7] <= x[4] <= x[6])
            touched = any(x[3] <= x[5] <= x[2] for x in c5[q - 12:q])
            if inside8 >= 6 and touched:
                if h >= U and c < U:
                    sig = ("S2", -1, h + b, "px", m)
                elif l <= L and c > L:
                    sig = ("S2", 1, l - b, "px", m)
        # S3 return to value: accepted back inside (2 closes), band tested from inside and rejected
        if sig is None and acc and broke_in and not s3_used and inside_run >= 2:
            if acc > 0 and h >= U and c < U:
                sig, s3_used = ("S3", -1, h + b, "px", m), True
            elif acc < 0 and l <= L and c > L:
                sig, s3_used = ("S3", 1, l - b, "px", m), True
        # S4 VWAP bounce: first VWAP test after breaking back into value, bounce in the prior direction
        if sig is None and acc and broke_in and not s4_used:
            if acc > 0 and l <= m < c:
                sig, s4_used = ("S4", 1, l - b, "px", U), True
            elif acc < 0 and h >= m > c:
                sig, s4_used = ("S4", -1, h + b, "px", L), True
        if sig is None:
            continue
        name, dr, stop, kind, tgt = sig
        nxt = c5[q + 1]
        entry = nxt[1] + dr * tick
        risk = (entry - stop) * dr
        if risk < 4 * tick:
            continue
        target = entry + dr * tgt * risk if kind == "R" else tgt
        if (target - entry) * dr <= 0:
            continue
        j0 = next(j for j in range(len(eth)) if eth[j][0] >= nxt[0])
        exit_px, jx = eth[-1][4], len(eth) - 1
        for j in range(j0, len(eth)):
            ts, bo, bh, bl, bc, bv = eth[j]
            if ts >= R.ct(d, "14:55"):
                exit_px, jx = bo, j
                break
            if (bl <= stop) if dr > 0 else (bh >= stop):
                exit_px, jx = stop, j
                break
            if (bh >= target) if dr > 0 else (bl <= target):
                exit_px, jx = target, j
                break
        trades.append((name, ((exit_px - entry) * dr - comm_pts) / risk))
        busy_until = eth[jx][0] + MIN
        n_today += 1
    return trades


def verdict(label, by):
    rs = [x for v in by.values() for x in v]
    if len(rs) < 2:
        print(f"  {label:<14} {len(rs)} trades")
        return
    keys = sorted(k for k, v in by.items() if v)
    random.seed(37)
    bs = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    yrs = []
    for y in ("2023", "2024", "2025", "2026"):
        yx = [x for k, v in by.items() if k.startswith(y) for x in v]
        yrs.append(st.mean(yx) if yx else float("nan"))
    pos = sum(1 for x in yrs if x == x and x > 0)
    ok = len(rs) >= 30 and st.mean(rs) > 0 and bs[100] > 0 and pos >= 3
    print(f"  {label:<14} {len(rs):>4} trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  avg {st.mean(rs):+.3f}R  "
          f"CI [{bs[100]:+.2f}, {bs[-101]:+.2f}]  years " + " / ".join(f"{x:+.2f}" for x in yrs) +
          f"  -> {'PASS' if ok else 'FAIL'}")


def main() -> None:
    for mkt in ("MNQ", "MES"):
        by = {s: {} for s in ("S1", "S2", "S3", "S4", "ALL")}
        for y in ("2023", "2024", "2025", "2026"):
            nq, nq_i = load(mkt, y)
            if y == "2025":
                Y25_main_period()
            R.use_period(y)
            for d, prev, _ in R.sessions():
                tr = day_trades(d, prev, nq, nq_i, SPEC[mkt])
                k = d.isoformat()
                for s in by:
                    by[s][k] = [r for n, r in tr if s == "ALL" or n == s]
        print(f"\n{mkt} (Globex VWAP +/-1 SD, 5-min, entries 09:00-11:00 CT, net of costs)")
        for s, lab in (("S1", "S1 continuation"), ("S2", "S2 fade extreme"), ("S3", "S3 return value"),
                       ("S4", "S4 VWAP bounce"), ("ALL", "all four")):
            verdict(lab, by[s])


if __name__ == "__main__":
    main()
