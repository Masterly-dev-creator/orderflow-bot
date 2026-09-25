"""Diagnostic #2: instrument the REAL hub/book pipeline (not raw record
prices) to find which Trade objects produce the anomalous bar highs."""
from dataclasses import replace
from datetime import datetime

import databento as db

from orderflow.adapters import DATASET
from orderflow.config import INSTRUMENTS
from orderflow.core import CT
from orderflow.hub import MarketDataHub, _norm

FIXED_PRICE_SCALE = 1_000_000_000

cfg = replace(INSTRUMENTS["MNQ"], dbn_symbol="MNQZ5")  # 2025-11 data: pinned to that front month
hub = MarketDataHub()
hub.register(cfg)
_, book, agg = hub.instruments["MNQ"]

client = db.Historical()
data = client.timeseries.get_range(
    dataset=DATASET, schema="mbo",
    symbols=[cfg.dbn_symbol], start="2025-11-18T14:30", end="2025-11-18T16:30",
)

last_trade_price = None
for rec in data:
    action = _norm(rec.action)
    side = _norm(rec.side)
    tick = round(float(rec.price) / FIXED_PRICE_SCALE / cfg.tick_size)
    trade = book.apply(action, side, tick, int(rec.size),
                        int(getattr(rec, "order_id", 0) or 0), rec.ts_event)
    if trade is None:
        continue
    trade.price = trade.tick * cfg.tick_size
    if last_trade_price is not None and abs(trade.price - last_trade_price) > 200:
        t = datetime.fromtimestamp(rec.ts_event / 1e9, CT).strftime("%H:%M:%S.%f")
        rec_price = float(rec.price) / FIXED_PRICE_SCALE
        oid = getattr(rec, "order_id", None)
        print(f"{t} CT  action={action} side={side} order_id={oid}  "
              f"trade.price={trade.price:.2f}  raw_rec.price={rec_price:.2f}  "
              f"prev_trade.price={last_trade_price:.2f}  size={trade.size}")
    last_trade_price = trade.price
    agg.on_trade(trade)

print("done")