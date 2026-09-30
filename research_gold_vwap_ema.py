"""Bhatti (2026), "A Regime-Filtered Intraday Trading Framework for Gold"
-- its stated rules run on real FTMO XAUUSD 15-min bars.

The paper's own "backtest" (section 6.1) is not one: trade outcomes were
DRAWN from assumed probabilities (30% full wins, 20% partial, 8% breakeven,
42% losses), so its +0.414R / Sharpe 3.99 describe its assumptions. This runs
the rules on actual prices.

PRE-REGISTERED (2026-09-30, before any result):
  data     FTMO XAUUSD M15 from MT5 (tick volume), 2024 (the paper's year)
           and 2025-2026 (out of sample). Server clock = Chicago + 8 h.
  VWAP     from the New York open (08:30 CT) to 15:00 CT, typical price x volume
  long     (short = mirror), all on the signal candle t:
           C1 close > EMA200 and not within 0.1% of it; C2 close > VWAP;
           C3 min(low_t, low_t-1) <= EMA50_t <= close_t;
           C4 pin bar (lower wick >= 2 x body, upper wick <= 0.5 x lower wick)
              or bullish engulfing (bull candle, prior bear, C_t > O_t-1, O_t < C_t-1);
           C5 volume > 1.1 x 20-bar average; C6 range >= 0.8 x ATR14
  entry    next candle open, only while the VWAP session is running (signal
           candles 08:30-14:45 CT)
  exits    stop = signal low - 0.5 ATR; target 3R; trail: a candle CLOSE
           below EMA50 (EMA20 once the close is >= 2.5R in profit) -> out at
           the next open; flat at 15:00 CT (the paper calls it intraday);
           stop first if a candle touches stop and target
  limits   one position at a time; stop for the day after 3 losses
  costs    the candle's spread (FTMO), paid once per round trip
  omitted  the "VWAP milestone" partial exit (undefined for a long that is
           already above VWAP) and the news exclusion (no calendar here)
  PASS     2024: >= 30 trades, avg R > 0, trade-bootstrap CI lower bound > 0;
           AND 2025-2026 avg R > 0
  variant (not judged): hold past 15:00 until an exit

  py research_gold_vwap_ema.py
"""
import csv
import os
import random
import statistics as st
from datetime import datetime, timedelta

CSV = "calibration/xauusd_m15.csv"
SERVER_MINUS_CT = 8


def load():
    if not os.path.exists(CSV):
        import MetaTrader5 as mt5
        mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
        mt5.symbol_select("XAUUSD", True)
        r = mt5.copy_rates_from_pos("XAUUSD", mt5.TIMEFRAME_M15, 0, 80000)   # ~May 2023 on; a date range returned None
        pt = mt5.symbol_info("XAUUSD").point
        with open(CSV, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["server_time", "open", "high", "low", "close", "tick_volume", "spread_price"])
            for x in r:
                w.writerow([int(x["time"]), x["open"], x["high"], x["low"], x["close"], int(x["tick_volume"]),
                            int(x["spread"]) * pt])
    out = []
    for r in csv.DictReader(open(CSV)):
        ct = datetime.utcfromtimestamp(int(r["server_time"])) - timedelta(hours=SERVER_MINUS_CT)
        out.append((ct, float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                    float(r["tick_volume"]), float(r["spread_price"])))
    return out


def ema(xs, n):
    k, e, out = 2 / (n + 1), None, []
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def run(b, hold_overnight=False):
    C = [x[4] for x in b]
    e200, e50, e20 = ema(C, 200), ema(C, 50), ema(C, 20)
    tr = [b[0][2] - b[0][3]] + [max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4]))
                                for i in range(1, len(b))]
    atr = [None] * len(b)
    for i in range(14, len(b)):
        atr[i] = st.mean(tr[i - 13:i + 1])
    vwap = [None] * len(b)
    pv = vv = 0.0
    day = None
    for i, (t, o, h, l, c, v, sp) in enumerate(b):
        hm = t.strftime("%H:%M")
        if "08:30" <= hm < "15:00":
            if t.date() != day:
                day, pv, vv = t.date(), 0.0, 0.0
            pv += (h + l + c) / 3 * max(v, 1)
            vv += max(v, 1)
            vwap[i] = pv / vv
    trades, pos, losses_today, lday = [], None, 0, None
    for i in range(220, len(b) - 1):
        t, o, h, l, c, v, sp = b[i]
        if t.date() != lday:
            lday, losses_today = t.date(), 0
        if pos is not None:
            s, entry, stop, risk, tgt, cost = pos
            px = None
            if (l <= stop) if s > 0 else (h >= stop):
                px = stop
            elif (h >= tgt) if s > 0 else (l <= tgt):
                px = tgt
            else:
                prof = (c - entry) * s / risk
                trail = e20[i] if prof >= 2.5 else e50[i]
                session_end = (not hold_overnight) and t.strftime("%H:%M") >= "14:45"
                if ((c < trail) if s > 0 else (c > trail)) or session_end:
                    px = b[i + 1][1]
            if px is not None:
                r = ((px - entry) * s - cost) / risk
                trades.append((t, r))
                losses_today += r < 0
                pos = None
            continue
        if vwap[i] is None or atr[i] is None or losses_today >= 3 or t.strftime("%H:%M") > "14:45":
            continue
        if b[i + 1][0] - t > timedelta(minutes=16):
            continue                                   # next candle not contiguous (session break)
        body = abs(c - o)
        rng = h - l
        vol_ok = v > 1.1 * st.mean(x[5] for x in b[i - 20:i])
        if not vol_ok or rng < 0.8 * atr[i] or abs(c / e200[i] - 1) < 0.001:
            continue
        pl, pc, po = b[i - 1][3], b[i - 1][4], b[i - 1][1]
        ph = b[i - 1][2]
        side = 0
        lw, uw = min(o, c) - l, h - max(o, c)
        if c > e200[i] and c > vwap[i] and min(l, pl) <= e50[i] <= c:
            if (lw >= 2 * body and uw <= 0.5 * lw) or (c > o and pc < po and c > po and o < pc):
                side = 1
        elif c < e200[i] and c < vwap[i] and max(h, ph) >= e50[i] >= c:
            if (uw >= 2 * body and lw <= 0.5 * uw) or (c < o and pc > po and c < po and o > pc):
                side = -1
        if not side:
            continue
        entry = b[i + 1][1]
        stop = (l - 0.5 * atr[i]) if side > 0 else (h + 0.5 * atr[i])
        risk = abs(entry - stop)
        if (entry - stop) * side <= 0:
            continue
        pos = (side, entry, stop, risk, entry + side * 3 * risk, max(sp, b[i + 1][6]))
    return trades


def report(label, tr):
    rs = [r for _, r in tr]
    if not rs:
        print(f"  {label}: 0 trades")
        return None
    random.seed(37)
    bs = sorted(st.mean(random.choices(rs, k=len(rs))) for _ in range(4000))
    print(f"  {label:<30}{len(rs):>5} trades  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%  avg {st.mean(rs):+.3f}R  "
          f"CI [{bs[100]:+.3f}, {bs[-101]:+.3f}]  total {sum(rs):+.1f}R")
    return len(rs), st.mean(rs), bs[100]


def main() -> None:
    b = load()
    print(f"XAUUSD M15: {b[0][0]:%Y-%m-%d} .. {b[-1][0]:%Y-%m-%d} (CT), {len(b)} candles")
    print("paper's claim (simulated, not a backtest): 247 trades in 2024, win 45.3%, +0.414R\n")
    for hold in (False, True):
        tr = run(b, hold)
        print("flat at 15:00 CT (PRIMARY):" if not hold else "\nvariant, hold past 15:00 until an exit:")
        a = report("2024 (the paper's year)", [x for x in tr if x[0].year == 2024])
        o = report("2025-2026 (out of sample)", [x for x in tr if x[0].year >= 2025])
        if not hold and a and o:
            ok = a[0] >= 30 and a[1] > 0 and a[2] > 0 and o[1] > 0
            print("  VERDICT:", "PASS" if ok else "FAIL")


if __name__ == "__main__":
    main()
