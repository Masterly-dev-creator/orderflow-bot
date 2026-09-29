"""QuantData Net Drift the way QuantData itself recommends using it
(help article "Mastering the Net Drift Tool"): complex trades EXCLUDED,
crosses, convergence/divergence -- on QQQ and SPY, 1-28 Sep 2026.

PRE-REGISTERED (written before calibration/netdrift_minutes.csv existed):
  data     calibration/netdrift_minutes.csv (Cowork export, "Complex Trades
           are Excluded" filter active): date,time_ct,ticker,calls_musd,
           puts_musd,net_musd,price -- one row per minute 08:30-15:00 CT
  outcome  NQ (MT5 US100.cash 1-min) move over the next 60 minutes in the
           signal's direction, from the close of the signal minute
  rules    A level      at 15-min marks 09:00..14:00: s = sign(net)
           B cross      net changes sign and holds the new sign for 5
                        consecutive minutes; signal at the 5th minute,
                        09:00..14:00 only; s = the new sign
           C divergence at 15-min marks 09:00..14:00: s = sign(net(t) -
                        net(t - 30 min))  ("the gap widening / narrowing")
  PASS     (per rule, per ticker) hit rate with session-bootstrap 95% CI
           lower bound > 55%, AND hit rate > 50% in both halves (1-14 Sep,
           15-28 Sep). A rule counts only if it passes on BOTH QQQ and SPY
           (3 rules x 2 tickers tested, hence the stricter 55% bar).
  also     same signals scored on the ticker's own price (the CSV's price
           column), for information only -- no verdict.

  py research_netdrift_minutes.py        (MT5 terminal open)
"""
import csv
import os
import random
import statistics as st
from collections import defaultdict
from datetime import date, datetime

LOG = "calibration/netdrift_minutes.csv"
WIDE = "calibration/netdrift_minutes_wide.csv"   # compact form: date,ticker,v0830..v1500
MT5_PATH = r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe"
MARKS = [f"{h:02d}:{m:02d}" for h in range(9, 15) for m in (0, 15, 30, 45) if f"{h:02d}:{m:02d}" <= "14:00"]


def hm_add(hm: str, mins: int) -> str:
    t = int(hm[:2]) * 60 + int(hm[3:]) + mins
    return f"{t // 60:02d}:{t % 60:02d}"


def sgn(x: float) -> int:
    return 1 if x > 0 else -1 if x < 0 else 0


def signals(series: dict[str, float]) -> dict[str, list[tuple[str, int]]]:
    """series: HH:MM -> net ($M) for one day and ticker."""
    out = {"A level": [], "B cross": [], "C divergence": []}
    for hm in MARKS:
        if hm in series and sgn(series[hm]):
            out["A level"].append((hm, sgn(series[hm])))
        back = hm_add(hm, -30)
        if hm in series and back in series and sgn(series[hm] - series[back]):
            out["C divergence"].append((hm, sgn(series[hm] - series[back])))
    mins = sorted(series)
    prev_sign, run_sign, run = 0, 0, 0
    for hm in mins:
        s = sgn(series[hm])
        if s == 0:
            continue
        if s == run_sign:
            run += 1
        else:
            run_sign, run = s, 1
        if run == 5 and prev_sign and s != prev_sign and "09:00" <= hm <= "14:00":
            out["B cross"].append((hm, s))
        if run >= 5:
            prev_sign = s
    return out


def boot_hit(by_day: dict, seed: int = 11):
    keys = [k for k, v in by_day.items() if v]
    if not keys:
        return float("nan"), float("nan"), float("nan")
    random.seed(seed)
    b = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by_day[k]]) for _ in range(4000))
    return st.mean([x for k in keys for x in by_day[k]]), b[100], b[-101]


def main() -> None:
    data = defaultdict(dict)                         # (ticker, date) -> {hm: (net, price)}
    if os.path.exists(WIDE):                         # compact export: one line per day+ticker, 391 minutes
        rows = []
        with open(WIDE, newline="") as f:
            rd = csv.reader(f)
            head = next(rd)
            cols = [f"{c[1:3]}:{c[3:5]}" for c in head[2:]]
            for r in rd:
                if len(r) < 3:
                    continue
                for hm, v in zip(cols, r[2:]):
                    if v.strip():
                        data[(r[1].strip().upper(), r[0].strip())][hm] = (float(v), None)
                        rows.append(1)
    else:
        rows = list(csv.DictReader(open(LOG, newline="")))
        for r in rows:
            data[(r["ticker"].strip().upper(), r["date"].strip())][r["time_ct"].strip()[:5]] = \
                (float(r["net_musd"]), float(r["price"]) if r.get("price") not in (None, "") else None)
    tickers = sorted({t for t, _ in data})
    days = sorted({d for _, d in data})
    print(f"{len(rows)} rows, tickers {tickers}, {len(days)} days ({days[0]} .. {days[-1]})")

    import MetaTrader5 as mt5  # noqa: N813
    from orderflow.core import CT, NS
    from orderflow.mt5_feed import MT5Bars
    assert mt5.initialize(path=MT5_PATH), mt5.last_error()
    feed = MT5Bars(mt5, "US100.cash")
    nq = {}
    for d in days:
        bars = feed.m1(date.fromisoformat(d), "08:30", "16:30", closed_only=True)
        nq[d] = {datetime.fromtimestamp(b[0] / NS, CT).strftime("%H:%M"): b[4] for b in bars}   # bar close by open time
    mt5.shutdown()

    def nq_move(d, hm, s):
        a, b = nq[d].get(hm_add(hm, -1)), nq[d].get(hm_add(hm, 59))      # close of signal minute, 60 min later
        return None if a is None or b is None else (b - a) * s

    verdicts = defaultdict(dict)
    for tk in tickers:
        print(f"\n=== {tk} (complex trades excluded) ===")
        for rule in ("A level", "B cross", "C divergence"):
            hits, own = defaultdict(list), defaultdict(list)
            for d in days:
                day = data.get((tk, d))
                if not day:
                    continue
                series = {hm: v[0] for hm, v in day.items()}
                for hm, s in signals(series)[rule]:
                    m = nq_move(d, hm, s)
                    if m is not None:
                        hits[d].append(1.0 if m > 0 else 0.0)
                    p0, p1 = day.get(hm, (0, None))[1], day.get(hm_add(hm, 60), (0, None))[1]
                    if p0 and p1:
                        own[d].append(1.0 if (p1 - p0) * s > 0 else 0.0)
            n = sum(len(v) for v in hits.values())
            hr, lo, hi = boot_hit(hits)
            h1 = [x for d, v in hits.items() if d <= "2026-09-14" for x in v]
            h2 = [x for d, v in hits.items() if d >= "2026-09-15" for x in v]
            ok = n > 0 and lo > 0.55 and h1 and h2 and st.mean(h1) > 0.5 and st.mean(h2) > 0.5
            verdicts[rule][tk] = ok
            ownr = [x for v in own.values() for x in v]
            print(f"  {rule:<13} {n:>4} signals  NQ hit {100 * hr:5.1f}%  CI [{100 * lo:.1f}, {100 * hi:.1f}]  "
                  f"halves {100 * st.mean(h1) if h1 else float('nan'):.0f}% / {100 * st.mean(h2) if h2 else float('nan'):.0f}%  "
                  f"{'pass' if ok else 'fail'}   (own price: {100 * st.mean(ownr) if ownr else float('nan'):.0f}%)")
    print("\nVERDICT (must pass on both QQQ and SPY):")
    for rule, v in verdicts.items():
        print(f"  {rule:<13} {'PASS' if v and all(v.values()) and len(v) >= 2 else 'FAIL'}")


if __name__ == "__main__":
    main()
