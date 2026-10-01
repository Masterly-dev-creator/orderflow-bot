"""Carver, "Advanced Futures Trading Strategies" (2023), strategy 27: safer fast
mean reversion, on the Nasdaq-100 (FTMO US100.cash, hourly + daily, Dec 2017 -).

PRE-REGISTERED (2026-10-01, before any result), his rules with his parameters:
  equilibrium  E = EWMA (span 5) of DAILY closes, up to yesterday's close
  vol          sigma% = 0.3 x (expanding <=10y average) + 0.7 x EWMA(span 32) of
               daily % returns, annualised x 16; daily price vol = sigma% x prev close / 16
  forecast     F = 20 x M x (E - hourly close) / daily price vol, capped at +/-20
               (scalar 20 as he gives for strategy 27)
  trend        overlay: EWMAC16 = EWMA16 - EWMA64 of daily closes; if its sign
               differs from F's, F = 0
  vol mult     V = sigma% / its expanding (<=10y) average; Q = V's percentile in its
               own history; M = EWMA(span 10) of (2 - 1.5 Q)  (strategy 13)
  position     notional / capital = (F / 10) x 0.20 / sigma%  (tau 20%, one instrument)
  execution    target from the close of hour h, traded at the close of hour h+1
               (his one-hour lag). Cost cases:
                 A  market orders: half the FTMO spread per unit traded + FTMO swap
                 B  his limit-order execution (no spread) + FTMO swap
                 C  no costs, no swap (futures-like upper bound)
  first year (2018) is warm-up for the vol history; results 2019 - 2026
  PASS (case A, the realistic FTMO one): daily Sharpe > 0 with day-bootstrap 95%
       CI lower bound > 0, and Sharpe > 0 in both halves

  py research_carver_fast_mr.py
"""
import math
import random
import statistics as st
from datetime import datetime, timezone

TAU = 0.20


def ewma(xs, span):
    a, e, out = 2 / (span + 1), None, []
    for x in xs:
        e = x if e is None else e + a * (x - e)
        out.append(e)
    return out


def load():
    import MetaTrader5 as mt5
    mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
    h1 = mt5.copy_rates_from_pos("US100.cash", mt5.TIMEFRAME_H1, 0, 99000)
    d1 = mt5.copy_rates_from_pos("US100.cash", mt5.TIMEFRAME_D1, 0, 5000)
    i = mt5.symbol_info("US100.cash")
    H = [(datetime.fromtimestamp(int(x["time"]), timezone.utc), float(x["close"])) for x in h1]
    D = [(datetime.fromtimestamp(int(x["time"]), timezone.utc).date(), float(x["close"])) for x in d1]
    return H, D, i.spread * i.point, i.swap_long * i.point, i.swap_short * i.point, i.swap_rollover3days


def daily_state(D):
    """Per server date: (E, sigma%, trend sign, M) computed from closes up to and including that date."""
    closes = [c for _, c in D]
    rets = [0.0] + [closes[k] / closes[k - 1] - 1 for k in range(1, len(closes))]
    e5, e16, e64 = ewma(closes, 5), ewma(closes, 16), ewma(closes, 64)
    ew_sq = ewma([r * r for r in rets], 32)
    sig, hist_sig, hist_v, mraw, out = [], [], [], [], {}
    for k, (d, c) in enumerate(D):
        s_ew = math.sqrt(ew_sq[k]) * 16
        hist_sig.append(s_ew)
        lt = st.mean(hist_sig[-2560:])
        s = 0.3 * lt + 0.7 * s_ew
        base = st.mean(sig[-2560:] + [s])
        v = s / base if base > 0 else 1.0
        hist_v.append(v)
        q = sum(1 for x in hist_v if x <= v) / len(hist_v)
        mraw.append(2 - 1.5 * q)
        sig.append(s)
        out[d] = (e5[k], s, 1 if e16[k] > e64[k] else -1, ewma(mraw, 10)[-1] if len(mraw) < 30 else None)
    m_s = ewma(mraw, 10)
    for k, (d, _) in enumerate(D):
        e, s, tr, _ = out[d]
        out[d] = (e, s, tr, m_s[k])
    return out, [d for d, _ in D]


def run(H, D, spread, sw_l, sw_s, triple, case):
    state, ddates = daily_state(D)
    pos_by_hour = []
    di = 0
    for t, c in H:
        while di + 1 < len(ddates) and ddates[di + 1] < t.date():
            di += 1
        if ddates[di] >= t.date() or di < 260:                  # need yesterday's state + 1 year warm-up
            pos_by_hour.append(0.0)
            continue
        e, s, tr, m = state[ddates[di]]
        prev_close = D[di][1]
        dvol = s * prev_close / 16
        f = max(-20.0, min(20.0, 20 * m * (e - c) / dvol)) if dvol > 0 else 0.0
        if f * tr < 0:
            f = 0.0
        pos_by_hour.append((f / 10) * TAU / s if s > 0 else 0.0)
    daily = {}
    held = 0.0
    for k in range(1, len(H)):
        t, c = H[k]
        _, pc = H[k - 1]
        r = held * (c / pc - 1)
        target = pos_by_hour[k - 1]                              # decided an hour ago, traded now
        if case == "A":
            r -= abs(target - held) * (spread / 2) / c
        if case in ("A", "B") and H[k - 1][0].date() != t.date() and held:
            nights = 3 if H[k - 1][0].isoweekday() % 7 == triple else 1
            r += (held * sw_l if held > 0 else -held * sw_s) * nights / c     # FTMO swap (points per unit)
        held = target
        d = t.date()
        daily[d] = daily.get(d, 0.0) + r
    return {d: x for d, x in daily.items() if d.year >= 2019}


def main() -> None:
    H, D, spread, sw_l, sw_s, triple = load()
    print(f"US100.cash hourly {H[0][0]:%Y-%m-%d} .. {H[-1][0]:%Y-%m-%d}, spread {spread:.2f} pts, "
          f"swap long {sw_l:+.2f} / short {sw_s:+.2f} pts per night\n")
    sh = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    for case, lab in (("A", "A market orders + spread + swap (FTMO, PASS test)"),
                      ("B", "B limit orders (no spread) + swap"), ("C", "C no costs, no swap (upper bound)")):
        res = run(H, D, spread, sw_l, sw_s, triple, case)
        ks = sorted(res)
        xs = [res[k] for k in ks]
        random.seed(37)
        bs = sorted(sh(random.choices(xs, k=len(xs))) for _ in range(2000))
        h = len(xs) // 2
        eq, peak, mdd = 1.0, 1.0, 0.0
        for x in xs:
            eq *= 1 + x
            peak = max(peak, eq)
            mdd = max(mdd, 1 - eq / peak)
        yrs = " ".join(f"{y}:{sh([res[k] for k in ks if k.year == y]):+.2f}" for y in sorted({k.year for k in ks}))
        print(f"{lab}\n   Sharpe {sh(xs):+.2f} CI [{bs[50]:+.2f}, {bs[-51]:+.2f}]  {100 * 252 * st.mean(xs):+.1f}%/yr  "
              f"max DD {100 * mdd:.1f}%  halves {sh(xs[:h]):+.2f} / {sh(xs[h:]):+.2f}\n   by year {yrs}")
        if case == "A":
            ok = sh(xs) > 0 and bs[50] > 0 and sh(xs[:h]) > 0 and sh(xs[h:]) > 0
            print("   VERDICT:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
