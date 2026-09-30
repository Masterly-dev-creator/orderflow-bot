"""Chen (2016), "Moving Average Trading Rules for NASDAQ Composite Index"
(Applied Finance Letters 5(2); sample 1972-2015): the MA-100 rule, checked
OUT OF SAMPLE on FTMO US100.cash daily bars (~2017-2026, all after the paper).

PRE-REGISTERED (2026-09-30): signal at each close: close > 100-day SMA of
closes -> long for the next day, else flat (variant: short instead of flat).
Switch at the next open. Costs: FTMO spread per switch; swap on held nights
charged to BOTH the rule and buy-and-hold (so financing is compared fairly),
and also shown without swap (futures-like). The rule "works" out of sample if
its Sharpe beats buy-and-hold with a smaller max drawdown.

  py research_ma100.py
"""
import json
import math
import statistics as st

from research_turtle import DIR, load

b = load("US100.cash")
m = json.load(open(f"{DIR}/meta.json"))["US100.cash"]
pt, spread = m["point"], m["spread"] * m["point"]
sw_long, sw_short = m["swap_long"] * pt, m["swap_short"] * pt


def run(mode, swap):
    rets, pos, switches, held = [], 0, 0, 0
    for i in range(101, len(b)):
        d, o, h, l, c, _ = b[i]
        pc = b[i - 1][4]
        sma = st.mean(x[4] for x in b[i - 101:i - 1])      # SMA known at the previous close
        want = 1 if b[i - 1][4] > sma else (-1 if mode == "ls" else 0)
        if mode == "bh":
            want = 1
        r = 0.0
        if want != pos:
            # switch at today's open: yesterday-close -> open on the old position, open -> close on the new
            r += pos * (o - pc) + want * (c - o) - abs(want - pos) * spread / 2
            switches += 1
        else:
            r += pos * (c - pc)
        pos = want
        if pos and swap:
            r += sw_long if pos > 0 else sw_short
        held += pos != 0
        rets.append(r / pc)
    eq, peak, mdd = 1.0, 1.0, 0.0
    for r in rets:
        eq *= 1 + r
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak)
    yrs = len(rets) / 252
    sr = st.mean(rets) / st.stdev(rets) * math.sqrt(252)
    return eq ** (1 / yrs) - 1, sr, mdd, switches, held / len(rets), yrs


print(f"US100.cash {b[101][0]} .. {b[-1][0]} (after the paper's 1972-2015 sample)\n")
for swap in (True, False):
    print("with FTMO swap on held nights:" if swap else "\nwithout swap (futures-like):")
    for mode, lab in (("bh", "buy and hold"), ("lo", "MA-100 long / flat"), ("ls", "MA-100 long / short")):
        cagr, sr, mdd, sw, inmkt, yrs = run(mode, swap)
        print(f"  {lab:<20} {100 * cagr:+6.1f}%/yr  Sharpe {sr:4.2f}  max DD {100 * mdd:5.1f}%  "
              f"switches {sw:>3}  in market {100 * inmkt:3.0f}%")
