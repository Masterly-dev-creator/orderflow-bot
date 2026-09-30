"""Save FTMO daily bars + cost info for the Turtle test -> calibration/turtle_d1/.
Read-only on MT5; one symbol at a time, 3000 bars max (asking for more than a
symbol has makes the terminal wait on a history download).

  py fetch_ftmo_d1.py
"""
import csv
import json
import os

import MetaTrader5 as mt5

SYMBOLS = ["US100.cash", "US500.cash", "US30.cash", "GER40.cash", "UK100.cash", "JP225.cash", "AUS200.cash",
           "EU50.cash", "HK50.cash", "XAUUSD", "XAGUSD", "XPTUSD", "XCUUSD", "USOIL.cash", "UKOIL.cash",
           "NATGAS.cash", "HEATOIL.c", "CORN.c", "WHEAT.c", "SOYBEAN.c", "COFFEE.c", "COCOA.c", "COTTON.c",
           "SUGAR.c", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"]
OUT = "calibration/turtle_d1"


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    if not mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe"):
        raise SystemExit(mt5.last_error())
    meta = {}
    for s in SYMBOLS:
        mt5.symbol_select(s, True)
        r = mt5.copy_rates_from_pos(s, mt5.TIMEFRAME_D1, 0, 3000)
        i = mt5.symbol_info(s)
        if r is None or len(r) == 0 or i is None:
            print(f"{s:<12} no data {mt5.last_error()}", flush=True)
            continue
        with open(f"{OUT}/{s}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time", "open", "high", "low", "close", "spread_pts"])
            for x in r:
                w.writerow([int(x["time"]), x["open"], x["high"], x["low"], x["close"], int(x["spread"])])
        meta[s] = dict(point=i.point, digits=i.digits, spread=i.spread, swap_long=i.swap_long,
                       swap_short=i.swap_short, swap_mode=i.swap_mode, swap_3day=i.swap_rollover3days,
                       tick_size=i.trade_tick_size, tick_value=i.trade_tick_value,
                       contract_size=i.trade_contract_size, currency_profit=i.currency_profit)
        print(f"{s:<12}{len(r):>5} days  spread {i.spread} pts  swap L/S {i.swap_long}/{i.swap_short} mode {i.swap_mode}",
              flush=True)
    json.dump(meta, open(f"{OUT}/meta.json", "w"), indent=1)


if __name__ == "__main__":
    main()
