"""VWAP Wave four setups on FTMO XAUUSD (gold) -- same rules as research_vwap_wave.py.

PRE-REGISTERED (2026-09-30, before any gold result): the identical day_trades()
logic on MT5 XAUUSD 5-min bars (the last ~99,000, about a year; MT5 keeps
100,000). Differences forced by the data: VWAP uses tick volume; exits are
checked on the 5-min bars (stop first); cost = the bar's spread paid on entry
(as `tick`), no commission. Globex VWAP anchored 17:00 CT the day before;
entries on candles closing 09:00-11:00 CT; flat 14:55 CT.
PASS (each setup): >= 30 trades, avg R > 0, session-bootstrap CI lower bound
> 0, avg R > 0 in both halves of the sample.

  py research_vwap_wave_gold.py
"""
import random
import statistics as st
from datetime import timedelta

import research_nso as R
import research_vwap_wave as W
from orderflow.core import CT, NS
from orderflow.mt5_feed import MT5Bars


def load_gold():
    import MetaTrader5 as mt5
    mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
    mt5.symbol_select("XAUUSD", True)
    feed = MT5Bars(mt5, "XAUUSD")
    feed.sync_clock()
    r = mt5.copy_rates_from_pos("XAUUSD", mt5.TIMEFRAME_M5, 0, 99000)
    pt = mt5.symbol_info("XAUUSD").point
    bars = sorted((feed.to_real_ns(int(x["time"])), float(x["open"]), float(x["high"]), float(x["low"]),
                   float(x["close"]), float(x["tick_volume"])) for x in r)
    spread = sorted(int(x["spread"]) * pt for x in r)[len(r) // 2]
    return bars, [b[0] for b in bars], spread


def main() -> None:
    from datetime import datetime
    bars, idx, spread = load_gold()
    days = sorted({datetime.fromtimestamp(b[0] / NS, CT).date() for b in bars})
    days = [d for d in days if d.weekday() < 5]
    spec = dict(tick=spread, pv=1e12, min_bars=150)                   # spread as entry cost, no commission
    print(f"XAUUSD 5-min {days[0]} .. {days[-1]}, median spread {spread:.2f}\n")
    by = {s: {} for s in ("S1", "S2", "S3", "S4", "ALL")}
    for d in days[1:]:
        if len(R.window(bars, idx, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 70:
            continue
        tr = W.day_trades(d, d - timedelta(days=1), bars, idx, spec)
        for s in by:
            by[s][d.isoformat()] = [r for n, r in tr if s == "ALL" or n == s]
    ks = sorted(by["ALL"])
    mid = ks[len(ks) // 2]
    for s, lab in (("S1", "S1 continuation"), ("S2", "S2 fade extreme"), ("S3", "S3 return value"),
                   ("S4", "S4 VWAP bounce"), ("ALL", "all four")):
        rs = [x for v in by[s].values() for x in v]
        if len(rs) < 2:
            print(f"  {lab:<16} {len(rs)} trades")
            continue
        keys = [k for k, v in by[s].items() if v]
        random.seed(37)
        bs = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[s][k]]) for _ in range(4000))
        h1 = [x for k, v in by[s].items() if k < mid for x in v]
        h2 = [x for k, v in by[s].items() if k >= mid for x in v]
        m1, m2 = (st.mean(h1) if h1 else float("nan")), (st.mean(h2) if h2 else float("nan"))
        ok = len(rs) >= 30 and st.mean(rs) > 0 and bs[100] > 0 and m1 > 0 and m2 > 0
        print(f"  {lab:<16} {len(rs):>4} trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  avg {st.mean(rs):+.3f}R  "
              f"CI [{bs[100]:+.2f}, {bs[-101]:+.2f}]  halves {m1:+.2f} / {m2:+.2f}  -> {'PASS' if ok else 'FAIL'}")


if __name__ == "__main__":
    main()
