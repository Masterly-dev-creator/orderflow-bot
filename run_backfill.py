"""Replay historical MBO, print bars, render ASCII footprint, export CSV.

  python run_backfill.py --symbol MNQ --contract MNQZ5 --start 2025-11-18T14:30 --end 2025-11-18T16:30 --out mnq.csv

With --options-day D (MNQ only), each bar also gets GEX context from NQ/MNQ
options definitions + statistics of UTC day D (cached .dbn, ~$0.28 if not).
Point-in-time: use the trading day BEFORE the replay -- that gives D's
settlements and D-1's OI, which is what the next session starts with (D's
own OI only arrives ~23:09 CT, in the next day's file, and is not loaded).
"""
import argparse
import csv
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

from orderflow.adapters import backfill, options_backfill, recent_ranges
from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS, FootprintBar
from orderflow.gex import GexTracker
from orderflow.hub import MarketDataHub
from orderflow.filters import short_gamma_fade_veto
from orderflow.indicators import AnchoredVWAP, SessionVWAP
from orderflow.options import OptionsEngine
from orderflow.risk import DEFAULT_RISK_USD, RiskModel
from orderflow.trade import BracketManager, summarize
from orderflow.signals import (
    level_imbalances, stacked_imbalances, stack_score,
    detect_divergence, combined_triggers,
)


def px(tick: int, tick_size: float) -> str:
    d = max(0, -Decimal(str(tick_size)).as_tuple().exponent)
    return f"{tick * tick_size:.{d}f}"


def render_footprint(bar: FootprintBar, tick_size: float, top: int = 14) -> str:
    """Heaviest price levels, bid vs ask ASCII bars — eyeball-check imbalances
    and validate against a NinjaTrader/Sierra footprint of the same window."""
    rows = sorted(bar.levels.items(), key=lambda kv: -kv[1].total)[:top]
    rows.sort(key=lambda kv: kv[0], reverse=True)
    width = max((lv.total for _, lv in rows), default=1)
    lines = [f"  {'BID':>8} {'':40} | {'price':>10} | {'':40} {'ASK':<8}"]
    for tick, lv in rows:
        b = "#" * round(40 * lv.bid_vol / width)
        a = "#" * round(40 * lv.ask_vol / width)
        lines.append(f"  {lv.bid_vol:>8} {b:<40} | {px(tick, tick_size):>10} | {a:>40} {lv.ask_vol:<8}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", required=True, choices=sorted(INSTRUMENTS))
    ap.add_argument("--start", required=True, help="e.g. 2025-11-18T14:30 (UTC)")
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", default="bars.csv")
    ap.add_argument("--swing-lookback", type=int, default=3,
                     help="bars on each side required to confirm a swing high/low (uncalibrated)")
    ap.add_argument("--trigger-threshold", type=int, default=3,
                     help="min |stack_score| for a standalone trigger (uncalibrated)")
    ap.add_argument("--contract", help="override the config's live contract for older data, "
                                       "e.g. MNQZ5 for 2025 sessions")
    ap.add_argument("--options-day", help="UTC day of NQ options data for GEX, e.g. 2025-11-21 (MNQ only)")
    ap.add_argument("--options-cache", default=".", help="directory of options .dbn cache")
    ap.add_argument("--risk-usd", type=float, default=DEFAULT_RISK_USD, help="$ risked per trade")
    ap.add_argument("--stop-atr", type=float, default=1.5, help="stop = N x ATR x GEX mult (uncalibrated)")
    ap.add_argument("--target-atr", type=float, default=2.0, help="target = N x ATR x GEX mult (uncalibrated)")
    ap.add_argument("--slippage-ticks", type=int, default=1, help="paper fills: ticks against us on entry/stop/flatten")
    ap.add_argument("--commission", type=float, default=0.75, help="paper fills: $ per contract per side")
    ap.add_argument("--trades-out", default=None, help="CSV of paper trades (default: <out>_trades.csv)")
    args = ap.parse_args()

    cfg = INSTRUMENTS[args.symbol]
    if args.contract:
        cfg = replace(cfg, dbn_symbol=args.contract)
    hub = MarketDataHub()
    hub.register(cfg)
    vwap = SessionVWAP()

    gex: GexTracker | None = None
    if args.options_day:
        if args.symbol != "MNQ":
            ap.error("--options-day needs an NQ-family symbol (MNQ)")
        eng = OptionsEngine()
        options_backfill(eng, args.options_day, cache_dir=args.options_cache,
                         schemas=("definition", "statistics"))
        gex = GexTracker(eng, cfg.dbn_symbol)

    risk = RiskModel(cfg, args.risk_usd, stop_atr=args.stop_atr, target_atr=args.target_atr)
    # the replay starts cold: seed ATR with the 1-minute bars just before it
    seed = recent_ranges(cfg, args.start + ("" if len(args.start) > 16 else ":00+00:00"))
    risk.seed(seed)
    print(f"ATR seeded from {len(seed)} ohlcv-1m bars before {args.start}: {risk.atr}")

    # paper brackets: standalone stack_score trigger at a bar close -> entry on
    # the next trade, exits on every trade (divergence-confirmed triggers need
    # future bars, so they cannot be traded live and are not traded here)
    mgr = BracketManager(cfg, args.slippage_ticks, args.commission)
    rth_vwap = AnchoredVWAP()                  # 08:30 CT anchor, for the short-gamma veto
    vetoed: list[str] = []
    last_px: list = [None, 0]

    @hub.on_trade
    def on_trade(sym: str, t) -> None:
        last_px[0], last_px[1] = t.price, t.ts
        mgr.on_trade(t.price, t.ts)

    @mgr.on_event
    def on_pos(kind: str, p) -> None:
        ts = p.entry_ts if kind == "open" else p.exit_ts
        hm = datetime.fromtimestamp(ts / 1e9, CT).strftime("%H:%M:%S")
        if kind == "open":
            print(f"    >> OPEN  {hm} {'LONG' if p.direction > 0 else 'SHORT'} x{p.contracts} @ {p.entry:g}"
                  f"  SL {p.stop:g}  TP {p.target:g}  [{p.tag}]")
        else:
            print(f"    << CLOSE {hm} {p.reason:<7} @ {p.exit:g}  ${p.pnl_usd:+,.2f} ({p.r_multiple:+.2f}R)")

    rows: list[list] = []
    all_bars: list[FootprintBar] = []
    bar_risk: list[tuple[float | None, float | None]] = []   # (ATR, total GEX) per bar
    last_bar: list[FootprintBar] = []

    agree = 0
    disagree = 0
    neutral = 0

    @hub.on_bar
    def handle(sym: str, bar: FootprintBar) -> None:
        nonlocal agree, disagree, neutral
        vwap.update(bar)
        imb = level_imbalances(bar, cfg.imbalance_ratio)
        stacks = stacked_imbalances(bar, cfg.imbalance_ratio, cfg.stack_depth)
        score = stack_score(bar, cfg.imbalance_ratio, cfg.stack_depth)
        n_buy = sum(1 for v in imb.values() if v == "buy")
        n_sell = sum(1 for v in imb.values() if v == "sell")

        if score != 0 and bar.delta != 0:
            same_sign = (score > 0) == (bar.delta > 0)
            if same_sign:
                agree += 1
            else:
                disagree += 1
        else:
            neutral += 1

        t = datetime.fromtimestamp(bar.start_ts / 1e9, CT).strftime("%H:%M:%S")
        stack_note = ""
        if stacks:
            stack_note = "  STACKS: " + ", ".join(
                f"{px(lo, cfg.tick_size)}-{px(hi, cfg.tick_size)}({d})" for lo, hi, d in stacks)
        ctx = gex.update(bar.start_ts + cfg.bar_seconds * NS, bar.close) if gex else None
        gex_note = ""
        if ctx is not None:
            gex_note = (f"  gex={ctx.total_gex / 1e6:+.0f}M({ctx.regime}) "
                        f"flip={ctx.zero_gamma or 0:.0f} cw={ctx.call_wall or 0:.0f} "
                        f"pw={ctx.put_wall or 0:.0f}")
        risk.update(bar)
        g_usd = ctx.total_gex if ctx is not None else None
        rp = risk.plan(1, bar.close, g_usd)          # symmetric: direction only flips sides
        risk_note = (f"  stop={rp.stop_points:g}pt x{rp.contracts} (atr={rp.atr:.2f} "
                     f"gex_mult={rp.vol_mult:.2f})" if rp else "")
        print(f"{sym} {t}  O={bar.open:g} H={bar.high:g} L={bar.low:g} C={bar.close:g} "
              f"delta={bar.delta:+d} cvd={bar.cvd:+d} vol={bar.volume} "
              f"vwap={vwap.vwap:.2f}  imb: buy={n_buy} sell={n_sell}  score={score:+d}"
              f"{gex_note}{risk_note}{stack_note}")
        last_bar.clear(), last_bar.append(bar)
        all_bars.append(bar)
        bar_risk.append((risk.atr, g_usd))
        rth_vwap.update(bar)
        if abs(score) >= args.trigger_threshold:
            d = 1 if score > 0 else -1
            veto = short_gamma_fade_veto(d, bar.close, rth_vwap.vwap, ctx.regime if ctx else None)
            if veto:
                if mgr.flat:
                    vetoed.append(veto)
                    print(f"    -- VETO {veto}")
            else:
                mgr.signal(d, risk.plan(d, bar.close, g_usd),
                           tag=f"score {score:+d}" + (f", {ctx.regime} gamma" if ctx else ""))
        rows.append([sym, datetime.fromtimestamp(bar.start_ts / 1e9, timezone.utc).isoformat(),
                     bar.open, bar.high, bar.low, bar.close, bar.delta,
                     bar.cvd, bar.volume, len(bar.levels), bar.best_bid, bar.best_ask,
                     vwap.vwap, vwap.lower_1sd, vwap.upper_1sd, vwap.lower_2sd, vwap.upper_2sd,
                     n_buy, n_sell, len(stacks), score]
                    + ([None] * 5 if rp is None else
                       [rp.atr, rp.vol_mult, rp.stop_points, rp.target_points, rp.contracts])
                    + ([] if gex is None else
                       [None] * 6 if ctx is None else
                       [ctx.total_gex, ctx.near_gex, ctx.regime, ctx.zero_gamma,
                        ctx.call_wall, ctx.put_wall]))

    n = backfill(hub, cfg, args.start, args.end)
    if last_px[0] is not None:
        mgr.flatten(last_px[0], last_px[1])          # window end
    print(f"\n{n:,} MBO records -> {len(rows)} bars")
    print(f"paper brackets: {summarize(mgr.closed)}   ({len(vetoed)} entries vetoed while flat)")
    for tag in ("short gamma", "long gamma"):
        sub = [p for p in mgr.closed if tag in p.tag]
        if sub:
            print(f"   {tag}: {summarize(sub)}")
    trades_out = args.trades_out or args.out.rsplit(".", 1)[0] + "_trades.csv"
    with open(trades_out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "direction", "contracts", "entry_utc", "entry", "stop", "target",
                    "exit_utc", "exit", "reason", "pnl_usd", "r_multiple", "tag"])
        for p in mgr.closed:
            w.writerow([p.symbol, p.direction, p.contracts,
                        datetime.fromtimestamp(p.entry_ts / 1e9, timezone.utc).isoformat(),
                        p.entry, p.stop, p.target,
                        datetime.fromtimestamp(p.exit_ts / 1e9, timezone.utc).isoformat(),
                        p.exit, p.reason, round(p.pnl_usd, 2), round(p.r_multiple, 3), p.tag])
    print(f"paper trades -> {trades_out}")
    total_scored = agree + disagree
    if total_scored:
        print(f"stack_score vs delta sign: {agree}/{total_scored} agree "
              f"({100*agree/total_scored:.1f}%), {disagree} disagree, {neutral} neutral/skipped")

    divergences = detect_divergence(all_bars, lookback=args.swing_lookback)
    print(f"\n{len(divergences)} delta divergence(s) detected (swing lookback={args.swing_lookback}):")
    for d in divergences:
        t = datetime.fromtimestamp(all_bars[d.bar_index].start_ts / 1e9, CT).strftime("%H:%M:%S")
        print(f"  {d.kind:8s} @ {t}  price {d.price_a:g} -> {d.price_b:g}  "
              f"cvd {d.cvd_a:+d} -> {d.cvd_b:+d}")

    triggers = combined_triggers(all_bars, cfg.imbalance_ratio, cfg.stack_depth,
                                  args.swing_lookback, args.trigger_threshold)
    confirmed = [t for t in triggers if t.divergence is not None]
    standalone = [t for t in triggers if t.divergence is None]
    print(f"\n{len(triggers)} combined trigger(s) "
          f"({len(confirmed)} divergence-confirmed, {len(standalone)} standalone stack_score):")
    for t in triggers:
        b = all_bars[t.bar_index]
        bar_t = datetime.fromtimestamp(b.start_ts / 1e9, CT).strftime("%H:%M:%S")
        tag = "***" if t.divergence is not None else "   "
        atr, g_usd = bar_risk[t.bar_index]
        rp = risk.plan_at(atr, 1 if t.kind == "bullish" else -1, b.close, g_usd)
        plan = ("  plan: ATR warming up" if rp is None else
                f"  plan: entry {b.close:g} stop {rp.stop:g} target {rp.target:g} "
                f"({rp.stop_points:g}/{rp.target_points:g}pt, x{rp.contracts} = ${rp.risk_usd:.0f} risk, "
                f"gex_mult {rp.vol_mult:.2f})")
        print(f"  {tag} {t.kind:8s} @ {bar_t}  {t.reason}{plan}")

    if last_bar:
        print(f"\nfootprint, last bar ({cfg.symbol}):\n{render_footprint(last_bar[0], cfg.tick_size)}")

    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["symbol", "bar_start_utc", "open", "high", "low", "close",
                    "delta", "cvd", "volume", "levels", "best_bid", "best_ask",
                    "vwap", "vwap_lower_1sd", "vwap_upper_1sd", "vwap_lower_2sd", "vwap_upper_2sd",
                    "imb_buy_count", "imb_sell_count", "stack_count", "stack_score",
                    "atr", "gex_vol_mult", "stop_points", "target_points", "contracts"]
                   + ([] if gex is None else
                      ["gex_total", "gex_near", "gex_regime", "gex_zero_gamma",
                       "gex_call_wall", "gex_put_wall"]))
        w.writerows(rows)
    print(f"bars -> {args.out}")

    _, book, _ = hub.instruments[cfg.symbol]
    bb, ba = book.best_bid(), book.best_ask()
    print(f"final book: bid {px(bb, cfg.tick_size) if bb else '-'} / "
          f"ask {px(ba, cfg.tick_size) if ba else '-'}")


if __name__ == "__main__":
    main()