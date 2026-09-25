"""Calibrate the euro GEX volatility multiplier for M6E sizing -- same
method as calibrate_gex_risk.py (MNQ), so the two are comparable.

Question: does euro-options GEX predict FORWARD 1-min range beyond the
trailing range an ATR stop already uses?
    log(fwd 15-bar range) = a + b*log(trailing 14-bar range) + c*GEX_bn
Ranges are time-of-day normalized; CIs from a session bootstrap; stability
from leave-one-session-out. Also reported: the same model with
log(nearest-expiry ATM IV) instead of GEX, and with both.

Data: 6E.v.0 ohlcv-1m (liquid full-size contract; same price as M6E),
07:00-12:00 CT (London/NY overlap), sessions 2025-09-15..12-05 on 6EZ5;
GEX / IV from the previous trading day's euro options (point-in-time).

  python calibrate_gex_risk_fx.py --cost   # free
  python calibrate_gex_risk_fx.py          # BILLED for uncached days
"""
import argparse
import os
import random
import statistics as st
from datetime import date, datetime, time, timedelta

import numpy as np

from orderflow.core import CT, NS

START, END = date(2025, 9, 15), date(2025, 12, 5)
HOLIDAYS = {date(2025, 11, 27), date(2025, 11, 28)}
WIN = ("07:00", "12:00")
N_BACK, N_FWD = 14, 15
OHLCV = "calibration/ohlcv1m_6E.v.0_2025-09-12_2025-12-06.dbn"


def trading_days():
    d = date(2025, 9, 12)
    while d <= END:
        if d.weekday() < 5 and d not in HOLIDAYS:
            yield d
        d += timedelta(days=1)


def sessions():
    days = list(trading_days())
    for i, d in enumerate(days):
        if d >= START:
            prev = days[i - 1]
            if prev == date(2025, 11, 26) and d == date(2025, 12, 1):
                prev = date(2025, 11, 28)          # half day still has settlements
            yield d, prev


def cost() -> None:
    import databento as db
    from orderflow.options import EUR_OPTION_PARENT_GROUPS
    c = db.Historical()
    tot = 0.0
    days = {p for _, p in sessions()}
    for od in sorted(days):
        end = (od + timedelta(days=1)).isoformat()
        for label, syms in EUR_OPTION_PARENT_GROUPS.items():
            for s in ("definition", "statistics"):
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{od}.dbn"):
                    tot += c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                               symbols=syms, start=od.isoformat(), end=end)
    oh = 0.0 if os.path.exists(OHLCV) else c.metadata.get_cost(
        dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous", symbols=["6E.v.0"],
        start="2025-09-12", end="2025-12-06")
    print(f"{len(days)} options days: ${tot:.2f} uncached + ohlcv ${oh:.2f} = ${tot + oh:.2f}")


def collect():
    import bisect

    import databento as db
    from orderflow.adapters import options_backfill
    from orderflow.gex import TRACKER_PARAMS, GexTracker
    from orderflow.options import EUR_OPTION_PARENT_GROUPS, OptionsEngine
    if not os.path.exists(OHLCV):
        db.Historical().timeseries.get_range(dataset="GLBX.MDP3", schema="ohlcv-1m",
                                             stype_in="continuous", symbols=["6E.v.0"],
                                             start="2025-09-12", end="2025-12-06", path=OHLCV)
    recs = sorted((r.ts_event, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                  for r in db.DBNStore.from_file(OHLCV))
    ts_index = [r[0] for r in recs]
    out = {}
    for d, prev in sessions():
        eng = OptionsEngine()
        options_backfill(eng, prev.isoformat(), groups=EUR_OPTION_PARENT_GROUPS,
                         schemas=("definition", "statistics"))
        tr = GexTracker(eng, "M6EZ5", **TRACKER_PARAMS["M6E"])
        a = int(datetime.combine(d, time.fromisoformat(WIN[0]), tzinfo=CT).timestamp()) * NS
        b = int(datetime.combine(d, time.fromisoformat(WIN[1]), tzinfo=CT).timestamp()) * NS
        i, j = bisect.bisect_left(ts_index, a), bisect.bisect_left(ts_index, b)
        rows = []
        for ts, h, l, c in recs[i:j]:
            ctx = tr.update(ts + 60 * NS, c)
            if ctx is None:
                continue
            rows.append((datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M"), h - l,
                         ctx.total_gex / 1e9, ctx.atm_iv))
        if len(rows) >= 250:
            out[d.isoformat()] = rows
        print(f"{d}: {len(rows)} bars" + ("" if len(rows) >= 250 else " (skipped)"), flush=True)
    return out


def fit(obs, keys, cols):
    d = np.array([o for k in keys for o in obs[k]])
    A = np.column_stack([np.ones(len(d))] + [d[:, c] for c in cols])
    y = d[:, -1]
    b, *_ = np.linalg.lstsq(A, y, rcond=None)
    res = y - A @ b
    return b, 1 - res @ res / ((y - y.mean()) @ (y - y.mean())), len(d)


def main() -> None:
    sess = collect()
    tod: dict[str, list[float]] = {}
    for rows in sess.values():
        for hm, rg, _, _ in rows:
            tod.setdefault(hm, []).append(rg)
    tod_m = {k: st.mean(v) for k, v in tod.items()}
    obs: dict[str, list[tuple]] = {}          # (log trail, gex_bn, log iv, log fwd)
    for s, rows in sess.items():
        rr = [rg / tod_m[hm] if tod_m[hm] else 0 for hm, rg, _, _ in rows]
        for i in range(N_BACK, len(rows) - N_FWD):
            back, fwd = st.mean(rr[i - N_BACK:i]), st.mean(rr[i + 1:i + 1 + N_FWD])
            iv = rows[i][3]
            if back > 0 and fwd > 0 and iv:
                obs.setdefault(s, []).append((np.log(back), rows[i][2], np.log(iv), np.log(fwd)))
    keys = list(obs)
    gex = [x[1] for k in keys for x in obs[k]]
    print(f"\n{len(keys)} sessions, {sum(len(obs[k]) for k in keys)} bars; "
          f"GEX $bn range {min(gex):+.2f}..{max(gex):+.2f} (median {st.median(gex):+.2f})")
    _, r2_0, _ = fit(obs, keys, [0])
    print(f"R2 trailing only {r2_0:.3f}")
    random.seed(17)
    for label, cols, idx in (("GEX", [0, 1], 2), ("IV", [0, 2], 2), ("GEX+IV", [0, 1, 2], 2)):
        b, r2, n = fit(obs, keys, cols)
        boots = sorted(fit(obs, random.choices(keys, k=len(keys)), cols)[0][idx] for _ in range(2000))
        loo = [fit(obs, [k for k in keys if k != s], cols)[0][idx] for s in keys]
        print(f"{label:<7} coefs {np.round(b[1:], 4)}  R2 {r2:.3f}  slope of {'GEX' if label != 'IV' else 'log IV'}"
              f" {b[idx]:+.4f}  CI [{boots[50]:+.4f}, {boots[-51]:+.4f}]  LOO [{min(loo):+.4f}, {max(loo):+.4f}]")
        if label == "GEX":
            c = b[idx]
            print("   implied multiplier exp(c*GEX_bn): " + "  ".join(
                f"${g:+.1f}bn x{np.exp(c * g):.2f}" for g in (-3, -2, -1, 0, 1, 2)))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    cost() if a.cost else main()
