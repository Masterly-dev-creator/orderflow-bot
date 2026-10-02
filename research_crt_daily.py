"""Daily CRT and Raschke's Turtle Soup -- Villahermosa's claim that CRT / the
Wyckoff Spring works on daily / 4H (not M1-M5), on NQ futures 2010-2026 and FTMO
gold (XAUUSD daily ~2014-2026).

PRE-REGISTERED (2026-10-02, before any result):
  CRT daily   bullish: today's low < yesterday's low and today's close back above
              yesterday's low (sweep + re-entry); buy at today's close; stop 1 tick
              below today's low; target yesterday's high; exit at the close of day
              10 at the latest. Bearish mirror.
  CRT + bias  the same, longs only when close > SMA50 and shorts only when close <
              SMA50 (his "daily bias" rule)
  Turtle Soup (Raschke & Connors 1995) long: today makes a new 20-day low, the prior
              20-day low was set >= 4 days earlier, and today closes back above that
              prior low -> buy at the close; stop 1 tick below today's low; exit at
              the close of day 5 (or stop). Short mirror.
  costs       NQ: 1 tick + $0.75/side; gold: FTMO spread + FTMO swap per night
  data        NQ daily with the Sunday stub merged into Monday; roll-crossing
              trades dropped (NQ)
  PASS (each, per market): >= 30 trades, avg net > 0, trade-bootstrap CI lower
              bound > 0, profit factor > 1.3, both halves > 0

  py research_crt_daily.py
"""
import json
import random
import statistics as st

from research_book_daily_rules import load as load_nq
from research_turtle import DIR, load as load_ftmo


def strategies(b, tick, cost_rt, swap_l=0.0, swap_s=0.0):
    h = [x[2] for x in b]; l = [x[3] for x in b]; c = [x[4] for x in b]
    sma50 = [sum(c[i - 49:i + 1]) / 50 if i >= 49 else None for i in range(len(c))]
    out = {"CRT": [], "CRT+bias": [], "TurtleSoup": []}

    def run(i, dr, stop, target, max_days):
        for k in range(i + 1, min(i + 1 + max_days, len(b))):
            if (l[k] <= stop) if dr > 0 else (h[k] >= stop):
                return k, stop
            if target is not None and ((h[k] >= target) if dr > 0 else (l[k] <= target)):
                return k, target
        k = min(i + max_days, len(b) - 1)
        return k, c[k]

    def add(name, i, dr, stop, target, max_days):
        k, px = run(i, dr, stop, target, max_days)
        if k <= i:
            return
        ok = len({b[j][5] for j in range(i, k + 1)}) == 1 if len(b[0]) > 5 else True
        nights = k - i
        swap = (swap_l if dr > 0 else swap_s) * nights
        out[name].append((b[i][0], ((px - c[i]) * dr + swap - cost_rt) / c[i] * 100, ok))

    for i in range(50, len(b) - 1):
        for dr in (1, -1):
            swept = (l[i] < l[i - 1] and c[i] > l[i - 1]) if dr > 0 else (h[i] > h[i - 1] and c[i] < h[i - 1])
            if swept:
                stop = (l[i] - tick) if dr > 0 else (h[i] + tick)
                target = h[i - 1] if dr > 0 else l[i - 1]
                if (target - c[i]) * dr > 0:
                    add("CRT", i, dr, stop, target, 10)
                    if (c[i] > sma50[i]) if dr > 0 else (c[i] < sma50[i]):
                        add("CRT+bias", i, dr, stop, target, 10)
        if i >= 21:
            lo20, hi20 = min(l[i - 20:i]), max(h[i - 20:i])
            j_lo = max(j for j in range(i - 20, i) if l[j] == lo20)
            j_hi = max(j for j in range(i - 20, i) if h[j] == hi20)
            if l[i] < lo20 and i - j_lo >= 4 and c[i] > lo20:
                add("TurtleSoup", i, 1, l[i] - tick, None, 5)
            if h[i] > hi20 and i - j_hi >= 4 and c[i] < hi20:
                add("TurtleSoup", i, -1, h[i] + tick, None, 5)
    return out


def report(label, tr):
    tr = [t for t in tr if t[2]]
    net = [t[1] for t in tr]
    if len(net) < 2:
        print(f"  {label:<12} {len(net)} trades")
        return
    random.seed(37)
    bs = sorted(st.mean(random.choices(net, k=len(net))) for _ in range(4000))
    pf = sum(x for x in net if x > 0) / max(1e-9, -sum(x for x in net if x < 0))
    hh = len(net) // 2
    m1, m2 = st.mean(net[:hh]), st.mean(net[hh:])
    ok = len(net) >= 30 and st.mean(net) > 0 and bs[100] > 0 and pf > 1.3 and m1 > 0 and m2 > 0
    print(f"  {label:<12} {len(net):>5} trades  win {100 * sum(x > 0 for x in net) / len(net):3.0f}%  avg {st.mean(net):+.3f}%  "
          f"PF {pf:4.2f}  CI [{bs[100]:+.3f}, {bs[-101]:+.3f}]  halves {m1:+.3f} / {m2:+.3f}  -> {'PASS' if ok else 'FAIL'}")


def main() -> None:
    nq = load_nq()
    print(f"NQ futures daily {nq[0][0]} .. {nq[-1][0]} (net of 0.29 pt round trip)")
    for k, v in strategies(nq, 0.25, 2 * (0.25 + 0.75 / 20)).items():
        report(k, v)
    m = json.load(open(f"{DIR}/meta.json"))["XAUUSD"]
    g = [x[:5] for x in load_ftmo("XAUUSD")]
    print(f"\nFTMO gold XAUUSD daily {g[0][0]} .. {g[-1][0]} (net of spread {m['spread'] * m['point']:.2f} + swap)")
    for k, v in strategies(g, m["point"], m["spread"] * m["point"], m["swap_long"] * m["point"], m["swap_short"] * m["point"]).items():
        report(k, v)


if __name__ == "__main__":
    main()
