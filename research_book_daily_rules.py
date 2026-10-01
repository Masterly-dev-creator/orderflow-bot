"""Six daily-bar rules from the 2026-10-01 book batch, on NQ futures 2010-2026.

PRE-REGISTERED (2026-10-01, before any result). NQ.v.0 daily bars (Databento),
costs 1 tick + $0.75/side = 0.29 pt round trip; trades whose holding window
crosses a contract roll (instrument change) are dropped; one position at a time
per rule; daily bars only, so when a bar touches the stop it is filled at the stop.
  R1 Teo mean reversion (Teo pp.83-94): close > SMA200, RSI(10) < 30, IBS <= 0.20
     -> next day buy limit at close - 0.5 x ATR14 (his 2% scaled for an index);
     exit at the next open after a close with RSI(2) > 50, or the open of day 11
  R2 Velez Pristine buy (pp.70-77): SMA20 > SMA40, both higher than 5 days ago;
     the last 3 days each have a lower high AND lower low, >= 2 of them red ->
     next day buy stop 1 tick above the last high (open if it gaps above); stop
     1 tick below the last low; from the 3rd day trail to the prior day's low;
     exit at the close of day 5 at the latest. (Long only.)
  R3 Pryzby inside day at EMAs (pp.219-231): inside day, EMA10 > EMA10 5 days
     ago, close > EMA20, spread of EMA5/10/20 < 1% of price -> next day buy stop
     1 tick above the inside high; stop 1 tick below the inside low; exit on a
     close below EMA10, or day 20.
  R4 Outside day, outside close (Kaufman p.294): high > prior high and low <
     prior low; close > prior high -> buy the close (close < prior low -> sell);
     stop beyond the outside day's other extreme; exit at the close 3 days later.
  R5 Monday reversal (Kaufman pp.400-407): at Monday's close take the opposite of
     Friday-close -> Monday-close; exit at Tuesday's close.
  R6 Lower low, higher close (Kaufman pp.408-410): low < prior low and close >
     prior close -> short at the close, cover at the next close.
  PASS (each): >= 30 trades, avg net > 0, trade-bootstrap 95% CI lower bound > 0,
     profit factor > 1.3, avg > 0 in both halves. Six rules tested together: a
     PASS should be read with that in mind. IBS (already passed) shown for reference.

  Daily bars: Sunday-evening stubs merged into Monday (see load()).

  py research_book_daily_rules.py
"""
import random
import statistics as st
from datetime import datetime, timezone

import databento as db

PATH = "calibration/ohlcv1d_NQ.v.0_2010-06-06_2026-09-30.dbn"
COST = 2 * (0.25 + 0.75 / 20)
TICK = 0.25


def load():
    """Databento GLBX daily bars are UTC calendar days, so each Sunday-evening session is a
    small separate bar. Merge it into the following Monday (Sunday open, combined high/low,
    Monday close) so that 'the previous day' of a Monday is the Friday."""
    rows = sorted({(datetime.fromtimestamp(r.ts_event / 1e9, timezone.utc).date(), r.open / 1e9, r.high / 1e9,
                    r.low / 1e9, r.close / 1e9, r.instrument_id) for r in db.DBNStore.from_file(PATH)})
    out, pend = [], None
    for d, o, h, l, c, inst in rows:
        if d.weekday() == 6:
            pend = (o, h, l, inst)
            continue
        if pend and d.weekday() == 0 and pend[3] == inst:
            o, h, l = pend[0], max(h, pend[1]), min(l, pend[2])
        pend = None
        out.append((d, o, h, l, c, inst))
    return out


def sma(xs, n, i):
    return sum(xs[i - n + 1:i + 1]) / n if i >= n - 1 else None


def ema_series(xs, n):
    a, e, out = 2 / (n + 1), None, []
    for x in xs:
        e = x if e is None else e + a * (x - e)
        out.append(e)
    return out


def rsi_series(c, n):
    out, ag, al = [None] * len(c), None, None
    for i in range(1, len(c)):
        g, l = max(c[i] - c[i - 1], 0), max(c[i - 1] - c[i], 0)
        if i <= n:
            ag = (ag or 0) + g / n
            al = (al or 0) + l / n
            if i == n:
                out[i] = 100 - 100 / (1 + ag / al) if al else 100
            continue
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out[i] = 100 - 100 / (1 + ag / al) if al else 100
    return out


def atr_series(b, n=14):
    tr = [b[0][2] - b[0][3]] + [max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4]))
                                for i in range(1, len(b))]
    return [sum(tr[i - n + 1:i + 1]) / n if i >= n else None for i in range(len(b))]


def trade(b, i_entry, entry, dr, i_exit, exit_px):
    """-> (date, net %, ok) ; ok False if the window crosses a roll."""
    ok = len({b[k][5] for k in range(i_entry, i_exit + 1)}) == 1
    return (b[i_entry][0], ((exit_px - entry) * dr - COST) / entry * 100, ok)


def rules(b):
    o = [x[1] for x in b]; h = [x[2] for x in b]; l = [x[3] for x in b]; c = [x[4] for x in b]
    atr = atr_series(b)
    r10, r2 = rsi_series(c, 10), rsi_series(c, 2)
    e5, e10, e20 = ema_series(c, 5), ema_series(c, 10), ema_series(c, 20)
    out = {k: [] for k in ("R1", "R2", "R3", "R4", "R5", "R6", "IBS")}
    n = len(b)
    # R1 Teo
    i = 200
    while i < n - 2:
        s200 = sma(c, 200, i)
        ibs = (c[i] - l[i]) / (h[i] - l[i]) if h[i] > l[i] else 0.5
        if s200 and c[i] > s200 and r10[i] is not None and r10[i] < 30 and ibs <= 0.2 and atr[i]:
            lim = c[i] - 0.5 * atr[i]
            j = i + 1
            if l[j] <= lim:
                entry = min(o[j], lim)
                k = j
                while k < n - 1 and k - j < 10 and not (r2[k] is not None and r2[k] > 50):
                    k += 1
                if k + 1 < n:
                    out["R1"].append(trade(b, j, entry, 1, k + 1, o[k + 1]))
                    i = k + 1
                    continue
        i += 1
    # R2 Velez Pristine buy
    i = 45
    while i < n - 6:
        s20, s40, s20p, s40p = sma(c, 20, i), sma(c, 40, i), sma(c, 20, i - 5), sma(c, 40, i - 5)
        lower = all(h[i - k] < h[i - k - 1] and l[i - k] < l[i - k - 1] for k in range(3))
        reds = sum(1 for k in range(3) if c[i - k] < o[i - k])
        if s20 > s40 and s20 > s20p and s40 > s40p and lower and reds >= 2:
            trig, j = h[i] + TICK, i + 1
            if h[j] >= trig:
                entry, stop = max(o[j], trig), l[i] - TICK
                k, px = j, None
                while k < n:
                    if l[k] <= stop:
                        px = min(o[k], stop) if k > j else stop
                        break
                    if k - j >= 4:
                        px = c[k]
                        break
                    if k - j >= 1:
                        stop = max(stop, l[k] - TICK)       # trail to the prior day's low from the 3rd day
                    k += 1
                if px is not None:
                    out["R2"].append(trade(b, j, entry, 1, k, px))
                    i = k + 1
                    continue
        i += 1
    # R3 Pryzby inside day at converged EMAs
    i = 25
    while i < n - 2:
        inside = h[i] < h[i - 1] and l[i] > l[i - 1]
        conv = (max(e5[i], e10[i], e20[i]) - min(e5[i], e10[i], e20[i])) / c[i] < 0.01
        if inside and e10[i] > e10[i - 5] and c[i] > e20[i] and conv:
            trig, j = h[i] + TICK, i + 1
            if h[j] >= trig:
                entry, stop = max(o[j], trig), l[i] - TICK
                k, px = j, None
                while k < n:
                    if l[k] <= stop:
                        px = min(o[k], stop) if k > j else stop
                        break
                    if c[k] < e10[k] or k - j >= 19:
                        px = c[k]
                        break
                    k += 1
                if px is not None:
                    out["R3"].append(trade(b, j, entry, 1, k, px))
                    i = k + 1
                    continue
        i += 1
    # R4 outside day, outside close
    i = 1
    while i < n - 4:
        if h[i] > h[i - 1] and l[i] < l[i - 1] and (c[i] > h[i - 1] or c[i] < l[i - 1]):
            dr = 1 if c[i] > h[i - 1] else -1
            stop = l[i] - TICK if dr > 0 else h[i] + TICK
            px, k = None, i + 1
            while k <= i + 3:
                if (l[k] <= stop) if dr > 0 else (h[k] >= stop):
                    px = (min(o[k], stop) if dr > 0 else max(o[k], stop))
                    break
                k += 1
            if px is None:
                k, px = i + 3, c[i + 3]
            out["R4"].append(trade(b, i, c[i], dr, k, px))
            i = k + 1
            continue
        i += 1
    for i in range(1, n - 1):
        # R5 Monday reversal (previous trading day must be the Friday)
        if b[i][0].weekday() == 0 and b[i - 1][0].weekday() == 4 and b[i + 1][0].weekday() == 1:
            dr = -1 if c[i] > c[i - 1] else 1
            out["R5"].append(trade(b, i, c[i], dr, i + 1, c[i + 1]))
        # R6 lower low, higher close -> short one day
        if l[i] < l[i - 1] and c[i] > c[i - 1]:
            out["R6"].append(trade(b, i, c[i], -1, i + 1, c[i + 1]))
    # reference: IBS (already passed)
    i = 1
    while i < n - 1:
        rng = h[i] - l[i]
        if b[i][0].weekday() in (0, 1) and rng > 0 and (c[i] - l[i]) / rng <= 0.1:
            j = i + 1
            while j < n and not c[j] > h[j - 1]:
                j += 1
            if j >= n:
                break
            out["IBS"].append(trade(b, i, c[i], 1, j, c[j]))
            i = j + 1
            continue
        i += 1
    return out


def report(name, tr):
    tr = [t for t in tr if t[2]]
    net = [t[1] for t in tr]
    if len(net) < 2:
        print(f"{name:<4} {len(net)} trades")
        return
    random.seed(37)
    bs = sorted(st.mean(random.choices(net, k=len(net))) for _ in range(4000))
    pf = sum(x for x in net if x > 0) / max(1e-9, -sum(x for x in net if x < 0))
    h = len(net) // 2
    m1, m2 = st.mean(net[:h]), st.mean(net[h:])
    ok = len(net) >= 30 and st.mean(net) > 0 and bs[100] > 0 and pf > 1.3 and m1 > 0 and m2 > 0
    print(f"{name:<4} {len(net):>5} trades  win {100 * sum(x > 0 for x in net) / len(net):3.0f}%  avg {st.mean(net):+.3f}%  "
          f"PF {pf:4.2f}  CI [{bs[100]:+.3f}, {bs[-101]:+.3f}]  halves {m1:+.3f} / {m2:+.3f}  total {sum(net):+6.1f}%  "
          f"-> {'PASS' if ok else 'FAIL'}")


def main() -> None:
    b = load()
    print(f"NQ futures daily {b[0][0]} .. {b[-1][0]}, {len(b)} bars, net of 0.29 pt round trip\n")
    labels = {"R1": "Teo MR", "R2": "Velez Pristine", "R3": "Pryzby inside day", "R4": "outside day/close",
              "R5": "Monday reversal", "R6": "LL + higher close short", "IBS": "IBS (reference)"}
    res = rules(b)
    for k in ("R1", "R2", "R3", "R4", "R5", "R6", "IBS"):
        print(f"[{labels[k]}]")
        report(k, res[k])


if __name__ == "__main__":
    main()
