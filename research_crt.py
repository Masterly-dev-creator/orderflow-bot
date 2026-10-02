"""Candle Range Theory (CRT) 1-hour model ("The EASIEST CRT Strategy -- 1H & 15M
CRT Step by Step"; claim: someone coded it, ~50% win at ~4:1), on MNQ 1-min.

PRE-REGISTERED (2026-10-02, before any result):
  range    the 1-hour candle: 07:00-07:59 CT (his 8am ET candle) -> CRH / CRL
  window   08:00-09:00 CT (his 9-10am ET); neutral bias (he trades either side
           when the session profile is neutral -- the simplest version)
  sweep    first 1-min bar in the window trading below CRL (long setup) or above
           CRH (short setup); the first side swept sets the direction, one setup a day
  entry    inverse FVG: after the sweep, a bearish 3-bar FVG (bar[k-2].low >
           bar[k].high) formed at/after the sweep, then a 1-min CLOSE above its top
           (bar[k-2].low) -> long at the next open +1 tick (mirror for shorts);
           must happen before 09:00 CT, and price must still be inside the range
  stop     1 tick beyond the extreme of the sweep (swing point)
  manage   stop to breakeven once price reaches the range midpoint
  target   the opposite side of the range (CRH for longs); flat 14:55 CT
  costs    1 tick slippage + $0.75/side; stop first when one bar touches both
  variants (not judged): the 01:00 and 02:00 CT candles (his 2am / 3am ET),
           window = the next hour
  PASS     >= 30 trades, avg R > 0, session-bootstrap CI lower bound > 0,
           avg R > 0 in >= 3 of 4 years

  py research_crt.py
"""
import random
import statistics as st

import research_nso as R
from orderflow.core import NS
from research_adam_profiles import Y25_main_period, load_year

TICK, COMM = 0.25, 1.5 / 2.0
MIN = 60 * NS


def day(d, nq, nq_i, h0):
    hh = f"{h0:02d}:00"
    rng = R.window(nq, nq_i, R.ct(d, hh), R.ct(d, hh) + 60 * MIN)
    win = R.window(nq, nq_i, R.ct(d, hh) + 60 * MIN, R.ct(d, hh) + 120 * MIN)
    rest = R.window(nq, nq_i, R.ct(d, hh) + 60 * MIN, R.ct(d, "14:55"))
    if len(rng) < 50 or len(win) < 50:
        return None
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    mid = (hi + lo) / 2
    side, k_sw = 0, None
    for k, b in enumerate(win):
        if b[3] < lo:
            side, k_sw = 1, k
            break
        if b[2] > hi:
            side, k_sw = -1, k
            break
    if not side:
        return None
    ext = win[k_sw][3] if side > 0 else win[k_sw][2]
    fvg = None
    for k in range(k_sw, len(win) - 1):
        b = win[k]
        ext = min(ext, b[3]) if side > 0 else max(ext, b[2])
        if k >= 2:
            if side > 0 and win[k - 2][3] > b[2]:
                fvg = win[k - 2][3]                     # top of the newest bearish FVG
            if side < 0 and win[k - 2][2] < b[3]:
                fvg = win[k - 2][2]                     # bottom of the newest bullish FVG
        if fvg is not None and ((b[4] > fvg) if side > 0 else (b[4] < fvg)) and lo < b[4] < hi:
            entry = win[k + 1][1] + side * TICK
            stop = ext - side * TICK
            target = hi if side > 0 else lo
            risk = (entry - stop) * side
            if risk < 4 * TICK or (target - entry) * side <= 0:
                return None
            j0 = next(j for j, x in enumerate(rest) if x[0] >= win[k + 1][0])
            be = False
            px = rest[-1][4]
            for x in rest[j0:]:
                if (x[3] <= stop) if side > 0 else (x[2] >= stop):
                    px = stop
                    break
                if (x[2] >= target) if side > 0 else (x[3] <= target):
                    px = target
                    break
                if not be and ((x[2] >= mid) if side > 0 else (x[3] <= mid)):
                    stop, be = entry, True
            else:
                px = rest[-1][4]
            return ((px - entry) * side - COMM) / risk
    return None


def main() -> None:
    for h0, lab in ((7, "PRIMARY 8am ET candle (07:00 CT)"), (1, "2am ET candle (01:00 CT)"), (2, "3am ET candle (02:00 CT)")):
        by = {}
        for y in ("2023", "2024", "2025", "2026"):
            nq, nq_i = load_year(y)
            if y == "2025":
                Y25_main_period()
            R.use_period(y)
            for d, _, _ in R.sessions():
                r = day(d, nq, nq_i, h0)
                by[d.isoformat()] = [] if r is None else [r]
        rs = [x for v in by.values() for x in v]
        keys = [k for k, v in by.items() if v]
        random.seed(37)
        bs = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
        yrs = [st.mean([x for k, v in by.items() if k.startswith(y) for x in v] or [float("nan")]) for y in ("2023", "2024", "2025", "2026")]
        ok = len(rs) >= 30 and st.mean(rs) > 0 and bs[100] > 0 and sum(x > 0 for x in yrs) >= 3
        wins = [r for r in rs if r > 0.05]
        print(f"{lab}: {len(rs)} trades  win {100 * len(wins) / len(rs):.0f}%  avg win {st.mean(wins) if wins else 0:+.2f}R  "
              f"avg {st.mean(rs):+.3f}R  CI [{bs[100]:+.2f}, {bs[-101]:+.2f}]  years " + " / ".join(f"{x:+.2f}" for x in yrs)
              + (f"  -> {'PASS' if ok else 'FAIL'}" if h0 == 7 else "  (variant)"))


if __name__ == "__main__" and "--variants" not in __import__("sys").argv:
    main()


# ---------------------------------------------------------------- one-shot variants (added 2026-10-02)
# PRE-REGISTERED before running, each tested once, nothing tuned afterwards:
#  V1 RSI divergence (Reddit comment): the PRIMARY model, but the sweep must show RSI(14, 1-min
#     closes) divergence -- long: RSI at the sweep's lowest bar > RSI at the bar that set CRL
#     (price lower low, RSI higher low); short mirror.
#  V2 inside-bar protocol (CRT thread): CRT = the 06:00 CT hourly candle; the 07:00 CT hourly
#     candle must be INSIDE it; then the PRIMARY entry logic in 08:00-09:00 CT on that range.
#  V3 50% first target (CRT thread): the PRIMARY model with the target at the range midpoint
#     (no breakeven step).
def rsi14(closes):
    out, ag, al = [None] * len(closes), 0.0, 0.0
    for i in range(1, len(closes)):
        g, l = max(closes[i] - closes[i - 1], 0), max(closes[i - 1] - closes[i], 0)
        if i <= 14:
            ag, al = ag + g / 14, al + l / 14
        else:
            ag, al = (ag * 13 + g) / 14, (al * 13 + l) / 14
        if i >= 14:
            out[i] = 100 - 100 / (1 + ag / al) if al else 100
    return out


def day_v(d, nq, nq_i, variant):
    if variant == "V2":
        c6 = R.window(nq, nq_i, R.ct(d, "06:00"), R.ct(d, "07:00"))
        c7 = R.window(nq, nq_i, R.ct(d, "07:00"), R.ct(d, "08:00"))
        if len(c6) < 50 or len(c7) < 50:
            return None
        rng = c6
        if not (max(b[2] for b in c7) < max(b[2] for b in c6) and min(b[3] for b in c7) > min(b[3] for b in c6)):
            return None
    else:
        rng = R.window(nq, nq_i, R.ct(d, "07:00"), R.ct(d, "08:00"))
    win = R.window(nq, nq_i, R.ct(d, "08:00"), R.ct(d, "09:00"))
    rest = R.window(nq, nq_i, R.ct(d, "08:00"), R.ct(d, "14:55"))
    if len(rng) < 50 or len(win) < 50:
        return None
    hi, lo = max(b[2] for b in rng), min(b[3] for b in rng)
    mid = (hi + lo) / 2
    seq = R.window(nq, nq_i, R.ct(d, "06:00"), R.ct(d, "09:00"))
    rs = rsi14([b[4] for b in seq])
    pos = {b[0]: i for i, b in enumerate(seq)}
    side, k_sw = 0, None
    for k, b in enumerate(win):
        if b[3] < lo:
            side, k_sw = 1, k
            break
        if b[2] > hi:
            side, k_sw = -1, k
            break
    if not side:
        return None
    ext_bar = win[k_sw]
    fvg = None
    for k in range(k_sw, len(win) - 1):
        b = win[k]
        if (b[3] < ext_bar[3]) if side > 0 else (b[2] > ext_bar[2]):
            ext_bar = b
        ext = ext_bar[3] if side > 0 else ext_bar[2]
        if k >= 2:
            if side > 0 and win[k - 2][3] > b[2]:
                fvg = win[k - 2][3]
            if side < 0 and win[k - 2][2] < b[3]:
                fvg = win[k - 2][2]
        if fvg is not None and ((b[4] > fvg) if side > 0 else (b[4] < fvg)) and lo < b[4] < hi:
            if variant == "V1":
                rb = min(rng, key=lambda x: x[3]) if side > 0 else max(rng, key=lambda x: x[2])
                r_ext, r_rng = rs[pos[ext_bar[0]]], rs[pos[rb[0]]]
                if r_ext is None or r_rng is None or not ((r_ext > r_rng) if side > 0 else (r_ext < r_rng)):
                    return None
            entry = win[k + 1][1] + side * TICK
            stop = ext - side * TICK
            target = mid if variant == "V3" else (hi if side > 0 else lo)
            risk = (entry - stop) * side
            if risk < 4 * TICK or (target - entry) * side <= 0:
                return None
            j0 = next(j for j, x in enumerate(rest) if x[0] >= win[k + 1][0])
            be, px = False, rest[-1][4]
            for x in rest[j0:]:
                if (x[3] <= stop) if side > 0 else (x[2] >= stop):
                    px = stop
                    break
                if (x[2] >= target) if side > 0 else (x[3] <= target):
                    px = target
                    break
                if variant != "V3" and not be and ((x[2] >= mid) if side > 0 else (x[3] <= mid)):
                    stop, be = entry, True
            return ((px - entry) * side - COMM) / risk
    return None


def variants():
    for v, lab in (("V1", "V1 + RSI divergence"), ("V2", "V2 inside-bar protocol"), ("V3", "V3 target = 50% of range")):
        by = {}
        for y in ("2023", "2024", "2025", "2026"):
            nq, nq_i = load_year(y)
            if y == "2025":
                Y25_main_period()
            R.use_period(y)
            for d, _, _ in R.sessions():
                r = day_v(d, nq, nq_i, v)
                by[d.isoformat()] = [] if r is None else [r]
        rs = [x for vv in by.values() for x in vv]
        if len(rs) < 2:
            print(f"{lab}: {len(rs)} trades")
            continue
        keys = [k for k, vv in by.items() if vv]
        random.seed(37)
        bs = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
        yrs = [st.mean([x for k, vv in by.items() if k.startswith(y) for x in vv] or [float("nan")]) for y in ("2023", "2024", "2025", "2026")]
        ok = len(rs) >= 30 and st.mean(rs) > 0 and bs[100] > 0 and sum(x > 0 for x in yrs) >= 3
        print(f"{lab}: {len(rs)} trades  win {100 * sum(r > 0.05 for r in rs) / len(rs):.0f}%  avg {st.mean(rs):+.3f}R  "
              f"CI [{bs[100]:+.2f}, {bs[-101]:+.2f}]  years " + " / ".join(f"{x:+.2f}" for x in yrs) + f"  -> {'PASS' if ok else 'FAIL'}")


if __name__ == "__main__" and "--variants" in __import__("sys").argv:
    variants()
