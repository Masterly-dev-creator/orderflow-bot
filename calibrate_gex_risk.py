"""Calibrate the GEX volatility multiplier for orderflow/risk.py. Free:
reads calibration/cal_*.csv.

Question: does GEX predict FORWARD bar range beyond what trailing realized
range (the ATR a stop would use anyway) already says? Per bar, with N_BACK
bars before and N_FWD after inside the session:
    log(forward mean range) = a + b*log(trailing mean range) + c*GEX($bn)
Ranges are time-of-day normalized (a bar's range / mean range at that
minute across sessions), so the open's volatility is not credited to GEX.
c is the multiplier slope: vol_mult = exp(c * GEX_bn). CIs come from a
session bootstrap (bars within a session are not independent).
"""
import csv
import glob
import os
import random
import statistics as st

import numpy as np

N_BACK, N_FWD = 14, 15


def main() -> None:
    sessions = {}
    for f in sorted(glob.glob("calibration/cal_*.csv")):
        with open(f, newline="") as fh:
            sessions[os.path.basename(f)[4:14]] = list(csv.DictReader(fh))
    tod: dict[str, list[float]] = {}
    for rs in sessions.values():
        for r in rs:
            tod.setdefault(r["bar_start_utc"][11:16], []).append(float(r["high"]) - float(r["low"]))
    tod_m = {k: st.mean(v) for k, v in tod.items()}

    obs: dict[str, list[tuple[float, float, float]]] = {}
    for s, rs in sessions.items():
        rr = [(float(r["high"]) - float(r["low"])) / tod_m[r["bar_start_utc"][11:16]] for r in rs]
        for i in range(N_BACK, len(rs) - N_FWD):
            if not rs[i]["gex_total"]:
                continue
            back = st.mean(rr[i - N_BACK:i])
            fwd = st.mean(rr[i + 1:i + 1 + N_FWD])
            if back > 0 and fwd > 0:
                obs.setdefault(s, []).append((np.log(back), float(rs[i]["gex_total"]) / 1e9, np.log(fwd)))

    def fit(keys):
        d = np.array([o for k in keys for o in obs[k]])
        A = np.column_stack([np.ones(len(d)), d[:, 0], d[:, 1]])
        b, *_ = np.linalg.lstsq(A, d[:, 2], rcond=None)
        res = d[:, 2] - A @ b
        return b, 1 - res @ res / ((d[:, 2] - d[:, 2].mean()) @ (d[:, 2] - d[:, 2].mean())), len(d)

    def fit_back_only(keys):
        d = np.array([o for k in keys for o in obs[k]])
        A = np.column_stack([np.ones(len(d)), d[:, 0]])
        b, *_ = np.linalg.lstsq(A, d[:, 2], rcond=None)
        res = d[:, 2] - A @ b
        return 1 - res @ res / ((d[:, 2] - d[:, 2].mean()) @ (d[:, 2] - d[:, 2].mean()))

    keys = list(obs)
    (a, b, c), r2, n = fit(keys)
    r2_back = fit_back_only(keys)
    random.seed(11)
    boots = sorted(fit(random.choices(keys, k=len(keys)))[0][2] for _ in range(2000))
    lo, hi = boots[50], boots[-51]
    print(f"{len(keys)} sessions, {n} bars")
    print(f"log(fwd) = {a:+.3f} + {b:.3f}*log(trailing) + {c:+.3f}*GEX_bn")
    print(f"R2: trailing only {r2_back:.3f}  ->  trailing + GEX {r2:.3f}")
    print(f"GEX slope c = {c:+.3f}  session-bootstrap 95% CI [{lo:+.3f}, {hi:+.3f}]")
    print("implied vol multiplier exp(c*GEX):")
    for g in (-1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5):
        print(f"   GEX ${g:+.1f}bn -> x{np.exp(c * g):.2f}")
    # leave-one-session-out: is c stable?
    loo = [fit([k for k in keys if k != s])[0][2] for s in keys]
    print(f"leave-one-session-out c: min {min(loo):+.3f}  max {max(loo):+.3f}")


if __name__ == "__main__":
    main()
