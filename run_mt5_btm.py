"""Beat-the-Market momentum on MT5 US100.cash -- PAPER ONLY (incubation).

Never sends an order: it reads MT5 1-min bars, makes the strategy's decisions
at 10:00, 10:30 ... ET (the close of minutes 29, 59 ... from the 08:30 CT open),
and journals them. At the close it journals the day's result, computed from
the day's bars exactly as the backtest does (orderflow/btm.py), net of the
CFD spread. Runs alongside run_mt5_l2.py.

  py run_mt5_btm.py

Journal: calibration/mt5_btm_journal.csv   Log: logs/mt5_btm.log
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from datetime import date, datetime, timedelta

from orderflow import btm
from orderflow.core import CT, NS
from orderflow.mt5_feed import MT5Bars
from run_mt5_l2 import _no_quickedit, _Tee

SPREAD_PTS = 1.95                       # FTMO US100.cash typical spread; half is paid per side


class Journal:
    COLS = ["time_ct", "event", "side", "price", "detail"]

    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", newline="") as f:
                csv.writer(f).writerow(self.COLS)

    def write(self, when: datetime, event: str, side: str = "", price: float | str = "", detail: str = "") -> None:
        row = [when.strftime("%Y-%m-%d %H:%M"), event, side, price, detail]
        with open(self.path, "a", newline="") as f:
            csv.writer(f).writerow(row)
        print("  ".join(str(x) for x in row if x != ""), flush=True)


def full_day(feed: MT5Bars, d: date):
    open_ns = int(datetime(d.year, d.month, d.day, 8, 30, tzinfo=CT).timestamp()) * NS
    x = btm.minute_arrays(feed.m1(d), open_ns)
    return x if x and len(x[1]) == btm.N_MIN else None


def history(feed: MT5Bars, d: date):
    """(previous full RTH days' move lists oldest first, previous RTH close)."""
    days, k = [], 1
    while len(days) < 14 and k < 40:
        p = d - timedelta(days=k)
        k += 1
        if p.weekday() < 5:
            x = full_day(feed, p)
            if x:
                days.append(x)
    days.reverse()
    if not days:
        return None, None
    return [btm.moves(o, c) for o, c, _ in days], days[-1][1][-1]


def side_name(s: int) -> str:
    return {1: "long", -1: "short", 0: "flat"}[s]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="US100.cash")
    ap.add_argument("--mt5-path", default=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe")
    ap.add_argument("--journal", default="calibration/mt5_btm_journal.csv")
    ap.add_argument("--log", default="logs/mt5_btm.log")
    a = ap.parse_args()
    _no_quickedit()
    os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
    sys.stdout = _Tee(sys.stdout, open(a.log, "a", encoding="utf-8"))
    print(f"\n=== BTM paper started {datetime.now(CT):%Y-%m-%d %H:%M:%S} CT ===")
    import MetaTrader5 as mt5  # noqa: N813
    if not mt5.initialize(path=a.mt5_path):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    feed = MT5Bars(mt5, a.symbol)
    j = Journal(a.journal)
    print(f"BTM PAPER on MT5 {a.symbol} -- no orders are ever sent | journal {a.journal}", flush=True)
    day, sig, pc, done_checks, pos, gap_done, closed, started = None, None, None, set(), 0, False, False, datetime.now(CT)
    while True:
        now = datetime.now(CT)
        hm = now.strftime("%H:%M")
        if now.date() != day:
            day, sig, pc, done_checks, pos, gap_done, closed = now.date(), None, None, set(), 0, False, False
        if now.weekday() < 5 and "08:31" <= hm < "15:10" and not closed:
            if sig is None:
                hist, pc = history(feed, day)
                sig = btm.sigma(hist) if hist else None
                if sig is None:
                    print(f"{hm} waiting: fewer than 13 full days of 1-min history in MT5")
                else:
                    print(f"{hm} session {day}: prev close {pc:.2f}, noise band at 10:00 ET "
                          f"+/-{100 * sig[29]:.2f}%, at 15:00 ET +/-{100 * sig[389]:.2f}%", flush=True)
            if sig is not None:
                open_ns = int(datetime(day.year, day.month, day.day, 8, 30, tzinfo=CT).timestamp()) * NS
                x = btm.minute_arrays(feed.m1(day), open_ns)
                if x:
                    o, closes, vwap = x
                    late = started > datetime(day.year, day.month, day.day, 8, 31, tzinfo=CT)
                    if not gap_done:
                        g = btm.gap_side(o, pc)
                        if g:
                            j.write(datetime(day.year, day.month, day.day, 8, 30), "gap-open", side_name(g), o,
                                    f"overnight {100 * (o / pc - 1):+.2f}% -> fade to 10:00 ET")
                        gap_done = True
                    for m in range(29, len(closes), 30):
                        if m in done_checks:
                            continue
                        done_checks.add(m)
                        s = btm.signal_at(m, o, pc, closes, vwap, sig)
                        t = datetime(day.year, day.month, day.day, 8, 30) + timedelta(minutes=m + 1)
                        ub, lb = max(o, pc) * (1 + sig[m]), min(o, pc) * (1 - sig[m])
                        note = f"UB {ub:.1f} LB {lb:.1f} VWAP {vwap[m]:.1f}" + ("  (replayed: started late)" if late and t < started.replace(tzinfo=None) else "")
                        if m == 29 and btm.gap_side(o, pc):
                            j.write(t, "gap-close", "", closes[29], f"gap trade {btm.gap_side(o, pc) * (closes[29] - o):+.1f} pts")
                        if m < btm.N_MIN - 1 and s != pos:
                            j.write(t, "enter" if pos == 0 else ("exit" if s == 0 else "flip"), side_name(s), closes[m], note)
                            pos = s
                        elif m < btm.N_MIN - 1:
                            j.write(t, "check", side_name(s), closes[m], note)
                    if len(closes) == btm.N_MIN:
                        if pos:
                            j.write(datetime(day.year, day.month, day.day, 15, 0), "exit", "flat", closes[-1], "close")
                        mom, gp = btm.day_result(o, pc, closes, vwap, sig, SPREAD_PTS / 2)
                        j.write(datetime(day.year, day.month, day.day, 15, 0), "day", "", "",
                                f"momentum {100 * mom:+.3f}%  gap {100 * gp:+.3f}%  total {100 * (mom + gp):+.3f}% of 1x notional")
                        closed = True
        time.sleep(max(1.0, 62 - datetime.now(CT).second))


if __name__ == "__main__":
    main()
