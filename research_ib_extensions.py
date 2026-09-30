"""Chris Drysdale's initial-balance extension fade ("Day Trading Futures Markets
Using Initial Balance"), mechanical core.

PRE-REGISTERED (2026-10-01, before any result):
  data    MNQ.v.0 / MES.v.0 1-min, research_nso sessions 2023-2026
  IB      08:30-09:30 CT (first RTH hour) high / low; range X = IBH - IBL
  levels  above: IBH + 0.5X ("50%"), IBH + 1X ("2x"), IBH + 2X ("3x"); mirror below
  setup   after 09:30, a 5-min candle (08:30-aligned) whose HIGH reaches an
          upper level and CLOSES back below it (rejection) -> short at the next
          open; each level trades at most once a day. Mirror for longs below.
  exits   stop = that candle's high + 10% of X; target = IBH (back inside, his
          "outside to inside"); flat 14:55 CT; stop first if both touched
  window  signal candles closing 09:35-13:00 CT; one position at a time; 3 a day
  costs   1 tick slippage + $0.75/side (MNQ $2/pt, MES $5/pt)
  PASS    per market: >= 30 trades, avg R > 0, session-bootstrap 95% CI lower
          bound > 0, avg R > 0 in >= 3 of the 4 years

  py research_ib_extensions.py
"""
import random
import statistics as st

import research_nso as R
from orderflow.core import NS
from research_adam_profiles import Y25_main_period
from research_vwap_wave import SPEC, load

MIN = 60 * NS


def day(d, nq, nq_i, spec):
    bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
    if len(bars) < 300 or bars[0][0] != R.ct(d, "08:30"):
        return []
    ib = [b for b in bars if b[0] < R.ct(d, "09:30")]
    ibh, ibl = max(b[2] for b in ib), min(b[3] for b in ib)
    X = ibh - ibl
    if X <= 0:
        return []
    ups = [ibh + k * X for k in (0.5, 1.0, 2.0)]
    dns = [ibl - k * X for k in (0.5, 1.0, 2.0)]
    used = set()
    b5 = R.resample(bars, 5)
    tick, comm = spec["tick"], 1.5 / spec["pv"]
    out, busy = [], 0
    for q, (t, o, h, l, c, v) in enumerate(b5[:-1]):
        close_ts = t + 5 * MIN
        if not (R.ct(d, "09:35") <= close_ts <= R.ct(d, "13:00")) or close_ts < busy or len(out) >= 3:
            continue
        sig = None
        for i, lv in enumerate(ups):
            if ("u", i) not in used and h >= lv and c < lv:
                sig, key = (-1, h + 0.1 * X, ibh), ("u", i)
        for i, lv in enumerate(dns):
            if sig is None and ("d", i) not in used and l <= lv and c > lv:
                sig, key = (1, l - 0.1 * X, ibl), ("d", i)
        if sig is None:
            continue
        used.add(key)
        dr, stop, target = sig
        nxt = b5[q + 1]
        entry = nxt[1] + dr * tick
        risk = (entry - stop) * dr
        if risk < 4 * tick or (target - entry) * dr <= 0:
            continue
        exit_px, ex_ts = bars[-1][4], bars[-1][0]
        for b in bars:
            if b[0] < nxt[0]:
                continue
            if b[0] >= R.ct(d, "14:55"):
                exit_px, ex_ts = b[1], b[0]
                break
            if (b[3] <= stop) if dr > 0 else (b[2] >= stop):
                exit_px, ex_ts = stop, b[0]
                break
            if (b[2] >= target) if dr > 0 else (b[3] <= target):
                exit_px, ex_ts = target, b[0]
                break
        out.append(((exit_px - entry) * dr - comm) / risk)
        busy = ex_ts + MIN
    return out


def main() -> None:
    for mkt in ("MNQ", "MES"):
        by = {}
        for y in ("2023", "2024", "2025", "2026"):
            nq, nq_i = load(mkt, y)
            if y == "2025":
                Y25_main_period()
            R.use_period(y)
            for d, _, _ in R.sessions():
                by[d.isoformat()] = day(d, nq, nq_i, SPEC[mkt])
        rs = [x for v in by.values() for x in v]
        keys = [k for k, v in by.items() if v]
        random.seed(37)
        bs = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
        yrs = [st.mean([x for k, v in by.items() if k.startswith(y) for x in v] or [float("nan")])
               for y in ("2023", "2024", "2025", "2026")]
        ok = len(rs) >= 30 and st.mean(rs) > 0 and bs[100] > 0 and sum(x > 0 for x in yrs) >= 3
        print(f"{mkt}: {len(rs)} trades  win {100 * sum(r > 0 for r in rs) / len(rs):.0f}%  avg {st.mean(rs):+.3f}R  "
              f"CI [{bs[100]:+.2f}, {bs[-101]:+.2f}]  years " + " / ".join(f"{x:+.2f}" for x in yrs) +
              f"  -> {'PASS' if ok else 'FAIL'}")


if __name__ == "__main__":
    main()
