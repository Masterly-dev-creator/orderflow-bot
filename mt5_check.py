"""Check the MT5 terminal before trading through it (FundedNext, FTMO, any
MT5 broker). Read-only: places no orders.

  py mt5_check.py                      account + candidate symbols
  py mt5_check.py --symbols MNQ=NDX100 also size a sample MNQ trade on NDX100

Needs the MT5 terminal running and logged in (the password is typed into
MT5, never here), and "Algo Trading" switched on in its toolbar.

Prints the account (login, server, balance, whether algo trading is allowed)
and, for the index / gold / euro CFDs the bot maps MNQ / MES / MGC / M6E to,
every matching symbol with its tick size, tick value, lot limits and
spread, then the lots a $300-risk 40-point stop would get. Use the names it
shows in --mt5-symbols / -Mt5Symbols.
"""
import argparse

from orderflow.execution import lots_for_risk
from run_webhook import parse_symbol_map

PATTERNS = {                     # substrings that identify each market's CFD
    "MNQ": ("100", "NAS", "NDX", "USTEC", "USTECH"),
    "MES": ("500", "SPX", "SP5"),
    "MGC": ("XAUUSD", "GOLD"),
    "M6E": ("EURUSD",),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="", help="mapping to test, e.g. MNQ=NDX100")
    ap.add_argument("--path", default="", help="terminal64.exe to use when several MT5s are installed")
    ap.add_argument("--risk-usd", type=float, default=300.0)
    ap.add_argument("--stop-points", type=float, default=40.0)
    args = ap.parse_args()

    import MetaTrader5 as mt5  # noqa: N813
    if not mt5.initialize(**({"path": args.path} if args.path else {})):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()} -- is the terminal open and logged in?")
    try:
        a, t = mt5.account_info(), mt5.terminal_info()
        print(f"account {a.login} on {a.server} ({a.company})  balance {a.balance:,.2f} {a.currency}  "
              f"equity {a.equity:,.2f}  leverage 1:{a.leverage}")
        print(f"algo trading: terminal {'ON' if t.trade_allowed else 'OFF -- press Algo Trading'}, "
              f"account {'allowed' if a.trade_expert else 'NOT allowed'}")

        names = [s.name for s in (mt5.symbols_get() or [])]
        for key, pats in PATTERNS.items():
            hits = [n for n in names if any(p in n.upper() for p in pats)]
            print(f"\n{key}: {len(hits)} candidate(s)")
            for n in hits[:12]:
                mt5.symbol_select(n, True)
                i = mt5.symbol_info(n)
                if i:
                    print(f"  {n:<16} tick {i.trade_tick_size:g} = {i.trade_tick_value:g} {a.currency}/lot  "
                          f"lots {i.volume_min:g}-{i.volume_max:g} step {i.volume_step:g}  "
                          f"spread {i.spread} pts  {i.description}")

        if args.symbols:
            mapping = parse_symbol_map(args.symbols)
            for key in (t.partition("=")[0].strip().upper() for t in args.symbols.split(",") if t.strip()):
                name = mapping[key]
                if not mt5.symbol_select(name, True) or (i := mt5.symbol_info(name)) is None:
                    print(f"\n{key}={name}: NOT FOUND on this server")
                    continue
                lots = lots_for_risk(args.risk_usd, args.stop_points, i.trade_tick_size, i.trade_tick_value,
                                     i.volume_min, i.volume_step, i.volume_max)
                loss = lots * args.stop_points / i.trade_tick_size * i.trade_tick_value
                print(f"\n{key}={name}: ${args.risk_usd:.0f} risk, {args.stop_points:g}-pt stop -> "
                      f"{lots:g} lots (loses {loss:,.2f} {a.currency} at the stop)")
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
