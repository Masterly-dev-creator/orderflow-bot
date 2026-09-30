"""Adam's volume-profile setups ("The MOST POWERFUL Day Trading Indicator",
order-flow course), written as rules.

PRE-REGISTERED (2026-09-29, before any profile was computed):
  data     cached MNQ.v.0 1-min bars, sessions of 2023, 2024, 2025, 2026
           (research_nso periods + research_l2_2025's 2025; holidays and roll
           weeks excluded). Profile = each 1-min bar's volume spread evenly
           over its high-low range in 0.25 ticks (an approximation: no tick data)
  value    40% value area (his setting): start at the POC, add the neighbouring
           price row with more volume until >= 40% of the volume
  costs    R net of $1.50 round turn per MNQ contract ($2/pt); 1 tick slippage
           on entry; stop first when one bar touches stop and target

  A  HOURLY BIAS   profiles 08:30-09:30, 09:30-10:30, ... 12:30-13:30 CT.
     close > VAH = long, close < VAL = short, inside = no trade.
     entry at the next 1-min open; stop 1 tick beyond the far value-area edge
     (long: VAL, short: VAH); target 2R; out at the end of that next hour or
     14:55; one position at a time.
  B  OVERNIGHT VALUE AREA RETRACEMENT   overnight profile 00:00-08:00 CT (his
     01:00-09:00 ET). Direction = yesterday's RTH (08:30-15:00) close vs its
     own 40% value area: below VAL = short, above VAH = long, inside = no trade.
     Needs the 08:30 open OUTSIDE the overnight value area on the far side
     (short: open < ON VAL) so the move into it is a retracement. 08:30-10:30:
     once a 5-min bar has traded inside the ON value area, enter on the break
     of the last such 5-min bar's low (short) / high (long), filled at that
     price on the 1-min bars; stop 1 tick beyond the session extreme so far
     (short: highest high since 08:30); target 2R; flat 14:55; one trade a day.
  PASS (each test separately)  >= 30 trades, avg R > 0, session-bootstrap 95%
     CI lower bound > 0, and avg R > 0 in at least 3 of the 4 years.

  py research_adam_profiles.py
"""
import bisect
import random
import statistics as st
from datetime import datetime

import databento as db

import research_l2_2025 as Y25
import research_nso as R
from orderflow.core import CT, NS

TICK, PT_USD, COMM_RT = 0.25, 2.0, 1.50
MIN = 60 * NS


def profile_va(bars, frac=0.40):
    """(poc, val, vah) of the bars' volume profile."""
    vol = {}
    for _, o, h, l, c, v in bars:
        lo, hi = round(l / TICK), round(h / TICK)
        n = hi - lo + 1
        for k in range(lo, hi + 1):
            vol[k] = vol.get(k, 0.0) + v / n
    if not vol:
        return None
    keys = sorted(vol)
    total = sum(vol.values())
    poc = max(keys, key=lambda k: vol[k])
    i = j = keys.index(poc)
    got = vol[poc]
    while got < frac * total:
        up = vol[keys[j + 1]] if j + 1 < len(keys) else -1
        dn = vol[keys[i - 1]] if i > 0 else -1
        if up >= dn:
            j += 1
            got += up
        else:
            i -= 1
            got += dn
    return poc * TICK, keys[i] * TICK, keys[j] * TICK


def r_net(entry, stop, exit_px, side):
    risk = abs(entry - stop)
    return ((exit_px - entry) * side * PT_USD - COMM_RT) / (risk * PT_USD)


def run_trade(bars, side, entry, stop, target, until_ns, start_i=0, same_bar=None):
    """Walk 1-min bars from start_i; returns (exit_px, index of exit bar)."""
    for k in range(start_i, len(bars)):
        ts, o, h, l, c, v = bars[k]
        if ts >= until_ns:
            return o, k
        hit_stop = (l <= stop) if side > 0 else (h >= stop)
        hit_tgt = (h >= target) if side > 0 else (l <= target)
        if k == start_i and same_bar is not None:      # entry bar: only the part after the fill counts
            hit_tgt = hit_tgt and same_bar
        if hit_stop:
            return stop, k
        if hit_tgt:
            return target, k
    return bars[-1][4], len(bars) - 1


def test_a(d, nq, nq_i):
    out = []
    bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    for hh in ("08:30", "09:30", "10:30", "11:30", "12:30"):
        a = R.ct(d, hh)
        b = a + 60 * MIN
        prof = R.window(nq, nq_i, a, b)
        if len(prof) < 50:
            continue
        va = profile_va(prof)
        if va is None:
            continue
        _, val, vah = va
        c = prof[-1][4]
        side = 1 if c > vah else -1 if c < val else 0
        if not side:
            continue
        i = bisect.bisect_left([x[0] for x in bars], b)
        if i >= len(bars):
            continue
        entry = bars[i][1] + side * TICK
        stop = (val - TICK) if side > 0 else (vah + TICK)
        if (entry - stop) * side < 4 * TICK:
            continue
        target = entry + side * 2 * abs(entry - stop)
        until = min(b + 60 * MIN, R.ct(d, "14:55"))
        px, _ = run_trade(bars, side, entry, stop, target, until, i)
        out.append(r_net(entry, stop, px, side))
    return out


def rth_bias(d_prev, nq, nq_i):
    prof = R.window(nq, nq_i, R.ct(d_prev, "08:30"), R.ct(d_prev, "15:00"))
    if len(prof) < 300:
        return 0
    _, val, vah = profile_va(prof)
    c = prof[-1][4]
    return 1 if c > vah else -1 if c < val else 0


def test_b(d, prev, nq, nq_i):
    side = rth_bias(prev, nq, nq_i)
    if not side:
        return []
    on = R.window(nq, nq_i, R.ct(d, "00:00"), R.ct(d, "08:00"))
    bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    if len(on) < 200 or len(bars) < 300:
        return []
    _, val, vah = profile_va(on)
    o = bars[0][1]
    if not ((side < 0 and o < val) or (side > 0 and o > vah)):
        return []
    b5 = R.resample(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "10:30")), 5)
    trig = None
    for q, (ts5, o5, h5, l5, c5, v5) in enumerate(b5):
        # 1) does this 5-min bar break the trigger set by an earlier bar?
        if trig is not None:
            for k in range(bisect.bisect_left([x[0] for x in bars], ts5), len(bars)):
                ts, oo, h, l, c, v = bars[k]
                if ts >= ts5 + 5 * MIN:
                    break
                broke = (l <= trig) if side < 0 else (h >= trig)
                if broke:
                    entry = (min(oo, trig) if side < 0 else max(oo, trig)) + side * TICK
                    hi_lo = [x for x in bars[:k]]
                    ext_px = max(x[2] for x in hi_lo) if side < 0 else min(x[3] for x in hi_lo)
                    stop = ext_px + TICK if side < 0 else ext_px - TICK
                    if (entry - stop) * side < 4 * TICK:
                        return []
                    target = entry + side * 2 * abs(entry - stop)
                    # rest of the fill bar: stop can hit; target only if the bar's range reaches it after
                    px, _ = run_trade(bars, side, entry, stop, target, R.ct(d, "14:55"), k, same_bar=False)
                    return [r_net(entry, stop, px, side)]
        # 2) did this 5-min bar trade inside the overnight value area? -> new trigger
        if h5 >= val and l5 <= vah:
            trig = l5 if side < 0 else h5
    return []


def load_year(y):
    if y == "2025":
        files = Y25.M1_FILES
        recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                       for f in files for r in db.DBNStore.from_file(f)})
        return recs, [r[0] for r in recs]
    R.use_period(y)
    return R.load_1m("MNQ")


def verdict(label, by):
    rs = [x for v in by.values() for x in v]
    if not rs:
        print(f"{label}: 0 trades")
        return
    keys = sorted(k for k, v in by.items() if v)
    random.seed(37)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    print(f"\n{label}: {len(rs)} trades on {len(keys)} days  win {100 * sum(r > 0 for r in rs) / len(rs):.0f}%  "
          f"avg {st.mean(rs):+.3f}R  95% CI [{boots[100]:+.3f}, {boots[-101]:+.3f}]  total {sum(rs):+.1f}R")
    pos = 0
    for y in ("2023", "2024", "2025", "2026"):
        yr = [x for k, v in by.items() if k.startswith(y) for x in v]
        if yr:
            pos += st.mean(yr) > 0
            print(f"   {y}: {len(yr):>4} trades  win {100 * sum(r > 0 for r in yr) / len(yr):3.0f}%  avg {st.mean(yr):+.3f}R")
    ok = len(rs) >= 30 and st.mean(rs) > 0 and boots[100] > 0 and pos >= 3
    print("   VERDICT:", "PASS" if ok else ("INCONCLUSIVE (<30)" if len(rs) < 30 else "FAIL"))


def main() -> None:
    by_a, by_b = {}, {}
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
        R.use_period(y)
        n = 0
        for d, prev, _ in R.sessions():
            if len(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
                continue
            n += 1
            k = d.isoformat()
            by_a[k] = test_a(d, nq, nq_i)
            by_b[k] = test_b(d, prev, nq, nq_i)
        print(f"{y}: {n} sessions", flush=True)
    verdict("A  hourly 40% value-area bias", by_a)
    verdict("B  overnight value-area retracement", by_b)


def Y25_main_period():
    """Register the 2025 period exactly as research_l2_2025 does."""
    from datetime import date
    R.PERIODS["2025"] = dict(
        A=date(2025, 1, 2), B=date(2025, 12, 9), warm=date(2024, 12, 2),
        holidays={date(2025, 1, 1), date(2025, 1, 9), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
                  date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 3), date(2025, 7, 4), date(2025, 9, 1),
                  date(2025, 11, 27), date(2025, 11, 28)},
        excl=Y25.weeks(2025, 3, 10) | Y25.weeks(2025, 6, 9) | Y25.weeks(2025, 9, 8),
        m1=("2024-12-01", "2025-12-10"), d1=("2023-01-01", "2026-09-25"), gex=False, fut=lambda d: None)


if __name__ == "__main__":
    main()
