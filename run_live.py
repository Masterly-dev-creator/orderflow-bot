"""Live streams, one thread per instrument. Validation/paper only at this stage.
  python run_live.py --symbol MNQ --symbol MGC
  python run_live.py --symbol MNQ --gex      # + NQ/MNQ options GEX per MNQ bar
  python run_live.py --symbol M6E --gex      # + euro FX options IV / GEX per M6E bar (context only)

  python run_live.py --symbol MNQ --gex --execute ftmo --account-size 100000 --news 07:30:3
  python run_live.py --symbol MNQ --execute ibkr --account-size 25000 --ibkr-port 7497

--execute: paper (default) only simulates. ftmo / ibkr route real orders
through orderflow/live_exec.py with AccountGuard limits; the paper brackets
keep running as a shadow. Use the FTMO Free Trial / IBKR paper account first.

--gex: preloads the previous weekday's option definitions + statistics via
Historical (cached .dbn, ~$0.28 the first time per day), then streams option
definition/statistics/tbbo live with a 23h intraday replay so today's OI
(~23:09 CT) and settlements (~15:05 CT) are picked up. The live options
path has NOT been run against the gateway yet -- see adapters.py.
"""
import argparse
import os
import threading
from datetime import datetime, time, timedelta, timezone

from orderflow.adapters import (options_backfill, options_stream_live, recent_ranges,
                                stream_live)
from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS, FootprintBar
from orderflow.gex import GexTracker
from orderflow.hub import MarketDataHub
from orderflow.gex import TRACKER_PARAMS
from orderflow.options import (ALL_EUR_OPTION_PARENTS, ALL_OPTION_PARENTS, EUR_OPTION_PARENT_GROUPS,
                               OPTION_PARENT_GROUPS, OptionsEngine)
from orderflow.execution import BracketRequest, IBKRExecutor, MT5Executor
from orderflow.filters import short_gamma_fade_veto
from orderflow.guard import AccountGuard, GuardConfig
from orderflow.indicators import AnchoredVWAP
from orderflow.live_exec import ExecutionWorker
from orderflow.risk import DEFAULT_RISK_USD, RiskModel
from orderflow.signals import stack_score
from orderflow.trade import BracketManager, summarize


def previous_weekday(d):
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", action="append", required=True)
    ap.add_argument("--gex", action="store_true", help="options GEX context on MNQ bars")
    ap.add_argument("--options-cache", default=".", help="directory of options .dbn cache")
    ap.add_argument("--risk-usd", type=float, default=DEFAULT_RISK_USD, help="$ risked per trade")
    ap.add_argument("--trigger-threshold", type=int, default=3,
                    help="min |stack_score| to open a paper bracket (uncalibrated)")
    ap.add_argument("--slippage-ticks", type=int, default=1, help="paper fills: ticks against us")
    ap.add_argument("--commission", type=float, default=0.75, help="paper fills: $ per contract per side")
    ap.add_argument("--execute", choices=("paper", "ftmo", "ibkr"), default="paper",
                    help="paper = simulate only; ftmo = MT5 CFDs (creds from env FTMO_LOGIN/"
                         "FTMO_PASSWORD/FTMO_SERVER); ibkr = CME micros via TWS/Gateway")
    ap.add_argument("--account-size", type=float, help="initial balance for the loss limits (ftmo/ibkr)")
    ap.add_argument("--daily-loss-pct", type=float, default=5.0)
    ap.add_argument("--total-loss-pct", type=float, default=10.0)
    ap.add_argument("--news", action="append", default=[],
                    help="news blackout 'HH:MM[:minutes]' CT, repeatable, e.g. --news 07:30:3")
    ap.add_argument("--no-weekend-flat", action="store_true", help="e.g. FTMO Swing accounts")
    ap.add_argument("--ibkr-port", type=int, default=7497, help="7497 TWS paper, 4002 Gateway paper")
    args = ap.parse_args()
    if args.execute != "paper" and not args.account_size:
        ap.error("--account-size is required with --execute ftmo/ibkr")
    if args.gex and not {"MNQ", "M6E"} & set(args.symbol):
        ap.error("--gex needs --symbol MNQ and/or M6E")

    hub = MarketDataHub()
    for s in args.symbol:
        hub.register(INSTRUMENTS[s])

    gex: GexTracker | None = None          # NQ options -> MNQ (feeds risk + veto)
    eur_gex: GexTracker | None = None      # 6E options -> M6E (context only, uncalibrated)
    threads = []
    if args.gex:
        now = datetime.now(timezone.utc)
        day = previous_weekday(now.date()).isoformat()
        replay = (now - timedelta(hours=23)).strftime("%Y-%m-%dT%H:%M:%S")
        for sym, groups, parents in (("MNQ", OPTION_PARENT_GROUPS, ALL_OPTION_PARENTS),
                                     ("M6E", EUR_OPTION_PARENT_GROUPS, ALL_EUR_OPTION_PARENTS)):
            if sym not in args.symbol:
                continue
            eng = OptionsEngine()
            print(f"{sym}: preloading options definitions + statistics for {day} ...")
            options_backfill(eng, day, groups=groups, cache_dir=args.options_cache,
                             schemas=("definition", "statistics"))
            tr = GexTracker(eng, INSTRUMENTS[sym].dbn_symbol, **TRACKER_PARAMS[sym])
            if sym == "MNQ":
                gex = tr
            else:
                eur_gex = tr
            threads.append(threading.Thread(target=options_stream_live, args=(eng, parents),
                                            kwargs={"start": replay}, daemon=True))

    risk = {s: RiskModel(INSTRUMENTS[s], args.risk_usd) for s in args.symbol}
    # seed ATR with the most recent 1-minute bars so stops exist from bar one
    for s, rm in risk.items():
        try:
            end = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
            rm.seed(recent_ranges(INSTRUMENTS[s], end.isoformat(), cache_dir=None))
            print(f"{s}: ATR seeded from recent 1-minute bars: {rm.atr}")
        except Exception as e:  # historical data can lag real time; fall back to warm-up
            print(f"{s}: ATR seed failed ({e}); warming up from live bars")

    worker: ExecutionWorker | None = None
    if args.execute != "paper":
        guard = AccountGuard(GuardConfig(
            args.account_size, args.daily_loss_pct, args.total_loss_pct,
            news_blackouts_ct=[(n[:5], int(n[6:] or 2)) for n in args.news],
            weekend_flat=not args.no_weekend_flat))
        if args.execute == "ftmo":
            def make():
                login = os.environ.get("FTMO_LOGIN")
                return MT5Executor(INSTRUMENTS, login=int(login) if login else None,
                                   password=os.environ.get("FTMO_PASSWORD"),
                                   server=os.environ.get("FTMO_SERVER"))
        else:
            def make():
                return IBKRExecutor(INSTRUMENTS, port=args.ibkr_port)
        worker = ExecutionWorker(make, guard).start()
        print(f"execution: {args.execute} connected; limits daily {args.daily_loss_pct}% / "
              f"total {args.total_loss_pct}% of {args.account_size:,.0f}")

    # paper brackets (always run as a shadow of what the strategy intends): standalone stack_score
    # trigger at a bar close -> entry on the next trade; SL/TP checked on every
    # trade; flat 5 min before each instrument's session end
    mgrs = {s: BracketManager(INSTRUMENTS[s], args.slippage_ticks, args.commission)
            for s in args.symbol}
    rth_vwap = {s: AnchoredVWAP() for s in args.symbol}      # for the short-gamma veto
    flat_at = {s: (datetime.combine(datetime.now().date(), time.fromisoformat(INSTRUMENTS[s].session_end))
                   - timedelta(minutes=5)).time() for s in args.symbol}

    for s, m in mgrs.items():
        @m.on_event
        def on_pos(kind: str, p, s=s) -> None:
            ts = p.entry_ts if kind == "open" else p.exit_ts
            hm = datetime.fromtimestamp(ts / 1e9, CT).strftime("%H:%M:%S")
            if kind == "open":
                print(f"  >> PAPER OPEN  {s} {hm} {'LONG' if p.direction > 0 else 'SHORT'} x{p.contracts}"
                      f" @ {p.entry:g}  SL {p.stop:g}  TP {p.target:g}  [{p.tag}]")
            else:
                print(f"  << PAPER CLOSE {s} {hm} {p.reason} @ {p.exit:g}  ${p.pnl_usd:+,.2f} "
                      f"({p.r_multiple:+.2f}R)   session: {summarize(mgrs[s].closed)}")

    @hub.on_trade
    def on_trade(sym: str, t) -> None:
        m = mgrs[sym]
        now_ct = datetime.fromtimestamp(t.ts / 1e9, CT).time()
        end = time.fromisoformat(INSTRUMENTS[sym].session_end)
        if flat_at[sym] <= now_ct < end:
            m.flatten(t.price, t.ts)
        else:
            m.on_trade(t.price, t.ts)

    @hub.on_bar
    def handle(sym: str, bar: FootprintBar) -> None:
        t = datetime.fromtimestamp(bar.start_ts / 1e9, CT).strftime("%H:%M:%S")
        cfg = INSTRUMENTS[sym]
        note = ""
        ctx = None
        if gex is not None and sym == "MNQ":
            ctx = gex.update(bar.start_ts + cfg.bar_seconds * NS, bar.close)
            note = ("  gex: no model yet" if ctx is None else
                    f"  gex={ctx.total_gex / 1e6:+.0f}M({ctx.regime}) near={ctx.near_gex / 1e6:+.0f}M "
                    f"flip={ctx.zero_gamma or 0:.0f} cw={ctx.call_wall or 0:.0f} "
                    f"pw={ctx.put_wall or 0:.0f} [settle {ctx.settlement_date}, OI {ctx.oi_date}]")
        if eur_gex is not None and sym == "M6E":
            e = eur_gex.update(bar.start_ts + cfg.bar_seconds * NS, bar.close)
            note = ("  fx-opts: no model yet" if e is None else
                    f"  fx-opts: {e.regime} gamma {e.total_gex / 1e6:+.0f}M "
                    f"iv={e.atm_iv or 0:.2%}({e.atm_iv_expiry}) 24h 1sd={e.expected_move_24h or 0:.5f} "
                    f"flip={e.zero_gamma or 0:.5f} cw={e.call_wall or 0:.4f} pw={e.put_wall or 0:.4f}")
        risk[sym].update(bar)
        rp = risk[sym].plan(1, bar.close, ctx.total_gex if ctx is not None else None)
        if rp is not None:
            note += f"  stop={rp.stop_points:g}pt x{rp.contracts} (gex_mult {rp.vol_mult:.2f})"
        score = stack_score(bar, cfg.imbalance_ratio, cfg.stack_depth)
        print(f"{sym} {t}  delta={bar.delta:+d} cvd={bar.cvd:+d} vol={bar.volume} score={score:+d}{note}")
        now_ct = datetime.fromtimestamp(bar.start_ts / 1e9, CT).time()
        in_flat_window = flat_at[sym] <= now_ct < time.fromisoformat(cfg.session_end)
        ts_close = bar.start_ts + cfg.bar_seconds * NS
        if worker is not None:
            worker.tick(ts_close)                   # guard limits + broker-side close bookkeeping
            if in_flat_window:
                worker.flatten(sym, ts_close)
        rth_vwap[sym].update(bar)
        if abs(score) >= args.trigger_threshold and not in_flat_window:
            d = 1 if score > 0 else -1
            veto = short_gamma_fade_veto(d, bar.close, rth_vwap[sym].vwap, ctx.regime if ctx else None)
            if veto:
                print(f"  -- {sym} VETO {veto}")
                return
            plan = risk[sym].plan(d, bar.close, ctx.total_gex if ctx else None)
            tag = f"score {score:+d}" + (f", {ctx.regime} gamma" if ctx else "")
            mgrs[sym].signal(d, plan, tag=tag)
            if worker is not None and plan is not None:
                # venue sizes from the $ risk; SL/TP go as point distances
                worker.signal(BracketRequest(sym, d, args.risk_usd, plan.stop_points,
                                             plan.target_points, bar.close, tag), ts_close)

    # Each instrument has isolated state; handlers are read-only at runtime,
    # so thread-per-instrument is safe here. The options thread shares state
    # with the MNQ bar handler through OptionsEngine.lock. Single asyncio
    # loop comes in Phase 3.
    threads += [threading.Thread(target=stream_live, args=(hub, INSTRUMENTS[s]),
                                 daemon=True) for s in args.symbol]
    for th in threads:
        th.start()
    print("streaming... Ctrl+C to stop")
    try:
        for th in threads:
            th.join()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
