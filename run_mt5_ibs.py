"""IBS Nasdaq mean reversion (Groette) on MT5 US100.cash -- PAPER ONLY.

research_ibs_nasdaq.py: 100 NQ trades 2010-2026, +1.19%/trade net, PF 4.6,
both halves positive; on FTMO US100.cash daily 2018-2026 +0.60%/trade after
spread + swap (62 trades). This journals the rule live on FTMO's own daily
bars before any real money.

Each weekday at 15:57 CT (FTMO's daily bar closes 16:00 CT):
  flat, Monday or Tuesday, IBS = (price - low) / (high - low) <= 0.1 -> ENTER
  holding, today's price > yesterday's high                            -> EXIT
P&L in % includes the spread and FTMO's long swap per night (x3 on its
triple-swap weekday). The position is rebuilt from the journal on restart.
Never sends an order.

  py run_mt5_ibs.py

Journal: calibration/mt5_ibs_journal.csv   Log: logs/mt5_ibs.log
"""
from __future__ import annotations

import csv
import os
import sys
import time
from datetime import datetime, timedelta

from orderflow.core import CT
from run_mt5_l2 import _no_quickedit, _Tee

SYMBOL = "US100.cash"
JOURNAL = "calibration/mt5_ibs_journal.csv"
LOG = "logs/mt5_ibs.log"
RUN_AT = "15:57"
COLS = ["time_ct", "event", "price", "ibs", "prev_high", "nights", "pnl_pct", "detail"]


def journal_rows():
    if not os.path.exists(JOURNAL):
        return []
    return list(csv.DictReader(open(JOURNAL)))


def write(**kw):
    new = not os.path.exists(JOURNAL)
    os.makedirs(os.path.dirname(JOURNAL), exist_ok=True)
    with open(JOURNAL, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(COLS)
        w.writerow([kw.get(c, "") for c in COLS])
    print("  ".join(f"{c}={kw[c]}" for c in COLS if c in kw), flush=True)


def open_position():
    """(entry_price, entry_date) of an open paper trade, from the journal."""
    pos = None
    for r in journal_rows():
        if r["event"] == "ENTER":
            pos = (float(r["price"]), datetime.strptime(r["time_ct"][:10], "%Y-%m-%d").date())
        elif r["event"] == "EXIT":
            pos = None
    return pos


def nights_between(a, b, triple):
    n, d = 0, a
    while d < b:
        if d.weekday() < 5:
            n += 3 if d.isoweekday() % 7 == triple else 1
        d += timedelta(days=1)
    return n


def check(mt5, info):
    r = mt5.copy_rates_from_pos(SYMBOL, mt5.TIMEFRAME_D1, 0, 3)
    tick = mt5.symbol_info_tick(SYMBOL)
    if r is None or len(r) < 2 or tick is None:
        print("no data", flush=True)
        return
    today, yday = r[-1], r[-2]
    price = tick.bid
    hi, lo = max(float(today["high"]), price), min(float(today["low"]), price)
    ibs = (price - lo) / (hi - lo) if hi > lo else 0.5
    now = datetime.now(CT)
    stamp = now.strftime("%Y-%m-%d %H:%M")
    pos = open_position()
    spread = info.spread * info.point
    if pos is None:
        if now.weekday() in (0, 1) and ibs <= 0.1:
            write(time_ct=stamp, event="ENTER", price=round(tick.ask, 2), ibs=round(ibs, 3),
                  prev_high=float(yday["high"]), detail="paper long (IBS <= 0.1 on Mon/Tue)")
        else:
            print(f"{stamp} flat, no entry (weekday {now.strftime('%a')}, IBS {ibs:.3f})", flush=True)
        return
    entry, since = pos
    if price > float(yday["high"]):
        n = nights_between(since, now.date(), info.swap_rollover3days)
        swap = info.swap_long * info.point * n
        pnl = (price - entry + swap) / entry * 100              # entry already paid the ask (spread)
        write(time_ct=stamp, event="EXIT", price=round(price, 2), ibs=round(ibs, 3), prev_high=float(yday["high"]),
              nights=n, pnl_pct=round(pnl, 3), detail=f"close > yesterday's high; swap {swap:+.2f} pts")
    else:
        print(f"{stamp} holding since {since} at {entry}: price {price} <= yesterday's high {float(yday['high'])}"
              + ("  (FRIDAY: a real FTMO account would have to be flat for the weekend)" if now.weekday() == 4 else ""),
              flush=True)


def main() -> None:
    _no_quickedit()
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    sys.stdout = _Tee(sys.stdout, open(LOG, "a", encoding="utf-8"))
    print(f"\n=== IBS paper started {datetime.now(CT):%Y-%m-%d %H:%M:%S} CT -- no orders are ever sent ===", flush=True)
    import MetaTrader5 as mt5  # noqa: N813
    if not mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe"):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    mt5.symbol_select(SYMBOL, True)
    info = mt5.symbol_info(SYMBOL)
    pos = open_position()
    print(f"IBS PAPER on {SYMBOL} | check daily at {RUN_AT} CT | open paper position: {pos}", flush=True)
    done, beat = None, None
    while True:
        now = datetime.now(CT)
        if now.minute == 0 and beat != now.hour:                 # hourly heartbeat: proves the loop is alive
            beat = now.hour
            print(f"{now:%Y-%m-%d %H:%M} alive", flush=True)
        if now.weekday() < 5 and now.strftime("%H:%M") >= RUN_AT and done != now.date() and now.strftime("%H:%M") < "16:00":
            print(f"{now:%Y-%m-%d %H:%M} running the daily check...", flush=True)
            check(mt5, mt5.symbol_info(SYMBOL))
            done = now.date()
        time.sleep(20)


if __name__ == "__main__":
    main()
