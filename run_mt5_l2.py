"""L2 straight from MT5 -- no TradingView, no webhook, no tunnel.

Every minute (after each 1-min bar closes) during 08:30-15:00 CT:
  MT5 1-min bars (e.g. FTMO US100.cash) -> orderflow.l2.L2Engine -> on a
  signal: AccountGuard -> MT5 bracket order (stop + target attached), at
  once (= the next bar's open). Flat at 14:55 CT. One position at a time,
  max 3 trades a day, as tested.

  py run_mt5_l2.py --execute dryrun --account-size 25000      paper: virtual trades, journaled with R
  py run_mt5_l2.py --execute mt5 --account-size 25000 --risk-usd 175 --mt5-path "...\\terminal64.exe"

Journal: calibration/mt5_l2_journal.csv (signals, fills, exits, skips).
The MT5 terminal must be open and logged in; --execute mt5 also needs
Algo Trading on. On a mid-session start the day's earlier bars are replayed
to rebuild the band state; signals from those bars are NOT traded.
Note: this is L2 on the broker's CFD feed with tick volume -- close to, but
not the same as, the MNQ futures version that was backtested
(research_l2_mt5_compare.py: about half the signals coincide).
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from datetime import date, datetime, timedelta

from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS
from orderflow.execution import FTMO_SYMBOLS, BracketRequest, DryRunExecutor, MT5Executor
from orderflow.guard import AccountGuard, GuardConfig
from orderflow.indicators import adx_before
from orderflow.l2 import L2Engine, Levels, previous_week
from orderflow.live_exec import ExecutionWorker
from orderflow.mt5_feed import MT5Bars
from orderflow.sizing import dd_factor, preset
from orderflow.us_calendar import early_close

KEY = "MNQ"          # internal instrument key; mapped to the MT5 symbol
FLAT_AT = "14:55"
STALE_S = 120        # a signal older than this when we could act on it is not traded


class Journal:
    COLS = ["time_ct", "event", "side", "price", "stop", "target", "extreme", "r", "detail"]

    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", newline="") as f:
                csv.writer(f).writerow(self.COLS)

    def write(self, ts_ns: int, event: str, **kw) -> None:
        row = [datetime.fromtimestamp(ts_ns / NS, CT).strftime("%Y-%m-%d %H:%M"), event] + \
              [kw.get(c, "") for c in self.COLS[2:]]
        with open(self.path, "a", newline="") as f:
            csv.writer(f).writerow(row)
        print(f"{row[0]}  {event:<10} " + "  ".join(f"{c}={v}" for c, v in zip(self.COLS[2:], row[2:]) if v != ""),
              flush=True)


def prev_trading_day(feed: MT5Bars, d: date) -> date | None:
    for k in range(1, 8):
        p = d - timedelta(days=k)
        if p.weekday() < 5 and feed.m1(p, "08:30", "08:35", closed_only=False):
            return p
    return None


def build_levels(feed: MT5Bars, d: date) -> Levels | None:
    prev = prev_trading_day(feed, d)
    daily = feed.daily_before(d)
    if prev is None or len(daily) < 200:
        return None
    week = [b for dd in previous_week(d) for b in feed.m1(dd)]
    return Levels.build(d, daily, feed.m1(prev), week)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", choices=("dryrun", "mt5"), default="dryrun")
    ap.add_argument("--account-size", type=float, required=True)
    ap.add_argument("--risk-usd", type=float, default=175.0)
    ap.add_argument("--mode", choices=("trial", "challenge", "funded"), default=None,
                    help="size preset (orderflow/sizing.py); overrides --risk-usd")
    ap.add_argument("--dd-scale", action="store_true", help="shrink risk as equity nears the total-loss floor")
    ap.add_argument("--daily-loss-pct", type=float, default=5.0)
    ap.add_argument("--total-loss-pct", type=float, default=10.0)
    ap.add_argument("--news", action="append", default=[], help="blackout 'HH:MM[:min]' CT, repeatable")
    ap.add_argument("--no-weekend-flat", action="store_true")
    ap.add_argument("--mt5-path", default="")
    ap.add_argument("--symbol", default=FTMO_SYMBOLS[KEY], help="MT5 symbol for the Nasdaq-100 (FTMO: US100.cash)")
    ap.add_argument("--journal", default="calibration/mt5_l2_journal.csv")
    ap.add_argument("--log", default="logs/mt5_l2.log", help="also append everything printed here")
    args = ap.parse_args()
    if args.mode:
        args.risk_usd, _, dd = preset(args.mode, args.account_size)
        args.dd_scale = args.dd_scale or dd
    _no_quickedit()
    if args.log:
        os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
        sys.stdout = _Tee(sys.stdout, open(args.log, "a", encoding="utf-8"))
        print(f"\n=== started {datetime.now(CT):%Y-%m-%d %H:%M:%S} CT ===")

    import MetaTrader5 as mt5  # noqa: N813
    if not mt5.initialize(**({"path": args.mt5_path} if args.mt5_path else {})):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    feed = MT5Bars(mt5, args.symbol)
    info = mt5.symbol_info(args.symbol)
    if info is None:
        raise SystemExit(f"{args.symbol}: not found on this MT5 server")
    tick = info.trade_tick_size or 0.01
    warn = feed.check_clock()
    if warn:
        print(f"clock check: {warn}")

    guard = AccountGuard(GuardConfig(args.account_size, args.daily_loss_pct, args.total_loss_pct,
                                     news_blackouts_ct=[(n[:5], int(n[6:] or 2)) for n in args.news],
                                     weekend_flat=not args.no_weekend_flat))
    if args.execute == "mt5":
        ex = MT5Executor(INSTRUMENTS, {**FTMO_SYMBOLS, KEY: args.symbol}, path=args.mt5_path or None, mt5=mt5)
    else:
        ex = DryRunExecutor(INSTRUMENTS, args.account_size)
    worker = ExecutionWorker(lambda: ex, guard)        # used in THIS thread (MT5 is not thread-safe)
    worker.ex = ex
    journal = Journal(args.journal)
    print(f"L2 on MT5 {args.symbol} | {args.execute} | mode {args.mode or 'manual'} | ${args.risk_usd:.0f}/trade"
          f"{' (drawdown-scaled)' if args.dd_scale else ''} | limits "
          f"{args.daily_loss_pct}%/{args.total_loss_pct}% of {args.account_size:,.0f} | journal {args.journal}", flush=True)

    day, eng, fed, virt, flattened = None, None, 0, None, False
    started_ns = time.time_ns()
    while True:
        now = datetime.now(CT)
        hm = now.strftime("%H:%M")
        worker.handle("tick", None, time.time_ns())    # book broker-side closes; guard flatten rules
        if now.date() != day:
            day, eng, fed, virt, flattened = now.date(), None, 0, None, False
            half = early_close(day)
            if half:
                print(f"{day} is an NYSE early-close day: L2 does not trade today", flush=True)
        if now.weekday() < 5 and "08:31" <= hm < "15:00" and not half:
            clock_err = feed.sync_clock() if eng is None else ""
            if clock_err:
                print(f"{hm} {clock_err}", flush=True)       # retried every minute; no trading until it passes
            elif eng is None:
                lv = build_levels(feed, day)
                if lv is None:
                    print(f"{hm} waiting: not enough MT5 history for key levels yet")
                else:
                    eng = L2Engine(lv, tick=tick)
                    print(f"{hm} session {day}: key levels " + ", ".join(f"{v:.1f}" for v in lv.values) +
                          f"  (zone +/-{lv.zone:.1f})", flush=True)
            if eng is not None:
                bars = feed.m1(day)
                for b in bars[fed:]:
                    ts, o, h, l, c, v = b
                    live = ts + 60 * NS >= started_ns          # closed after we started
                    if virt is not None:                        # dry run: manage the virtual trade
                        s, entry = virt
                        risk = abs(entry - s.stop)
                        if (l <= s.stop) if s.direction > 0 else (h >= s.stop):
                            journal.write(ts, "exit", side=_side(s), price=s.stop, r=-1.0, detail="stop")
                            virt = None
                        elif (h >= s.target) if s.direction > 0 else (l <= s.target):
                            journal.write(ts, "exit", side=_side(s), price=round(s.target, 2),
                                          r=round(abs(s.target - entry) / risk, 2), detail="target")
                            virt = None
                    flat = virt is None and (args.execute == "dryrun" or ex.position(KEY) == 0)
                    sig = eng.on_bar(b, flat=flat)
                    if not sig:
                        continue
                    common = dict(side=_side(sig), price=sig.close, stop=round(sig.stop, 2),
                                  target=round(sig.target, 2), extreme=sig.extreme)
                    try:                                         # logged only; L2 is NOT filtered on it
                        a = adx_before(feed.m1_last(700), ts + 60 * NS)
                        adx_note = f"ADX5={a:.1f}" if a is not None else "ADX5=n/a"
                    except Exception as e:                       # never let logging block a trade
                        adx_note = f"ADX5=error {e!r}"[:60]
                    if not live:
                        journal.write(ts, "catch-up", detail=f"signal before start, not traded; {adx_note}", **common)
                        continue
                    late_s = (time.time_ns() - (ts + 60 * NS)) / NS
                    if late_s > STALE_S:                     # e.g. the process was paused
                        journal.write(ts, "stale", detail=f"signal {late_s:.0f}s old, not traded; {adx_note}", **common)
                        continue
                    journal.write(ts, "signal", detail=adx_note, **common)
                    risk_now = args.risk_usd
                    if args.dd_scale:
                        risk_now *= dd_factor(ex.account()[1], args.account_size, args.total_loss_pct)
                    req = BracketRequest(KEY, sig.direction, risk_now, abs(sig.close - sig.stop),
                                         abs(sig.target - sig.close), sig.close, "L2 mt5")
                    worker.handle("signal", req, time.time_ns())
                    if args.execute == "dryrun":
                        if ex.orders and ex.orders[-1][0] is req and ex.orders[-1][1].ok:
                            virt = (sig, sig.close)
                            eng.filled()
                            journal.write(ts, "fill", side=_side(sig), price=sig.close,
                                          detail=f"dry run, {ex.orders[-1][1].quantity:g} MNQ-equivalent")
                        else:
                            journal.write(ts, "skipped", detail="blocked by guard or sizing (see log)")
                    elif KEY in worker.open_balance:
                        eng.filled()
                        journal.write(ts, "fill", side=_side(sig), price=sig.close, detail="order sent to MT5")
                    else:
                        journal.write(ts, "skipped", detail="blocked by guard / rejected (see log)")
                fed = len(bars)
        if hm >= FLAT_AT and not flattened and now.weekday() < 5:
            if virt is not None:
                s, entry = virt
                last = feed.m1(day)[-1][4] if feed.m1(day) else entry
                journal.write(time.time_ns(), "exit", side=_side(s), price=last,
                              r=round((last - entry) * s.direction / abs(entry - s.stop), 2), detail="14:55 flat")
                virt = None
            if args.execute == "mt5" and ex.position(KEY) != 0:
                worker.handle("flatten", KEY, time.time_ns())
                journal.write(time.time_ns(), "exit", detail="14:55 flat (closed at market)")
            flattened = True
        time.sleep(max(1.0, 62 - datetime.now(CT).second))    # just after the next bar closes


def _side(sig) -> str:
    return "long" if sig.direction > 0 else "short"


def _no_quickedit() -> None:
    """Windows console: turn QuickEdit off. With it on, a click in the window
    pauses all output -- and the bot blocks on its next print (2026-09-29:
    a signal was journaled but the order never went out)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)                          # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, (mode.value | 0x0080) & ~0x0040)   # EXTENDED_FLAGS on, QUICK_EDIT off
    except Exception:
        pass


class _Tee:
    """stdout that also appends to a log file (line-flushed). The file comes
    first, so the log stays complete even if the console stalls."""
    def __init__(self, console, logfile) -> None:
        self.streams = (logfile, console)

    def write(self, s: str) -> int:
        for st_ in self.streams:
            st_.write(s)
            st_.flush()
        return len(s)

    def flush(self) -> None:
        for st_ in self.streams:
            st_.flush()


if __name__ == "__main__":
    main()
