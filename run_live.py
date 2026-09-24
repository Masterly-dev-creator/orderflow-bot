"""Live streams, one thread per instrument. Validation/paper only at this stage.
  python run_live.py --symbol MNQ --symbol MGC
  python run_live.py --symbol MNQ --gex      # + NQ/MNQ options GEX per MNQ bar

--gex: preloads the previous weekday's option definitions + statistics via
Historical (cached .dbn, ~$0.28 the first time per day), then streams option
definition/statistics/tbbo live with a 23h intraday replay so today's OI
(~23:09 CT) and settlements (~15:05 CT) are picked up. The live options
path has NOT been run against the gateway yet -- see adapters.py.
"""
import argparse
import threading
from datetime import datetime, time, timedelta, timezone

from orderflow.adapters import (options_backfill, options_stream_live, recent_ranges,
                                stream_live)
from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS, FootprintBar
from orderflow.gex import GexTracker
from orderflow.hub import MarketDataHub
from orderflow.options import OptionsEngine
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
    args = ap.parse_args()
    if args.gex and "MNQ" not in args.symbol:
        ap.error("--gex needs --symbol MNQ")

    hub = MarketDataHub()
    for s in args.symbol:
        hub.register(INSTRUMENTS[s])

    gex: GexTracker | None = None
    threads = []
    if args.gex:
        eng = OptionsEngine()
        now = datetime.now(timezone.utc)
        day = previous_weekday(now.date()).isoformat()
        print(f"preloading options definitions + statistics for {day} ...")
        options_backfill(eng, day, cache_dir=args.options_cache,
                         schemas=("definition", "statistics"))
        gex = GexTracker(eng, INSTRUMENTS["MNQ"].dbn_symbol)
        replay = (now - timedelta(hours=23)).strftime("%Y-%m-%dT%H:%M:%S")
        threads.append(threading.Thread(target=options_stream_live, args=(eng,),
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

    # paper brackets (no orders are sent anywhere): standalone stack_score
    # trigger at a bar close -> entry on the next trade; SL/TP checked on every
    # trade; flat 5 min before each instrument's session end
    mgrs = {s: BracketManager(INSTRUMENTS[s], args.slippage_ticks, args.commission)
            for s in args.symbol}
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
        risk[sym].update(bar)
        rp = risk[sym].plan(1, bar.close, ctx.total_gex if ctx is not None else None)
        if rp is not None:
            note += f"  stop={rp.stop_points:g}pt x{rp.contracts} (gex_mult {rp.vol_mult:.2f})"
        score = stack_score(bar, cfg.imbalance_ratio, cfg.stack_depth)
        print(f"{sym} {t}  delta={bar.delta:+d} cvd={bar.cvd:+d} vol={bar.volume} score={score:+d}{note}")
        now_ct = datetime.fromtimestamp(bar.start_ts / 1e9, CT).time()
        in_flat_window = flat_at[sym] <= now_ct < time.fromisoformat(cfg.session_end)
        if abs(score) >= args.trigger_threshold and not in_flat_window:
            d = 1 if score > 0 else -1
            mgrs[sym].signal(d, risk[sym].plan(d, bar.close, ctx.total_gex if ctx else None),
                             tag=f"score {score:+d}" + (f", {ctx.regime} gamma" if ctx else ""))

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
