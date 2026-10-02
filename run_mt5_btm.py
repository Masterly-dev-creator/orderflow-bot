"""Beat-the-Market momentum on MT5 US100.cash, alongside run_mt5_l2.py.

Reads MT5 1-min bars, makes the strategy's decisions at 10:00, 10:30 ... ET
(the close of minutes 29, 59 ... from the 08:30 CT open) and journals them;
at the close it journals the day's result computed from the bars exactly as
the backtest does (orderflow/btm.py), net of the CFD spread.

  py run_mt5_btm.py                          paper: journal only, no orders
  py run_mt5_btm.py --execute mt5 --lots 0.4 REAL orders on the logged-in account

Live (--execute mt5), MOMENTUM PART ONLY (the gap trade stays paper):
  * at each check the target position (long / short / flat) is compared with
    the account's ACTUAL BTM position (magic 770078, separate from L2's 770077)
    and reconciled: flatten, then open -- so a restart mid-trade is safe
  * fixed size (--lots), an emergency stop --stop-pct away (the strategy
    itself has no stop; this only protects against a dead PC / connection),
    a far target; flat at the close
  * only checks that happen after the process started, and not more than
    120 s late, are traded
  * AccountGuard: FTMO 5% daily / 10% total limits shared with L2 (account
    equity), no per-day trade cap or loss-streak cooldown for BTM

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
from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS
from orderflow.execution import BracketRequest
from orderflow.mt5_feed import MT5Bars
from orderflow.sizing import dd_factor, preset
from orderflow.us_calendar import early_close
from run_mt5_l2 import _no_quickedit, _Tee

SPREAD_PTS = 1.95                       # FTMO US100.cash typical spread; half is paid per side
KEY = "MNQ"                             # internal instrument key, mapped to the MT5 symbol
STALE_S = 120


def lots_now(a, ex) -> float:
    """Configured lots, shrunk by drawdown scaling when enabled (min 0.01 lot)."""
    if not a.dd_scale:
        return a.lots
    return max(0.01, round(a.lots * dd_factor(ex.account()[1], a.account_size), 2))


def reconcile(worker, ex, target: int, price: float, lots: float, stop_pct: float, ts: int) -> str:
    """Bring the account's BTM position to `target` (+1 / -1 / 0). Returns what was done."""
    pos = ex.position(KEY)
    actual = (pos > 0) - (pos < 0)
    if actual == target:
        return ""
    done = []
    if actual != 0:
        worker.handle("flatten", KEY, ts)
        done.append("closed " + side_name(actual))
    if target != 0:
        stop_pts = round(price * stop_pct / 100, 2)
        req = BracketRequest(KEY, target, lots * stop_pts * 1.001, stop_pts, 10 * stop_pts, price, "BTM mt5")
        worker.handle("signal", req, ts)
        done.append(("opened " + side_name(target)) if ex.position(KEY) != 0 else
                    f"{side_name(target)} NOT opened (blocked or rejected, see log)")
    return ", ".join(done)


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
    ap.add_argument("--execute", choices=("paper", "mt5"), default="paper")
    ap.add_argument("--lots", type=float, default=0.4)
    ap.add_argument("--magic", type=int, default=770078)
    ap.add_argument("--stop-pct", type=float, default=1.5, help="emergency stop distance, %% of price")
    ap.add_argument("--account-size", type=float, default=25000)
    ap.add_argument("--mode", choices=("trial", "challenge", "funded"), default=None,
                    help="size preset (orderflow/sizing.py); overrides --lots")
    ap.add_argument("--dd-scale", action="store_true", help="shrink lots as equity nears the 10%% total-loss floor")
    a = ap.parse_args()
    if a.mode:
        _, a.lots, dd = preset(a.mode, a.account_size)
        a.dd_scale = a.dd_scale or dd
    _no_quickedit()
    os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
    sys.stdout = _Tee(sys.stdout, open(a.log, "a", encoding="utf-8"))
    live = a.execute == "mt5"
    print(f"\n=== BTM {'LIVE' if live else 'paper'} started {datetime.now(CT):%Y-%m-%d %H:%M:%S} CT ===")
    import MetaTrader5 as mt5  # noqa: N813
    if not mt5.initialize(path=a.mt5_path):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    feed = MT5Bars(mt5, a.symbol)
    j = Journal(a.journal)
    ex = worker = None
    if live:
        from orderflow.execution import MT5Executor
        from orderflow.guard import AccountGuard, GuardConfig
        from orderflow.live_exec import ExecutionWorker
        ex = MT5Executor(INSTRUMENTS, {KEY: a.symbol}, path=a.mt5_path, magic=a.magic, mt5=mt5)
        guard = AccountGuard(GuardConfig(a.account_size, 5.0, 10.0, max_trades_per_day=99, max_consecutive_losses=99))
        worker = ExecutionWorker(lambda: ex, guard)          # used in THIS thread (MT5 is not thread-safe)
        worker.ex = ex
        print(f"BTM LIVE on MT5 {a.symbol}: mode {a.mode or 'manual'}, {a.lots:g} lot"
              f"{' (drawdown-scaled)' if a.dd_scale else ''}, magic {a.magic}, emergency stop {a.stop_pct}% | "
              f"current BTM position {ex.position(KEY):+g} | journal {a.journal}", flush=True)
    else:
        print(f"BTM PAPER on MT5 {a.symbol} -- no orders are ever sent | journal {a.journal}", flush=True)
    day, sig, pc, done_checks, pos, gap_done, closed, started = None, None, None, set(), 0, False, False, datetime.now(CT)
    while True:
        now = datetime.now(CT)
        hm = now.strftime("%H:%M")
        if now.date() != day:
            day, sig, pc, done_checks, pos, gap_done, closed = now.date(), None, None, set(), 0, False, False
        if live:
            worker.handle("tick", None, time.time_ns())      # guard flatten rules, broker-side closes
        if now.weekday() < 5 and "08:31" <= hm < "15:10" and not closed:
            clock_err = feed.sync_clock() if sig is None else ""
            if clock_err:
                print(f"{hm} {clock_err}", flush=True)       # retried every minute; no decisions until it passes
            elif sig is None:
                hist, pc = history(feed, day)
                sig = btm.sigma(hist) if hist else None
                half_day = early_close(day)
                if half_day:
                    print(f"{hm} {day} is an NYSE early-close day: BTM journals only, no live trades today")
                if sig is None:
                    print(f"{hm} waiting: fewer than 13 full days of 1-min history in MT5")
                else:
                    print(f"{hm} session {day}: prev close {pc:.2f}, noise band at 10:00 ET "
                          f"+/-{100 * sig[29]:.2f}%, at 15:00 ET +/-{100 * sig[389]:.2f}%", flush=True)
            if sig is not None:
                open_ns = int(datetime(day.year, day.month, day.day, 8, 30, tzinfo=CT).timestamp()) * NS
                bars_today = feed.m1(day)
                x = btm.minute_arrays(bars_today, open_ns)
                if live and bars_today and hm < "15:00" and ex.position(KEY) != 0:
                    feed_age = (time.time_ns() - (bars_today[-1][0] + 60 * NS)) / NS
                    if feed_age > 180:                         # data silently stopped while holding: get out
                        worker.handle("flatten", KEY, time.time_ns())
                        j.write(now.replace(tzinfo=None), "LIVE", "flat", bars_today[-1][4],
                                f"STALE FEED: newest bar {feed_age:.0f}s old -- flattened")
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
                        if live and m < btm.N_MIN - 1 and not half_day:
                            tz = t.replace(tzinfo=CT)
                            late_s = (datetime.now(CT) - tz).total_seconds()
                            if tz < started:
                                pass                               # replayed decision: not traded
                            elif late_s > STALE_S:
                                j.write(t, "LIVE stale", side_name(s), closes[m], f"check {late_s:.0f}s old, not traded")
                            else:
                                did = reconcile(worker, ex, s, closes[m], lots_now(a, ex), a.stop_pct, time.time_ns())
                                if did:
                                    j.write(t, "LIVE", side_name(s), closes[m], did)
                    if len(closes) == btm.N_MIN:
                        if live:
                            did = reconcile(worker, ex, 0, closes[-1], a.lots, a.stop_pct, time.time_ns())
                            if did:
                                j.write(datetime(day.year, day.month, day.day, 15, 0), "LIVE", "flat", closes[-1],
                                        did + " (close)")
                        if pos:
                            j.write(datetime(day.year, day.month, day.day, 15, 0), "exit", "flat", closes[-1], "close")
                        mom, gp = btm.day_result(o, pc, closes, vwap, sig, SPREAD_PTS / 2)
                        j.write(datetime(day.year, day.month, day.day, 15, 0), "day", "", "",
                                f"momentum {100 * mom:+.3f}%  gap {100 * gp:+.3f}%  total {100 * (mom + gp):+.3f}% of 1x notional")
                        closed = True
        if live and now.weekday() < 5 and hm >= "15:02" and ex.position(KEY) != 0:
            worker.handle("flatten", KEY, time.time_ns())      # safety: never hold BTM past the close
            j.write(now.replace(tzinfo=None), "LIVE", "flat", "", "safety flatten after 15:02")
        time.sleep(max(1.0, 62 - datetime.now(CT).second))


if __name__ == "__main__":
    main()
