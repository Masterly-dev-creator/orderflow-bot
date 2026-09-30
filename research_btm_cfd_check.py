"""Beat-the-Market on FTMO US100.cash vs MNQ over the same days (Jun-Sep 2026:
MT5 keeps only 100,000 1-min bars). Checks that the CFD (tick-volume VWAP,
1.95 pt spread) produces the same daily results as the futures backtest.

  py research_btm_cfd_check.py
"""
import math
import statistics as st
from datetime import datetime, timedelta, timezone

import research_beat_the_market as B
import research_nso as R
from research_adam_profiles import load_year

N = B.N_MIN


def cfd_days():
    import MetaTrader5 as mt5
    mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
    r = mt5.copy_rates_from_pos("US100.cash", mt5.TIMEFRAME_M1, 0, 99000)
    by_day = {}
    for x in r:
        ct = datetime.fromtimestamp(int(x["time"]), timezone.utc).replace(tzinfo=None) - timedelta(hours=8)
        m = (ct.hour * 60 + ct.minute) - (8 * 60 + 30)
        if 0 <= m < N:
            by_day.setdefault(ct.date(), {})[m] = (float(x["open"]), float(x["high"]), float(x["low"]),
                                                  float(x["close"]), float(x["tick_volume"]))
    out = []
    for d in sorted(by_day):
        bars = by_day[d]
        if len(bars) < 380 or 0 not in bars or d.weekday() >= 5:
            continue
        closes, vwap, pv, vv, last = [], [], 0.0, 0.0, bars[0]
        for m in range(N):
            b = bars.get(m, (last[3],) * 4 + (0.0,))
            last = b
            pv += (b[1] + b[2] + b[3]) / 3 * b[4]
            vv += b[4]
            closes.append(b[3])
            vwap.append(pv / vv if vv else b[3])
        out.append((d, True, bars[0][0], closes, vwap))
    return out


def daily(days, cost):
    res, moves = {}, []
    for k, (d, tradable, o, closes, vwap) in enumerate(days):
        moves.append([abs(c / o - 1) for c in closes])
        if k < 15:
            continue
        pc = days[k - 1][3][-1]
        sigma = [st.mean(h[m] for h in moves[k - 14:k]) for m in range(N)]
        UB = [max(o, pc) * (1 + s) for s in sigma]
        LB = [min(o, pc) * (1 - s) for s in sigma]
        expo, cur = [0] * N, 0
        for m in range(N):
            if (m + 1) % 30 == 0:
                c = closes[m]
                cur = 1 if (c > UB[m] and c > vwap[m]) else -1 if (c < LB[m] and c < vwap[m]) else 0
            if m + 1 < N:
                expo[m + 1] = cur
        pnl = sum(expo[m] * (closes[m] - closes[m - 1]) for m in range(1, N))
        ch = sum(abs(expo[m] - expo[m - 1]) for m in range(1, N)) + abs(expo[-1])
        res[d] = (pnl - ch * cost) / o
    return res


def main() -> None:
    cfd = cfd_days()
    nq, nq_i = load_year("2026")
    R.use_period("2026")
    mnq = [x for x in (B.rth_day(nq, nq_i, d) and (d, True) + B.rth_day(nq, nq_i, d)
                       for d in R.trading_days(cfd[0][0] - timedelta(days=30), cfd[-1][0])) if x]
    rc = daily(cfd, 1.95 / 2)                       # FTMO spread, half per side
    rm = daily(mnq, B.COST_PTS)
    both = sorted(set(rc) & set(rm))
    a, b = [rc[d] for d in both], [rm[d] for d in both]
    corr = st.correlation(a, b)
    same = sum((x > 0) == (y > 0) for x, y in zip(a, b) if x and y) / max(1, sum(1 for x, y in zip(a, b) if x and y))
    sr = lambda xs: st.mean(xs) / st.stdev(xs) * math.sqrt(252)
    print(f"common days {len(both)}: {both[0]} .. {both[-1]}")
    print(f"  US100.cash (spread 1.95)  total {100 * sum(a):+.1f}%  Sharpe {sr(a):+.2f}")
    print(f"  MNQ        (0.625/side)   total {100 * sum(b):+.1f}%  Sharpe {sr(b):+.2f}")
    print(f"  daily correlation {corr:.2f}; same sign on days both traded {100 * same:.0f}%")


if __name__ == "__main__":
    main()
