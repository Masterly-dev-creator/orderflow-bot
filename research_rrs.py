"""r/RealDayTrading "Real Relative Strength" (RRS, HSeldon / 1OSI) vs the S&P 500.

RRS over the last 12 five-minute bars (1 hour):
  power index PI = dP_market / ATR50H_market
  RRS            = (dP_stock - PI x ATR50H_stock) / ATR50H_stock
  ATR50H         = average true range of the last 50 RTH hourly bars (before today)

PRE-REGISTERED (2026-10-02, before any result):
  universe  every FTMO US stock CFD in MT5 "Equities I" with 5-min data (no picking);
            market = MES S&P 500 futures (US500.cash 5-min history starts 2025)
  days      research_nso sessions 2023, 2024, 2025, 2026 with data for >= 20 stocks
  signal    at the 09:30 CT bar close (first hour of RTH), RRS of each stock over
            08:30-09:30 CT
  A (PASS)  long the 3 highest RRS, short the 3 lowest, equal weight, entry at the
            09:30 CT price, exit at the 14:55 CT price (intraday, no overnight)
  B         "market first": if PI > 0 long the top 3 only, if PI < 0 short the bottom
            3 only (unhedged)
  C         the 3 highest RRS minus the S&P (does strength persist vs the market?)
  costs     each stock's FTMO spread paid once per round trip (as a % of price)
  PASS (A): daily Sharpe > 0, day-bootstrap 95% CI lower bound > 0, both halves > 0

  py research_rrs.py
"""
import math
import random
import statistics as st
from datetime import datetime

import research_nso as R
from orderflow.core import CT, NS
from orderflow.mt5_feed import MT5Bars
from research_adam_profiles import Y25_main_period
from research_vwap_wave import load as load_mkt

STOCKS = ["AAPL", "AMZN", "BABA", "BAC", "GOOG", "MSFT", "NFLX", "NVDA", "PFE", "RACE", "T", "TSLA", "V", "WMT",
          "ZM", "META", "GE", "BA", "RTX", "LMT", "PLTR", "AMD", "INTC", "QCOM", "AVGO", "CSCO", "JNJ", "MCD", "SBUX",
          "KO", "MSTR", "GME", "NKE", "CVX", "FDX", "JPM", "DIS", "GM", "IBM", "ARM", "SNOW", "ASML", "AZN", "BRK.B", "XOM"]
MIN = 60 * NS


def load_stocks():
    import MetaTrader5 as mt5
    mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
    out, spread = {}, {}
    for s in STOCKS:
        if not mt5.symbol_select(s, True):
            continue
        f = MT5Bars(mt5, s)
        f.sync_clock()
        r = mt5.copy_rates_from_pos(s, mt5.TIMEFRAME_M5, 0, 99000)
        i = mt5.symbol_info(s)
        if r is None or len(r) < 1000 or i is None:
            continue
        out[s] = sorted((f.to_real_ns(int(x["time"])), float(x["open"]), float(x["high"]), float(x["low"]),
                         float(x["close"])) for x in r)
        spread[s] = i.spread * i.point
    return out, spread


def by_day(bars):
    """{date: list of 5-min RTH bars 08:30-15:00 CT}"""
    d = {}
    for b in bars:
        t = datetime.fromtimestamp(b[0] / NS, CT)
        hm = t.strftime("%H:%M")
        if "08:30" <= hm < "15:00":
            d.setdefault(t.date(), []).append(b)
    return d


def hourly_tr(day_bars, prev_close):
    """True ranges of the RTH hourly bars of one day (08:30, 09:30, ... CT)."""
    out, pc = [], prev_close
    for k in range(0, len(day_bars), 12):
        seg = day_bars[k:k + 12]
        if not seg:
            break
        h, l = max(x[2] for x in seg), min(x[3] for x in seg)
        out.append(max(h - l, abs(h - pc), abs(l - pc)) if pc else h - l)
        pc = seg[-1][4]
    return out


def price_at(day_bars, hm):
    for b in day_bars:
        if datetime.fromtimestamp(b[0] / NS, CT).strftime("%H:%M") == hm:
            return b
    return None


def main() -> None:
    stocks, spread = load_stocks()
    sd = {s: by_day(b) for s, b in stocks.items()}
    mkt = {}
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_mkt("MES", y)
        if y == "2025":
            Y25_main_period()
        R.use_period(y)
        b5 = R.resample([b for b in nq], 5)
        dd = by_day([(b[0], b[1], b[2], b[3], b[4]) for b in b5])
        for d, _, _ in R.sessions():
            if d in dd:
                mkt[d] = dd[d]
    print(f"{len(sd)} stocks loaded; market days {len(mkt)}")
    hist = {s: [] for s in list(sd) + ["MKT"]}          # rolling hourly TRs
    last_close = {}
    resA, resB, resC = {}, {}, {}
    all_days = sorted(set().union(*[set(v) for v in sd.values()]) | set(mkt))
    for d in all_days:
        series = {s: sd[s].get(d) for s in sd}
        series["MKT"] = mkt.get(d)
        rrs, rets = {}, {}
        m = series["MKT"]
        if m and len(hist["MKT"]) >= 50 and len(m) >= 70:
            m0, m1, mx = price_at(m, "08:35"), price_at(m, "09:25"), price_at(m, "14:50")
            if m0 and m1 and mx:
                pi = (m1[4] - m0[1]) / st.mean(hist["MKT"][-50:])
                for s in sd:
                    b = series[s]
                    if not b or len(b) < 70 or len(hist[s]) < 50:
                        continue
                    s0, s1, sx = price_at(b, "08:35"), price_at(b, "09:25"), price_at(b, "14:50")
                    if not (s0 and s1 and sx):
                        continue
                    atr = st.mean(hist[s][-50:])
                    if atr <= 0:
                        continue
                    rrs[s] = ((s1[4] - s0[1]) - pi * atr) / atr
                    rets[s] = (sx[4] / s1[4] - 1) - spread[s] / s1[4]
                if len(rrs) >= 20:
                    rank = sorted(rrs, key=rrs.get)
                    lo, hi = rank[:3], rank[-3:]
                    mret = mx[4] / m1[4] - 1
                    long_r = st.mean(rets[s] for s in hi)
                    short_r = st.mean(-(rets[s] + 2 * spread[s] / s1[4]) + 0 for s in lo) if False else \
                        st.mean(-((price_at(series[s], "14:50")[4] / price_at(series[s], "09:25")[4] - 1))
                                - spread[s] / price_at(series[s], "09:25")[4] for s in lo)
                    resA[d] = (long_r + short_r) / 2
                    resB[d] = long_r if pi > 0 else short_r if pi < 0 else 0.0
                    resC[d] = long_r - mret
        for s, b in series.items():
            if b:
                hist[s].extend(hourly_tr(b, last_close.get(s)))
                last_close[s] = b[-1][4]
    sh = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    for lab, res, judge in (("A long top-3 / short bottom-3 RRS (PASS test)", resA, True),
                            ("B market first: long top-3 if PI>0, short bottom-3 if PI<0", resB, False),
                            ("C top-3 RRS minus the S&P", resC, False)):
        ks = sorted(res)
        xs = [res[k] for k in ks]
        random.seed(37)
        bs = sorted(sh(random.choices(xs, k=len(xs))) for _ in range(2000))
        h = len(xs) // 2
        yrs = " ".join(f"{y}:{sh([res[k] for k in ks if k.year == y]):+.2f}" for y in sorted({k.year for k in ks}))
        print(f"\n{lab}\n   {len(xs)} days  avg {10000 * st.mean(xs):+.1f} bp/day  Sharpe {sh(xs):+.2f} "
              f"CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]  halves {sh(xs[:h]):+.2f} / {sh(xs[h:]):+.2f}\n   by year {yrs}")
        if judge:
            ok = sh(xs) > 0 and bs[50] > 0 and sh(xs[:h]) > 0 and sh(xs[h:]) > 0
            print("   VERDICT:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
