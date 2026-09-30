"""FOMC announcement-day drift (151 Trading Strategies, 19.5; Lucca & Moench
2012; Savor & Wilson 2013), tested on the Nasdaq-100.

PRE-REGISTERED (2026-09-30, before any result):
  events   scheduled FOMC decisions (14:00 ET = 13:00 CT), 2018-2026; the 2020
           emergency cuts excluded. With 1-min data a date is kept only if the
           13:00 CT bar's volume >= 3 x the median of 12:30-12:59 (a decision
           really came out then).
  A PRIMARY (prop-friendly, intraday)  MNQ 1-min, 2022-12 .. 2026-09 cache:
           long at the 08:30 CT open (+1 tick), out at the 12:55 open (-1 tick),
           $1.50 round turn; flat BEFORE the announcement. Baseline: the same
           window on every other day.
  B        MNQ 1-min: the 24 h before the decision (13:00 CT day before ->
           12:55 CT), Lucca-Moench's window; same costs; baseline = other days.
  C        US100.cash H1 bars from MT5 (2018-): 13:00 CT day before -> 13:00 CT
           (the bar that opens at the decision); baseline = other days. No costs.
  PASS (A, to trade it): >= 25 events, mean > 0, event-bootstrap 95% CI lower
           bound > 0, mean > 0 in both halves, and above the baseline mean.

  py research_fomc.py
"""
import bisect
import csv
import os
import random
import statistics as st
from datetime import date, datetime, timedelta, timezone

import research_nso as R
from orderflow.core import CT, NS
from research_adam_profiles import load_year

TICK, PT_USD, COMM_RT = 0.25, 2.0, 1.50
H1_CSV = "calibration/us100_h1.csv"
FOMC = [date(2018, 1, 31), date(2018, 3, 21), date(2018, 5, 2), date(2018, 6, 13), date(2018, 8, 1), date(2018, 9, 26),
        date(2018, 11, 8), date(2018, 12, 19), date(2019, 1, 30), date(2019, 3, 20), date(2019, 5, 1), date(2019, 6, 19),
        date(2019, 7, 31), date(2019, 9, 18), date(2019, 10, 30), date(2019, 12, 11), date(2020, 1, 29), date(2020, 4, 29),
        date(2020, 6, 10), date(2020, 7, 29), date(2020, 9, 16), date(2020, 11, 5), date(2020, 12, 16), date(2021, 1, 27),
        date(2021, 3, 17), date(2021, 4, 28), date(2021, 6, 16), date(2021, 7, 28), date(2021, 9, 22), date(2021, 11, 3),
        date(2021, 12, 15), date(2022, 1, 26), date(2022, 3, 16), date(2022, 5, 4), date(2022, 6, 15), date(2022, 7, 27),
        date(2022, 9, 21), date(2022, 11, 2), date(2022, 12, 14), date(2023, 2, 1), date(2023, 3, 22), date(2023, 5, 3),
        date(2023, 6, 14), date(2023, 7, 26), date(2023, 9, 20), date(2023, 11, 1), date(2023, 12, 13), date(2024, 1, 31),
        date(2024, 3, 20), date(2024, 5, 1), date(2024, 6, 12), date(2024, 7, 31), date(2024, 9, 18), date(2024, 11, 7),
        date(2024, 12, 18), date(2025, 1, 29), date(2025, 3, 19), date(2025, 5, 7), date(2025, 6, 18), date(2025, 7, 30),
        date(2025, 9, 17), date(2025, 10, 29), date(2025, 12, 10), date(2026, 1, 28), date(2026, 3, 18), date(2026, 4, 29),
        date(2026, 6, 17), date(2026, 7, 29), date(2026, 9, 16)]
FS = set(FOMC)


def boot(xs):
    random.seed(37)
    b = sorted(st.mean(random.choices(xs, k=len(xs))) for _ in range(4000))
    return b[100], b[-101]


def show(label, ev, base, unit):
    if not ev:
        print(f"  {label}: no events")
        return None
    lo, hi = boot(ev)
    ks = sorted(ev)
    h = len(ev) // 2
    print(f"  {label:<44} {len(ev):>3} events  mean {st.mean(ev):+.3f}{unit}  CI [{lo:+.3f}, {hi:+.3f}]  "
          f"up {100 * sum(x > 0 for x in ev) / len(ev):3.0f}%   other days {st.mean(base):+.3f}{unit} (n={len(base)})")
    return lo


def price_at(nq, nq_i, ts):
    i = bisect.bisect_left(nq_i, ts)
    return nq[i] if i < len(nq) and abs(nq[i][0] - ts) < 60 * NS * 3 else None


def released(nq, nq_i, d):
    b = price_at(nq, nq_i, R.ct(d, "13:00"))
    pre = R.window(nq, nq_i, R.ct(d, "12:30"), R.ct(d, "13:00"))
    return b is not None and b[0] == R.ct(d, "13:00") and len(pre) >= 20 and b[5] >= 3 * st.median(x[5] for x in pre)


def prev_weekday(d):
    p = d - timedelta(days=1)
    while p.weekday() >= 5:
        p -= timedelta(days=1)
    return p


def mnq_tests():
    A_ev, A_base, B_ev, B_base, A_dates = [], [], [], [], []
    confirmed = checked = 0
    seen = set()
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        days = sorted({datetime.fromtimestamp(t / NS, CT).date() for t in nq_i[::60]})
        for d in days:
            if d in seen or d.weekday() >= 5:
                continue
            o = price_at(nq, nq_i, R.ct(d, "08:30"))
            x = price_at(nq, nq_i, R.ct(d, "12:55"))
            p = price_at(nq, nq_i, R.ct(prev_weekday(d), "13:00"))
            if not o or not x or o[0] != R.ct(d, "08:30") or x[0] != R.ct(d, "12:55"):
                continue
            seen.add(d)
            is_f = d in FS
            if is_f:
                checked += 1
                if not released(nq, nq_i, d):
                    continue
                confirmed += 1
            entry, exit_ = o[1] + TICK, x[1] - TICK
            ra = (exit_ - entry) - COMM_RT / PT_USD                # points, net
            (A_ev if is_f else A_base).append(ra)
            if is_f:
                A_dates.append((d, ra))
            if p:
                rb = (x[1] - TICK) - (p[1] + TICK) - COMM_RT / PT_USD
                (B_ev if is_f else B_base).append(rb / p[1] * 100)
    return A_ev, A_base, B_ev, B_base, A_dates, confirmed, checked


def h1_bars():
    if not os.path.exists(H1_CSV):
        import MetaTrader5 as mt5
        mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
        r = mt5.copy_rates_range("US100.cash", mt5.TIMEFRAME_H1, datetime(2018, 1, 1), datetime.now() + timedelta(days=1))
        with open(H1_CSV, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["server_time", "open"])
            for x in r:
                w.writerow([int(x["time"]), x["open"]])
    # FTMO server clock = Chicago + 8 h all year: a CT wall-clock hour H is server hour H + 8
    return {datetime.fromtimestamp(int(r["server_time"]), timezone.utc).replace(tzinfo=None): float(r["open"])
            for r in csv.DictReader(open(H1_CSV))}


def h1_test():
    bars = h1_bars()
    ev, base = [], []
    for k in sorted(bars):
        if k.hour != 21:                          # 21:00 server = 13:00 CT
            continue
        d = k.date()
        if d.weekday() >= 5:
            continue
        pk = datetime.combine(prev_weekday(d), k.time())
        if pk not in bars:
            continue
        r = (bars[k] / bars[pk] - 1) * 100
        (ev if d in FS else base).append((d, r))
    return ev, base


def main() -> None:
    A_ev, A_base, B_ev, B_base, A_dates, conf, chk = mnq_tests()
    print(f"FOMC dates in the 1-min data: {chk}, confirmed by the 13:00 CT volume spike: {conf}\n")
    print("MNQ, net of costs (points = Nasdaq-100 points; $2/pt per MNQ):")
    lo = show("A  08:30 -> 12:55 CT on FOMC day (PRIMARY)", A_ev, A_base, " pts")
    show("B  13:00 CT day before -> 12:55 CT (24 h)", B_ev, B_base, "%")
    ev, base = h1_test()
    print("\nUS100.cash H1, 2018-2026, no costs:")
    show("C  13:00 CT day before -> 13:00 CT", [r for _, r in ev], [r for _, r in base], "%")
    for y in range(2018, 2027):
        yr = [r for d, r in ev if d.year == y]
        if yr:
            print(f"     {y}: {len(yr)} events  mean {st.mean(yr):+.2f}%  up {sum(r > 0 for r in yr)}/{len(yr)}")
    if A_ev:
        A_dates.sort()
        h = len(A_dates) // 2
        m1, m2 = st.mean(r for _, r in A_dates[:h]), st.mean(r for _, r in A_dates[h:])
        ok = len(A_ev) >= 25 and st.mean(A_ev) > 0 and lo > 0 and m1 > 0 and m2 > 0 and st.mean(A_ev) > st.mean(A_base)
        print(f"\nA halves {m1:+.1f} / {m2:+.1f} pts   VERDICT (A):", "PASS" if ok else
              ("INCONCLUSIVE (<25 events)" if len(A_ev) < 25 else "FAIL"))


if __name__ == "__main__":
    main()
