"""Powell ("Dumb Money Concepts") -- his 10am model, rejection blocks, and
his factual claims, tested on MNQ.

PRE-REGISTERED (2026-09-29, written before any of this was computed; rules
from his videos: "The OFFICIAL 10am Trading Guide", "The PD-array that makes
me 6 figures", "Rejection Wick", "News Highs Lows", "How to identify high
probability trading conditions", "Stop getting manipulated"):

  data   cached MNQ.v.0 1-min, sessions of 2023, 2024, 2025, 2026
         (research_nso periods + 2025 from research_l2_2025; holidays and roll
         weeks excluded). ATR = 14-day average true range of the daily bars
         BEFORE the session. Times CT (ET - 1 h). R net of $1.50 round turn per
         MNQ contract; stop first when one bar touches stop and target; flat 14:55.

  A  10AM MODEL  O = open of the 09:00 CT (10:00 ET) 1-min bar.
     manipulation: from 09:00, price moves >= 0.10 x ATR one way from O while
     the other side stays within 0.02 x ATR of O ("no wick"; both sides beyond
     0.02 ATR first = no trade). Up-manipulation -> short, down -> long.
     confirmation: a 5-min candle (09:00-aligned) closes back through O by 10:30.
     entry: limit at O, filled if price trades 1 tick through O by 11:00.
     stop O +/- 0.06 x ATR (his ~20 pt stop), target 5R (his 1:5); 1 trade/day.
  B  REJECTION BLOCK  5-min RTH candles starting 08:30-14:20 (lookback may use
     pre-market). Bearish: high > highest high of the prior 12 five-min candles
     (sweep), close < open, upper wick >= 50% of the candle's range, and the
     wick (from the body top to the high) contains a level: midnight ET open,
     08:30 CT open, 09:00 CT open (from 09:00), prior RTH high / low, overnight
     (prior 17:00 - 08:30) high / low. Bullish = mirror. Entry at the next 5-min
     open (1 tick slippage), stop 1 tick beyond the wick, target 3R; skip if
     risk < 1 point or > 0.15 x ATR; one position at a time, 2 trades a day.
     (Variant without the level: reported, not judged.)
  PASS for A and B: >= 30 trades, avg R > 0, session-bootstrap 95% CI lower
     bound > 0, avg R > 0 in at least 3 of the 4 years.

  CLAIMS (rates reported against his statement and a baseline):
  C1 new week opening gap (Fri 16:00 CT close -> Sun 17:00 CT open, >= 1 pt)
     fills by Friday 16:00 CT the same week: he says ~90%.
  C2 4-hour candles (ET 18/22/02/06/10/14 grid) with no wick on the open side
     (<= 2 pts): price comes back to the open within 5 trading days (30 candles)
     "almost always"; baseline = the low / high of candles with a normal wick.
  C3 NFP: the 07:30 -> 08:30 CT move is reversed by the RTH session (08:30 open
     -> 15:00 close) more often than not; CPI: continues more often than not.
     Baseline: the same comparison on all other days. Release dates from the
     BLS calendar; kept only if the 07:30 bar's volume >= 3 x the median
     07:00-07:29 bar (a release really happened in the data).
  C4 news candle (15-min 07:30-07:45 CT) high / low: after one side is taken,
     price reaches the other side the same day (by 15:00). Baseline: the same
     candle on days without NFP / CPI.
  D  overnight range (17:00 prev -> 08:30 CT) >= 1.0 x ATR = "expanded": he
     says New York then chops. Compared: RTH range / ATR, expanded vs normal.
     Exploratory only: L2 trade R on expanded vs normal days.

  py research_powell.py
"""
import bisect
import random
import statistics as st
from datetime import date, datetime, timedelta, timezone

import databento as db

import research_l2_2025 as Y25
import research_nso as R
from orderflow.core import CT, NS
from research_adam_profiles import Y25_main_period, load_year, verdict

TICK, PT_USD, COMM_RT = 0.25, 2.0, 1.50
MIN = 60 * NS
YEARS = ("2023", "2024", "2025", "2026")

NFP = [date(2023, 1, 6), date(2023, 2, 3), date(2023, 3, 10), date(2023, 4, 7), date(2023, 5, 5), date(2023, 6, 2),
       date(2023, 7, 7), date(2023, 8, 4), date(2023, 9, 1), date(2023, 10, 6), date(2023, 11, 3), date(2023, 12, 8),
       date(2024, 1, 5), date(2024, 2, 2), date(2024, 3, 8), date(2024, 4, 5), date(2024, 5, 3), date(2024, 6, 7),
       date(2024, 7, 5), date(2024, 8, 2), date(2024, 9, 6), date(2024, 10, 4), date(2024, 11, 1), date(2024, 12, 6),
       date(2025, 1, 10), date(2025, 2, 7), date(2025, 3, 7), date(2025, 4, 4), date(2025, 5, 2), date(2025, 6, 6),
       date(2025, 7, 3), date(2025, 8, 1), date(2025, 9, 5), date(2025, 11, 20)]
CPI = [date(2023, 1, 12), date(2023, 2, 14), date(2023, 3, 14), date(2023, 4, 12), date(2023, 5, 10), date(2023, 6, 13),
       date(2023, 7, 12), date(2023, 8, 10), date(2023, 9, 13), date(2023, 10, 12), date(2023, 11, 14), date(2023, 12, 12),
       date(2024, 1, 11), date(2024, 2, 13), date(2024, 3, 12), date(2024, 4, 10), date(2024, 5, 15), date(2024, 6, 12),
       date(2024, 7, 11), date(2024, 8, 14), date(2024, 9, 11), date(2024, 10, 10), date(2024, 11, 13), date(2024, 12, 11),
       date(2025, 1, 15), date(2025, 2, 12), date(2025, 3, 12), date(2025, 4, 10), date(2025, 5, 13), date(2025, 6, 11),
       date(2025, 7, 15), date(2025, 8, 12), date(2025, 9, 11), date(2025, 10, 24)]


def r_net(entry, stop, exit_px, side):
    return ((exit_px - entry) * side * PT_USD - COMM_RT) / (abs(entry - stop) * PT_USD)


def manage(bars, k0, side, stop, target, flat_ns, skip_target_first=True):
    """Walk 1-min bars from k0 (the fill bar). Stop first; on the fill bar only the stop counts."""
    for k in range(k0, len(bars)):
        ts, o, h, l, c, v = bars[k]
        if ts >= flat_ns:
            return o, k
        if (l <= stop) if side > 0 else (h >= stop):
            return stop, k
        if k == k0 and skip_target_first:
            continue
        if (h >= target) if side > 0 else (l <= target):
            return target, k
    return bars[-1][4], len(bars) - 1


def daily_atr(daily, d, n=14):
    prior = [b for b in daily if datetime.fromtimestamp(b[0] / NS, timezone.utc).date() < d][-(n + 1):]
    if len(prior) < n + 1:
        return None
    return st.mean(max(prior[i][2] - prior[i][3], abs(prior[i][2] - prior[i - 1][4]), abs(prior[i][3] - prior[i - 1][4]))
                   for i in range(1, len(prior)))


def bar_at(nq, nq_i, ts):
    i = bisect.bisect_left(nq_i, ts)
    return nq[i] if i < len(nq) and nq[i][0] == ts else None


# ---------------------------------------------------------------- A: 10am model
def test_10am(d, nq, nq_i, atr):
    bars = R.window(nq, nq_i, R.ct(d, "09:00"), R.ct(d, "15:00"))
    if len(bars) < 300 or bars[0][0] != R.ct(d, "09:00"):
        return []
    O = bars[0][1]
    M, W, SD = 0.10 * atr, 0.02 * atr, max(TICK, round(0.06 * atr / TICK) * TICK)
    hi, lo, side, k_m = O, O, 0, None
    end_setup = R.ct(d, "10:30")
    for k, (ts, o, h, l, c, v) in enumerate(bars):
        if ts >= end_setup:
            return []
        hi, lo = max(hi, h), min(lo, l)
        if hi - O >= M and O - lo <= W:
            side, k_m = -1, k
            break
        if O - lo >= M and hi - O <= W:
            side, k_m = 1, k
            break
        if hi - O > W and O - lo > W:
            return []
    if not side:
        return []
    # confirmation: first 09:00-aligned 5-min candle that closes after the manipulation bar, back through O
    k_conf = None
    for k in range(k_m, len(bars)):
        ts = bars[k][0]
        if ts + MIN > end_setup:
            break
        if (ts + MIN - R.ct(d, "09:00")) % (5 * MIN) == 0:          # this 1-min bar closes a 5-min candle
            c5 = bars[k][4]
            if (c5 < O) if side < 0 else (c5 > O):
                k_conf = k
                break
    if k_conf is None:
        return []
    fill_end = R.ct(d, "11:00")
    for k in range(k_conf + 1, len(bars)):
        ts, o, h, l, c, v = bars[k]
        if ts >= fill_end:
            return []
        if (h >= O + TICK) if side < 0 else (l <= O - TICK):
            stop = O - side * SD
            target = O + side * 5 * SD
            px, _ = manage(bars, k, side, stop, target, R.ct(d, "14:55"))
            return [r_net(O, stop, px, side)]
    return []


# ---------------------------------------------------------------- B: rejection blocks
def levels_for(d, prev, nq, nq_i):
    lv = []
    mid = bar_at(nq, nq_i, R.ct(d - timedelta(days=1), "23:00"))
    if mid:
        lv.append((0, mid[1]))
    o830 = bar_at(nq, nq_i, R.ct(d, "08:30"))
    if o830:
        lv.append((0, o830[1]))
    o900 = bar_at(nq, nq_i, R.ct(d, "09:00"))
    if o900:
        lv.append((R.ct(d, "09:00"), o900[1]))
    rth = R.window(nq, nq_i, R.ct(prev, "08:30"), R.ct(prev, "15:00"))
    if rth:
        lv += [(0, max(b[2] for b in rth)), (0, min(b[3] for b in rth))]
    on = R.window(nq, nq_i, R.ct(prev, "17:00"), R.ct(d, "08:30"))
    if on:
        lv += [(0, max(b[2] for b in on)), (0, min(b[3] for b in on))]
    return lv


def test_rb(d, prev, nq, nq_i, atr, need_level=True):
    b5 = R.resample(R.window(nq, nq_i, R.ct(d, "07:30"), R.ct(d, "15:00")), 5)
    bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    if len(bars) < 300 or len(b5) < 60:
        return []
    bars_i = [b[0] for b in bars]
    lv = levels_for(d, prev, nq, nq_i)
    out, free_at = [], 0
    for i in range(12, len(b5) - 1):
        ts, o, h, l, c, v = b5[i]
        if not (R.ct(d, "08:30") <= ts <= R.ct(d, "14:20")) or ts < free_at or len(out) >= 2:
            continue
        rng = h - l
        if rng <= 0:
            continue
        prior = b5[i - 12:i]
        side = 0
        if h > max(x[2] for x in prior) and c < o and h - max(o, c) >= 0.5 * rng:
            side, wick = -1, (max(o, c), h)
        elif l < min(x[3] for x in prior) and c > o and min(o, c) - l >= 0.5 * rng:
            side, wick = 1, (l, min(o, c))
        if not side:
            continue
        if need_level and not any(t0 <= ts and wick[0] <= px <= wick[1] for t0, px in lv):
            continue
        entry = b5[i + 1][1] + side * TICK
        stop = (h + TICK) if side < 0 else (l - TICK)
        risk = abs(entry - stop)
        if (entry - stop) * side <= 0 or risk < 1.0 or risk > 0.15 * atr:
            continue
        target = entry + side * 3 * risk
        k0 = bisect.bisect_left(bars_i, b5[i + 1][0])
        if k0 >= len(bars):
            continue
        px, k = manage(bars, k0, side, stop, target, R.ct(d, "14:55"), skip_target_first=False)
        out.append(r_net(entry, stop, px, side))
        free_at = bars[k][0] + MIN
    return out


# ---------------------------------------------------------------- claims
def c1_nwog(mondays, nq, nq_i):
    n = filled = half = 0
    for m in mondays:
        fri, sun = m - timedelta(days=3), m - timedelta(days=1)
        pre = R.window(nq, nq_i, R.ct(fri, "15:00"), R.ct(fri, "16:00"))
        wk = R.window(nq, nq_i, R.ct(sun, "17:00"), R.ct(m + timedelta(days=4), "16:00"))
        if not pre or not wk or wk[0][0] > R.ct(sun, "18:00"):
            continue
        fc, so = pre[-1][4], wk[0][1]
        if abs(so - fc) < 1.0:
            continue
        n += 1
        mid = (fc + so) / 2
        if so > fc:
            filled += min(b[3] for b in wk) <= fc
            half += min(b[3] for b in wk) <= mid
        else:
            filled += max(b[2] for b in wk) >= fc
            half += max(b[2] for b in wk) >= mid
    return n, filled, half


def c2_candles(nq, a, b):
    """4-hour candles on the ET 18/22/02/06/10/14 grid between dates a..b."""
    cand = {}
    for ts, o, h, l, c, v in nq:
        dt = datetime.fromtimestamp(ts / NS, CT)
        base = dt - timedelta(hours=17)
        key = (base.date(), base.hour // 4)
        if not (a <= base.date() <= b):
            continue
        x = cand.get(key)
        if x is None:
            cand[key] = [ts, o, h, l, c, 1]
        else:
            x[2], x[3], x[4], x[5] = max(x[2], h), min(x[3], l), c, x[5] + 1
    return [x for _, x in sorted(cand.items()) if x[5] >= 120]


def c2_revisit(c4):
    res = {"nowick": [0, 0], "normal": [0, 0]}
    for i, (ts, o, h, l, c, n) in enumerate(c4):
        fut = c4[i + 1:i + 31]
        if len(fut) < 30:
            continue
        if c > o:                                    # bullish: open-side wick = below
            kind = "nowick" if o - l <= 2 else "normal"
            lvl = l
            hit = min(x[3] for x in fut) <= lvl
        elif c < o:
            kind = "nowick" if h - o <= 2 else "normal"
            lvl = h
            hit = max(x[2] for x in fut) >= lvl
        else:
            continue
        res[kind][0] += 1
        res[kind][1] += hit
    return res


def released(nq, nq_i, d):
    b = bar_at(nq, nq_i, R.ct(d, "07:30"))
    pre = R.window(nq, nq_i, R.ct(d, "07:00"), R.ct(d, "07:30"))
    return b is not None and len(pre) >= 20 and b[5] >= 3 * st.median(x[5] for x in pre)


def c3_move(nq, nq_i, d):
    a = bar_at(nq, nq_i, R.ct(d, "07:30"))
    o = bar_at(nq, nq_i, R.ct(d, "08:30"))
    rth = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    if not a or not o or len(rth) < 300:
        return None
    pre, day = o[1] - a[1], rth[-1][4] - o[1]
    if pre == 0 or day == 0:
        return None
    return (pre > 0) != (day > 0)                    # True = reversed


def c4_other_side(nq, nq_i, d):
    cnd = R.window(nq, nq_i, R.ct(d, "07:30"), R.ct(d, "07:45"))
    rest = R.window(nq, nq_i, R.ct(d, "07:45"), R.ct(d, "15:00"))
    if len(cnd) < 14 or len(rest) < 300:
        return None
    H, L = max(b[2] for b in cnd), min(b[3] for b in cnd)
    for k, b in enumerate(rest):
        up, dn = b[2] > H, b[3] < L
        if up and dn:
            return None                              # both in one bar: order unknown
        if up or dn:
            later = rest[k + 1:]
            return any(x[3] < L for x in later) if up else any(x[2] > H for x in later)
    return None


def main() -> None:
    by_a, by_b, by_b0 = {}, {}, {}
    c1 = [0, 0, 0]
    c2 = {"nowick": [0, 0], "normal": [0, 0]}
    c3 = {"NFP": [], "CPI": [], "other": []}
    c4 = {"news": [], "other": []}
    dd = {"expanded": [], "normal": []}
    l2 = {"expanded": [], "normal": []}
    news_ok = {"NFP": [0, 0], "CPI": [0, 0]}
    for y in YEARS:
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
            daily = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                            for f in Y25.D1_FILES for r in db.DBNStore.from_file(f)})
        R.use_period(y)
        if y != "2025":
            daily = R.load_1d()
        sess = list(R.sessions())
        # C2 on the period's span
        cc = c2_revisit(c2_candles(nq, R.A, R.B))
        for k in c2:
            c2[k][0] += cc[k][0]
            c2[k][1] += cc[k][1]
        # C1
        n, f, hf = c1_nwog([d for d, _, _ in sess if d.weekday() == 0], nq, nq_i)
        c1[0] += n
        c1[1] += f
        c1[2] += hf
        n_s = 0
        for d, prev, _ in sess:
            if len(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
                continue
            atr = daily_atr(daily, d)
            if atr is None:
                continue
            n_s += 1
            k = d.isoformat()
            by_a[k] = test_10am(d, nq, nq_i, atr)
            by_b[k] = test_rb(d, prev, nq, nq_i, atr, True)
            by_b0[k] = test_rb(d, prev, nq, nq_i, atr, False)
            kind = "NFP" if d in NFP else "CPI" if d in CPI else "other"
            if kind != "other":
                ok = released(nq, nq_i, d)
                news_ok[kind][0] += 1
                news_ok[kind][1] += ok
                if not ok:
                    kind = None
            if kind:
                r3 = c3_move(nq, nq_i, d)
                if r3 is not None:
                    c3[kind].append(r3)
                r4 = c4_other_side(nq, nq_i, d)
                if r4 is not None:
                    c4["other" if kind == "other" else "news"].append(r4)
            on = R.window(nq, nq_i, R.ct(prev, "17:00"), R.ct(d, "08:30"))
            rth = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            if on:
                g = "expanded" if (max(b[2] for b in on) - min(b[3] for b in on)) >= atr else "normal"
                dd[g].append((max(b[2] for b in rth) - min(b[3] for b in rth)) / atr)
                cx = R.Ctx(d, prev, nq, nq_i, None, None, daily, None, None, lambda t: None, None)
                l2[g] += [p.r_multiple for p in R.s1_his_band(cx)]
        print(f"{y}: {n_s} sessions", flush=True)

    verdict("A  10am model (manipulate, close back through the 10:00 ET open, limit at it, 1:5)", by_a)
    verdict("B  rejection block + level (sweep, wick >= 50%, close back, 1:3)", by_b)
    verdict("   (rejection block without the level -- not judged)", by_b0)

    print(f"\nC1 new week opening gap filled the same week: {c1[1]}/{c1[0]} = {100 * c1[1] / max(1, c1[0]):.0f}%"
          f"  (half filled {100 * c1[2] / max(1, c1[0]):.0f}%)   he says ~90%")
    for k in ("nowick", "normal"):
        n, h = c2[k]
        print(f"C2 4h candles, {k:<7}: open-side extreme revisited within 5 days {h}/{n} = {100 * h / max(1, n):.0f}%")
    print(f"   news dates confirmed by the 07:30 volume spike: NFP {news_ok['NFP'][1]}/{news_ok['NFP'][0]}, "
          f"CPI {news_ok['CPI'][1]}/{news_ok['CPI'][0]}")
    for k in ("NFP", "CPI", "other"):
        xs = c3[k]
        print(f"C3 {k:<5}: RTH reverses the 07:30->08:30 move {sum(xs)}/{len(xs)} = {100 * sum(xs) / max(1, len(xs)):.0f}%"
              + ("   he says: reverses" if k == "NFP" else "   he says: continues (reverse < 50%)" if k == "CPI" else "   baseline"))
    for k in ("news", "other"):
        xs = c4[k]
        print(f"C4 {k:<5}: after one side of the 07:30 15-min candle is taken, the other side trades the same day "
              f"{sum(xs)}/{len(xs)} = {100 * sum(xs) / max(1, len(xs)):.0f}%")
    for g in ("expanded", "normal"):
        xs = dd[g]
        rs = l2[g]
        print(f"D  overnight {g:<8}: {len(xs):>3} days  RTH range {st.mean(xs):.2f} x ATR (median {st.median(xs):.2f})"
              f"   L2: {len(rs)} trades avg {st.mean(rs) if rs else float('nan'):+.2f}R")


if __name__ == "__main__":
    main()
