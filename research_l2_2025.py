"""L2 on 2025 -- never evaluated on this year before -- plus the ADX filter.

PRE-REGISTERED (2026-09-29, before running L2 on any 2025 session):
  data     cached MNQ.v.0 1-min 2024-12-01 .. 2025-12-10 (three files merged),
           MNQ daily bars 2023-2026 (for key levels); sessions 2025-01-02 ..
           2025-12-09, holidays and the Mar / Jun / Sep roll weeks excluded
  L2       research_nso.s1_his_band unchanged (= orderflow/l2.py)
  PRIMARY  L2 alone: >= 30 trades, avg R > 0, session-bootstrap 95% CI lower
           bound > 0, avg R > 0 in both halves (Jan-Jun, Jul-Dec)
  FILTER   ADX(14) of completed 5-min bars at the signal < 25 (found on
           2023/2024/2026 on 2026-09-29, thresholds 20-35 all agreed):
           the kept trades must average more than the skipped ones AND be
           positive; with >= 30 kept trades also CI lower bound > 0
Exploratory context: 2025 was used for other ideas (stack triggers, GEX
regimes, Net Drift) but never for L2 or ADX.

  py research_l2_2025.py
"""
import bisect
import random
import statistics as st
from datetime import date, timedelta

import databento as db

import research_nso as R
from orderflow.core import NS

M1_FILES = ["calibration/ohlcv1m_MNQ.v.0_2024-12-01_2025-08-01.dbn",
            "calibration/ohlcv1m_MNQ.v.0_2025-08-01_2025-09-15.dbn",
            "calibration/ohlcv1m_MNQ.v.0_2025-09-15_2025-12-10.dbn"]
D1_FILES = ["calibration/ohlcv1d_MNQ.v.0_2023-01-01_2025-01-01.dbn",
            "calibration/ohlcv1d_MNQ.v.0_2025-01-01_2026-09-25.dbn"]


def weeks(y, m, d):
    return {date(y, m, d) + timedelta(days=k) for k in range(5)}


def adx(b5, n=14):
    out, tr, pdm, mdm = [None], [], [], []
    for i in range(1, len(b5)):
        h, l, pc, ph, pl = b5[i][2], b5[i][3], b5[i - 1][4], b5[i - 1][2], b5[i - 1][3]
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        up, dn = h - ph, pl - l
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
        out.append(None)
    atr, dxs, a = None, [], None
    for i in range(len(tr)):
        if i < n - 1:
            continue
        if atr is None:
            atr, sp, sm = sum(tr[:n]), sum(pdm[:n]), sum(mdm[:n])
        else:
            atr, sp, sm = atr - atr / n + tr[i], sp - sp / n + pdm[i], sm - sm / n + mdm[i]
        p, m = (100 * sp / atr, 100 * sm / atr) if atr else (0, 0)
        dx = 100 * abs(p - m) / (p + m) if p + m else 0
        dxs.append(dx)
        if len(dxs) == n:
            a = sum(dxs) / n
        elif len(dxs) > n:
            a = (a * (n - 1) + dx) / n
        out[i + 1] = a
    return out


def stats(label, by):
    rs = [x for v in by.values() for x in v]
    if not rs:
        print(f"  {label:<30} 0 trades")
        return None
    keys = sorted(k for k, v in by.items() if v)
    random.seed(37)
    b = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    h1 = [x for k in keys if k < "2025-07-01" for x in by[k]]
    h2 = [x for k in keys if k >= "2025-07-01" for x in by[k]]
    m1 = st.mean(h1) if h1 else float("nan")
    m2 = st.mean(h2) if h2 else float("nan")
    print(f"  {label:<30} {len(rs):>3} trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  avg {st.mean(rs):+.3f}R  "
          f"CI [{b[100]:+.2f}, {b[-101]:+.2f}]  halves {m1:+.2f}/{m2:+.2f}  total {sum(rs):+.1f}R")
    return len(rs), st.mean(rs), b[100], m1, m2


def main() -> None:
    R.PERIODS["2025"] = dict(
        A=date(2025, 1, 2), B=date(2025, 12, 9), warm=date(2024, 12, 2),
        holidays={date(2025, 1, 1), date(2025, 1, 9), date(2025, 1, 20), date(2025, 2, 17), date(2025, 4, 18),
                  date(2025, 5, 26), date(2025, 6, 19), date(2025, 7, 3), date(2025, 7, 4), date(2025, 9, 1),
                  date(2025, 11, 27), date(2025, 11, 28)},
        excl=weeks(2025, 3, 10) | weeks(2025, 6, 9) | weeks(2025, 9, 8),
        m1=("2024-12-01", "2025-12-10"), d1=("2023-01-01", "2026-09-25"), gex=False, fut=lambda d: None)
    R.use_period("2025")
    recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                   for f in M1_FILES for r in db.DBNStore.from_file(f)})
    nq, nq_i = recs, [r[0] for r in recs]
    daily = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                    for f in D1_FILES for r in db.DBNStore.from_file(f)})
    b5 = R.resample(nq, 5)
    a5, t5 = adx(b5), [b[0] for b in b5]
    by_all, by_keep, by_skip, n_days = {}, {}, {}, 0
    for d, prev, _ in R.sessions():
        if len(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
            continue
        n_days += 1
        cx = R.Ctx(d, prev, nq, nq_i, None, None, daily, None, None, lambda t: None, None)
        k = d.isoformat()
        for p in R.s1_his_band(cx):
            j = bisect.bisect_right(t5, p.entry_ts - 60 * NS - 5 * 60 * NS)
            A = a5[j - 1] if j else None
            by_all.setdefault(k, []).append(p.r_multiple)
            (by_keep if A is not None and A < 25 else by_skip).setdefault(k, []).append(p.r_multiple)
    print(f"2025: {n_days} sessions (never used for L2 before)\n")
    s = stats("L2 alone (PRIMARY)", by_all)
    k = stats("L2 + ADX < 25 (kept)", by_keep)
    stats("ADX >= 25 (skipped)", by_skip)
    if s:
        n, m, lo, m1, m2 = s
        print("\nPRIMARY:", "PASS" if n >= 30 and m > 0 and lo > 0 and m1 > 0 and m2 > 0 else
              ("INCONCLUSIVE (<30)" if n < 30 else "FAIL"))
    sk = [x for v in by_skip.values() for x in v]
    if k:
        kn, km, klo, *_ = k
        better = not sk or km > st.mean(sk)
        ok = better and km > 0 and (kn < 30 or klo > 0)
        print("FILTER: ", "CONFIRMED" if ok else "NOT CONFIRMED",
              f"(kept {km:+.2f}R vs skipped {st.mean(sk) if sk else float('nan'):+.2f}R)")


if __name__ == "__main__":
    main()
