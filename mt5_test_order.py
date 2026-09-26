"""One minimum-size round trip through the bot's own MT5 order code, to prove
the live path works before trusting it with alerts. Places a REAL order on
whatever account the terminal is logged into (use a trial / demo).

  py mt5_test_order.py --path "C:\\Program Files\\FTMO Global Markets MT5 Terminal\\terminal64.exe"
  py mt5_test_order.py --path ... --confirm        actually send it

Buys 0.01 lot of the MNQ mapping (default US100.cash) with a 40-point stop
and 80-point target attached (about $0.40 at risk on US100.cash), checks the
position exists with its SL/TP, waits a few seconds, closes it with the
bot's flatten(), and prints what happened. Refuses to send when the market
looks closed (last tick older than 2 minutes).
"""
import argparse
import time

from orderflow.config import INSTRUMENTS
from orderflow.execution import BracketRequest, MT5Executor
from run_webhook import parse_symbol_map


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default="", help="terminal64.exe of the MT5 to use")
    ap.add_argument("--symbols", default="MNQ=US100.cash")
    ap.add_argument("--hold", type=float, default=5.0, help="seconds to hold before closing")
    ap.add_argument("--confirm", action="store_true", help="really send the order")
    args = ap.parse_args()

    ex = MT5Executor(INSTRUMENTS, parse_symbol_map(args.symbols), path=args.path or None)
    mt5, sym = ex.mt5, ex.symbols["MNQ"]
    info, tick = mt5.symbol_info(sym), mt5.symbol_info_tick(sym)
    if info is None or tick is None:
        raise SystemExit(f"{sym}: no symbol info / tick")
    age = time.time() - tick.time
    print(f"{sym}: bid {tick.bid} ask {tick.ask}, last tick {age / 60:.1f} min ago, "
          f"min lot {info.volume_min}, $/point/lot {info.trade_tick_value / info.trade_tick_size:g}")
    if age > 120:
        raise SystemExit("market looks closed (no tick for 2+ minutes) -- nothing sent")
    stop_pts, tgt_pts = 40.0, 80.0
    risk = info.volume_min * stop_pts * info.trade_tick_value / info.trade_tick_size * 1.2   # sizes to min lot
    if not args.confirm:
        print(f"dry: would buy {info.volume_min} lot with SL -{stop_pts:g} / TP +{tgt_pts:g} points "
              f"(~${risk / 1.2:.2f} at risk). Add --confirm to send.")
        return

    r = ex.open_bracket(BracketRequest("MNQ", 1, risk, stop_pts, tgt_pts, tick.ask, "test order"))
    print(f"open_bracket -> ok={r.ok} lots={r.quantity} entry={r.entry} sl={r.stop} tp={r.target} "
          f"order={r.order_id} {r.message}")
    if not r.ok:
        raise SystemExit("order rejected -- see message above")
    pos = ex._positions("MNQ")
    for p in pos:
        print(f"position #{p.ticket}: {p.volume} lot @ {p.price_open}  SL {p.sl}  TP {p.tp}")
    if not pos:
        print("WARNING: no position found after the fill")
    time.sleep(args.hold)
    ex.flatten("MNQ")
    time.sleep(1)
    left = ex.position("MNQ")
    print(f"after flatten: position {left} lots -> {'CLOSED, test passed' if left == 0 else 'STILL OPEN, close it in MT5'}")
    a = mt5.account_info()
    print(f"balance {a.balance:,.2f}  equity {a.equity:,.2f}")


if __name__ == "__main__":
    main()
