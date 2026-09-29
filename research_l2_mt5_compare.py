"""L2 on MT5 US100.cash (FTMO, tick volume) vs L2 on CME MNQ (Databento, real
volume), same engine (orderflow/l2.py), same days: every session the MT5
terminal has 1-min history for that is also in the MNQ 2026 test.

Both run through one simple fill model: signal at bar close, fill next bar
open (+1 tick), stop / target (stop first if a bar touches both), flat
14:55 CT, one position at a time. R is gross (no costs), same for both.
Question: does the MT5 feed fire on the same days / times / sides as the
tested futures version, and with a similar result?

  py research_l2_mt5_compare.py         (MT5 terminal open)
"""
from datetime import date, datetime, timedelta, timezone

import MetaTrader5 as mt5

import research_nso as R
from orderflow.core import CT, NS
from orderflow.l2 import L2Engine, Levels, previous_week
from orderflow.mt5_feed import MT5Bars

MT5_PATH = r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe"


def simulate(bars, levels, tick):
    eng, pos, pending, out = L2Engine(levels, tick=tick), None, None, []
    for b in bars:
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if pending is not None:
            s = pending
            entry = o + s.direction * tick
            if (s.target - entry) * s.direction > 0 and (entry - s.stop) * s.direction > 0:
                pos = (s, entry, ts)
                eng.filled()
            pending = None
        if pos is not None:
            s, entry, t0 = pos
            risk = abs(entry - s.stop)
            if hm >= "14:55":
                out.append((t0, s.direction, (o - entry) * s.direction / risk, "flat"))
                pos = None
            elif (l <= s.stop) if s.direction > 0 else (h >= s.stop):
                out.append((t0, s.direction, -1.0, "stop"))
                pos = None
            elif (h >= s.target) if s.direction > 0 else (l <= s.target):
                out.append((t0, s.direction, abs(s.target - entry) / risk, "target"))
                pos = None
        if hm >= "14:55":
            break
        sig = eng.on_bar(b, flat=pos is None)
        if sig:
            pending = sig
    return out


def mt5_levels(feed, d, days):
    i = days.index(d)
    prev = days[i - 1] if i > 0 else None
    if prev is None:
        return None
    week = [b for dd in previous_week(d) for b in feed.m1(dd)]
    return Levels.build(d, feed.daily_before(d), feed.m1(prev), week)


def main() -> None:
    assert mt5.initialize(path=MT5_PATH), mt5.last_error()
    feed = MT5Bars(mt5, "US100.cash")
    days = feed.trading_days(date(2026, 6, 10), date(2026, 9, 25))
    R.use_period("2026")
    nq, nq_i = R.load_1m("MNQ")
    daily = R.load_1d()
    fut_days = {d: prev for d, prev, _ in R.sessions()}
    rows = []
    for d in days:
        if d not in fut_days or d < date(2026, 6, 17):
            continue
        cfd = feed.m1(d)
        lv = mt5_levels(feed, d, days)
        if len(cfd) < 300 or lv is None:
            continue
        fut = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
        if len(fut) < 300:
            continue
        prev = fut_days[d]
        ds = [x for x in daily if datetime.fromtimestamp(x[0] / NS, timezone.utc).date() < d]
        wk = [b for dd in previous_week(d) for b in R.window(nq, nq_i, R.ct(dd, "08:30"), R.ct(dd, "15:00"))]
        flv = Levels.build(d, ds, R.window(nq, nq_i, R.ct(prev, "08:30"), R.ct(prev, "15:00")), wk)
        rows.append((d, simulate(cfd, lv, 0.01), simulate(fut, flv, 0.25)))
    mt5.shutdown()

    t = lambda ns: datetime.fromtimestamp(ns / NS, CT).strftime("%H:%M")
    fmt = lambda tr: ", ".join(f"{'S' if x[1] < 0 else 'L'} {t(x[0])} {x[2]:+.2f}R" for x in tr) or "-"
    print(f"{len(rows)} sessions compared ({rows[0][0]} .. {rows[-1][0]})\n")
    print(f"{'day':<11} {'MT5 US100.cash':<34} {'CME MNQ (tested)'}")
    for d, a, b in rows:
        if a or b:
            print(f"{d}  {fmt(a):<34} {fmt(b)}")
    A = [x for _, a, _ in rows for x in a]
    B = [x for _, _, b in rows for x in b]
    both = sum(1 for _, a, b in rows for x in a
               if any(y[1] == x[1] and abs(y[0] - x[0]) <= 15 * 60 * NS for y in b))
    avg = lambda xs: sum(x[2] for x in xs) / len(xs) if xs else float("nan")
    print(f"\nMT5: {len(A)} trades, avg {avg(A):+.2f}R, total {sum(x[2] for x in A):+.1f}R")
    print(f"MNQ: {len(B)} trades, avg {avg(B):+.2f}R, total {sum(x[2] for x in B):+.1f}R")
    print(f"MT5 trades matching an MNQ trade (same side, within 15 min): {both} of {len(A)}")


if __name__ == "__main__":
    main()
