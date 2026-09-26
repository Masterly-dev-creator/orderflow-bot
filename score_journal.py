"""Score the webhook journal: how would every accepted alert have played out?

  python score_journal.py                          # calibration/webhook_journal.csv
  python score_journal.py --journal path.csv --since 2026-10-01

For each accepted buy/sell alert (one position per symbol at a time, later
alerts on the same symbol are skipped while a scored position is open):
  entry   first 1-min bar that OPENS at/after the alert time, + 1 tick
          slippage; stop / target re-anchored to that fill using the
          alert's stop / target distances
  exit    stop or target (stop first if one bar touches both -- the same
          conservative rule as every backtest), a later "flat" alert on that
          symbol (next bar open), or 14:55 CT (next day's if the alert came
          after 14:55)
  size    $300 risk (--risk-usd), floor contracts, max 10; $0.75/side
Bars: Databento ohlcv-1m, front month (continuous <ROOT>.v.0), cached in
calibration/ -- a month of one symbol costs well under $1. Only fully
available data is scored; alerts too recent for the historical feed are
reported as pending.
"""
import argparse
import bisect
import csv
import os
import statistics as st
from datetime import datetime, time, timedelta, timezone

from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS
from orderflow.risk import RiskPlan
from orderflow.trade import BracketManager

MIN = 60 * NS


def load_alerts(path: str, since: str | None):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            if r["status"] != "accepted" or (since and r["received_utc"][:10] < since):
                continue
            ts = int(datetime.fromisoformat(r["received_utc"]).timestamp()) * NS
            rows.append(dict(ts=ts, symbol=r["symbol"], action=r["action"], id=r["alert_id"],
                             stop_points=float(r["stop_points"] or 0), target_points=float(r["target_points"] or 0),
                             price=float(r["price"] or 0), strategy=r["strategy"]))
    return sorted(rows, key=lambda x: x["ts"])


def fetch_bars(root: str, a: datetime, b: datetime):
    """ohlcv-1m for <root>.v.0 over [a, b), cached; returns (records, index)."""
    import databento as db
    from orderflow.adapters import fetch_to_cache
    client = db.Historical()
    avail = client.metadata.get_dataset_range(dataset="GLBX.MDP3")["end"]
    end = min(b, datetime.fromisoformat(str(avail).replace("Z", "+00:00")))
    if end <= a:
        return [], [], end
    path = f"calibration/ohlcv1m_{root}.v.0_{a:%Y%m%d%H%M}_{end:%Y%m%d%H%M}.dbn"
    if not os.path.exists(path):
        fetch_to_cache(client, path, dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous",
                       symbols=[f"{root}.v.0"], start=a.isoformat(), end=end.isoformat())
    recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                   for r in db.DBNStore.from_file(path)})
    return recs, [r[0] for r in recs], end


def flat_time(ts: int) -> int:
    """14:55 CT on the alert's day, or the next weekday's if already past it."""
    dt = datetime.fromtimestamp(ts / NS, CT)
    t = datetime.combine(dt.date(), time(14, 55), tzinfo=CT)
    while t <= dt or t.weekday() >= 5:
        t = datetime.combine(t.date() + timedelta(days=1), time(14, 55), tzinfo=CT)
    return int(t.timestamp()) * NS


def score_symbol(alerts, recs, idx, cfg, risk_usd, data_end_ns):
    out, pending, busy_until = [], [], -1
    flats = [a["ts"] for a in alerts if a["action"] == "flat"]
    for a in alerts:
        if a["action"] == "flat" or a["ts"] < busy_until:
            continue
        i = bisect.bisect_left(idx, a["ts"])             # first bar opening at/after the alert
        end_ns = flat_time(a["ts"])
        if i >= len(recs) or end_ns > data_end_ns:
            pending.append(a)
            continue
        d = 1 if a["action"] == "buy" else -1
        sp = round(a["stop_points"] / cfg.tick_size) * cfg.tick_size
        tp = round(a["target_points"] / cfg.tick_size) * cfg.tick_size
        n = min(int(risk_usd // (sp * cfg.point_value)), 10) if sp > 0 else 0
        if n <= 0 or tp <= 0:
            out.append(dict(a, result="skipped (stop too wide for risk)", r=None, pnl=0.0, contracts=0))
            continue
        m = BracketManager(cfg, 1, 0.75)
        o = recs[i][1]
        m.fill_now(d, RiskPlan(d, o, o - d * sp, o + d * tp, sp, tp, n, n * sp * cfg.point_value, 0.0, 1.0),
                   o, recs[i][0])
        nxt_flat = next((f for f in flats if f > a["ts"]), None)
        for ts, op, h, l, c in recs[i:]:
            if nxt_flat is not None and ts >= nxt_flat:
                m.flatten(op, ts)
                break
            if ts >= end_ns:
                m.flatten(op, ts)
                break
            if m.on_bar(op, h, l, ts) is not None:
                break
        if m.position is not None:                      # ran out of bars (should not happen)
            m.flatten(recs[-1][4], recs[-1][0])
        p = m.closed[-1]
        busy_until = p.exit_ts
        out.append(dict(a, result=p.reason, r=p.r_multiple, pnl=p.pnl_usd, contracts=p.contracts,
                        entry=p.entry, exit=p.exit, exit_ts=p.exit_ts))
    return out, pending


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", default="calibration/webhook_journal.csv")
    ap.add_argument("--since", help="YYYY-MM-DD, score alerts received on/after this date")
    ap.add_argument("--risk-usd", type=float, default=300.0)
    ap.add_argument("--out", default="calibration/webhook_scored.csv")
    args = ap.parse_args()
    if not os.path.exists(args.journal):
        raise SystemExit(f"no journal at {args.journal} yet -- run run_webhook.py first")
    alerts = load_alerts(args.journal, args.since)
    if not alerts:
        raise SystemExit("no accepted alerts to score")
    scored, pending = [], []
    for sym in sorted({a["symbol"] for a in alerts}):
        sub = [a for a in alerts if a["symbol"] == sym]
        a0 = datetime.fromtimestamp(sub[0]["ts"] / NS, timezone.utc).replace(second=0, microsecond=0)
        b0 = datetime.fromtimestamp(flat_time(sub[-1]["ts"]) / NS, timezone.utc) + timedelta(minutes=5)
        recs, idx, data_end = fetch_bars(sym, a0, b0)
        s, p = score_symbol(sub, recs, idx, INSTRUMENTS[sym], args.risk_usd, int(data_end.timestamp()) * NS)
        scored += s
        pending += p
    trades = [t for t in scored if t["r"] is not None]
    print(f"{'received (CT)':<17}{'sym':<5}{'side':<5}{'qty':>4}{'entry':>11}{'exit':>11}  {'result':<8}{'R':>7}{'$':>9}")
    for t in sorted(scored, key=lambda x: x["ts"]):
        when = datetime.fromtimestamp(t["ts"] / NS, CT).strftime("%Y-%m-%d %H:%M")
        if t["r"] is None:
            print(f"{when:<17}{t['symbol']:<5}{t['action']:<5}  -- {t['result']}")
            continue
        print(f"{when:<17}{t['symbol']:<5}{t['action']:<5}{t['contracts']:>4}{t['entry']:>11.2f}{t['exit']:>11.2f}"
              f"  {t['result']:<8}{t['r']:>+7.2f}{t['pnl']:>+9.2f}")
    if trades:
        rs = [t["r"] for t in trades]
        eq, peak, dd = 0.0, 0.0, 0.0
        for t in sorted(trades, key=lambda x: x["ts"]):
            eq += t["pnl"]
            peak = max(peak, eq)
            dd = min(dd, eq - peak)
        print(f"\n{len(trades)} trades  win {100 * sum(r > 0 for r in rs) / len(rs):.0f}%  avg {st.mean(rs):+.3f}R  "
              f"net ${sum(t['pnl'] for t in trades):+,.2f}  max drawdown ${dd:,.2f}")
        if len(trades) < 30:
            print(f"(only {len(trades)} trades -- too few to judge; the backtests used a 30-trade minimum)")
    if pending:
        print(f"{len(pending)} alert(s) pending: too recent for the historical data feed, re-run later")
    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["received_utc", "alert_id", "symbol", "action", "strategy", "contracts", "entry", "exit",
                    "result", "r_multiple", "pnl_usd"])
        for t in sorted(scored, key=lambda x: x["ts"]):
            w.writerow([datetime.fromtimestamp(t["ts"] / NS, timezone.utc).isoformat(), t["id"], t["symbol"],
                        t["action"], t["strategy"], t.get("contracts", 0), t.get("entry", ""), t.get("exit", ""),
                        t["result"], "" if t["r"] is None else round(t["r"], 3), round(t["pnl"], 2)])
    print(f"scored -> {args.out}")


if __name__ == "__main__":
    main()
