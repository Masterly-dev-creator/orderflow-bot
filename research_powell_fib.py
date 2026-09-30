"""Powell's fib entry ("Powell Trades FIB"), as a rule.

PRE-REGISTERED (2026-09-30, before any of it was computed). His words: the
first leg of a move "oftentimes is gonna get retraced to 0.5 or 0.62 or
0.705"; "I enter at 0.705 and I always put my stop like below the 0.79";
"target this high"; the fib "is better to use on the five minute"; "we sweep
some liquidity, we come into a level, we're gonna have that initial bounce".

  data    cached MNQ.v.0 1-min, sessions of 2023-2026 (as research_powell.py);
          5-min candles for the legs, 1-min bars for fills and exits
  swings  5-min pivot high = high above the 2 candles either side (pivot low =
          mirror), known 2 candles later. Up-leg = the latest pivot low before a
          pivot high, pivot high in 08:30-14:00 CT, size >= 0.10 x daily ATR.
          PRIMARY needs the sweep: the leg's low took out the lowest low of the
          12 candles before it (mirror for down-legs).
  entry   limit at 0.705 of the leg, placed when the pivot is known; skipped if
          price already got there before that; filled when price trades 1 tick
          through it within 60 min, cancelled if the leg's extreme is exceeded first
  exit    stop 1 tick beyond 0.79; target = the leg's extreme; flat 14:55;
          stop first when one bar touches both; the fill bar only counts the stop
  common  one position at a time, 3 trades a day; R net of $1.50 round turn/MNQ
  PASS    >= 30 trades, avg R > 0, session-bootstrap 95% CI lower bound > 0,
          avg R > 0 in at least 3 of the 4 years
  also reported, not judged: every leg (no sweep); stop at the leg's origin (1.0)

  py research_powell_fib.py
"""
import bisect

import databento as db

import research_l2_2025 as Y25
import research_nso as R
from orderflow.core import NS
from research_adam_profiles import Y25_main_period, load_year, verdict
from research_powell import MIN, TICK, YEARS, daily_atr, manage, r_net


def legs(b5, d, atr, need_sweep):
    """(known_ts, side, origin, extreme) for each qualifying leg, in time order."""
    out, piv = [], []                       # piv: (index, kind, price); kind +1 = high, -1 = low
    for j in range(2, len(b5) - 2):
        h, l = b5[j][2], b5[j][3]
        if all(h > b5[j + k][2] for k in (-2, -1, 1, 2)):
            piv.append((j, 1, h))
        if all(l < b5[j + k][3] for k in (-2, -1, 1, 2)):
            piv.append((j, -1, l))
    for n, (j, kind, px) in enumerate(piv):
        if not (R.ct(d, "08:30") <= b5[j][0] <= R.ct(d, "14:00")):
            continue
        prev = [p for p in piv[:n] if p[1] == -kind and p[0] < j]
        if not prev:
            continue
        j0, _, origin = prev[-1]
        size = abs(px - origin)
        if size < 0.10 * atr or j0 < 12:
            continue
        if need_sweep:
            before = b5[j0 - 12:j0]
            if kind == 1 and not origin < min(x[3] for x in before):
                continue
            if kind == -1 and not origin > max(x[2] for x in before):
                continue
        # up-leg (pivot high) -> long on the pullback; down-leg -> short
        out.append((b5[j + 2][0] + 5 * MIN, 1 if kind == 1 else -1, origin, px, b5[j][0]))
    return sorted(out)


def run_day(d, nq, nq_i, atr, need_sweep, stop_at):
    b5 = R.resample(R.window(nq, nq_i, R.ct(d, "07:30"), R.ct(d, "15:00")), 5)
    bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    if len(bars) < 300 or len(b5) < 60:
        return []
    ti = [b[0] for b in bars]
    out, free_at = [], 0
    for known, side, origin, ext, ext_ts in legs(b5, d, atr, need_sweep):
        if known < free_at or len(out) >= 3 or known >= R.ct(d, "14:55"):
            continue
        L = abs(ext - origin)
        E = round((ext - side * 0.705 * L) / TICK) * TICK
        stop = (ext - side * stop_at * L) - side * TICK
        # already retraced to E between the extreme and the moment the pivot is known?
        seen = R.window(nq, nq_i, ext_ts + 5 * MIN, known)
        if any((b[3] <= E) if side > 0 else (b[2] >= E) for b in seen):
            continue
        if abs(E - stop) < 1.0:
            continue
        k = bisect.bisect_left(ti, known)
        filled = None
        while k < len(bars) and bars[k][0] < known + 60 * MIN:
            ts, o, h, l, c, v = bars[k]
            if (h > ext) if side > 0 else (l < ext):
                break                                # extreme exceeded first: cancel
            if (l <= E - TICK) if side > 0 else (h >= E + TICK):
                filled = k
                break
            k += 1
        if filled is None:
            continue
        px, kx = manage(bars, filled, side, stop, ext, R.ct(d, "14:55"))
        out.append(r_net(E, stop, px, side))
        free_at = bars[kx][0] + MIN
    return out


def main() -> None:
    runs = {"PRIMARY sweep leg, 0.705 entry, stop past 0.79, target the extreme": (True, 0.79),
            "   every leg (no sweep), stop past 0.79 -- not judged": (False, 0.79),
            "   sweep leg, stop at the leg origin (1.0) -- not judged": (True, 1.0)}
    by = {k: {} for k in runs}
    for y in YEARS:
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
            daily = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                            for f in Y25.D1_FILES for r in db.DBNStore.from_file(f)})
        R.use_period(y)
        if y != "2025":
            daily = R.load_1d()
        n = 0
        for d, prev, _ in R.sessions():
            atr = daily_atr(daily, d)
            if atr is None or len(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
                continue
            n += 1
            for label, (sweep, stop_at) in runs.items():
                by[label][d.isoformat()] = run_day(d, nq, nq_i, atr, sweep, stop_at)
        print(f"{y}: {n} sessions", flush=True)
    for label in runs:
        verdict(label, by[label])


if __name__ == "__main__":
    main()
