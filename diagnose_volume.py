"""Diagnostic #5: does our CURRENT (fixed) pipeline's total volume match
the trades schema's total volume? Breaks down where any excess comes from."""
from dataclasses import replace
import databento as db

from orderflow.adapters import DATASET
from orderflow.config import INSTRUMENTS
from orderflow.hub import MarketDataHub, _norm

FIXED_PRICE_SCALE = 1_000_000_000
START, END = "2025-11-18T14:30", "2025-11-18T14:35"  # 5-minute slice

cfg = replace(INSTRUMENTS["MNQ"], dbn_symbol="MNQZ5")  # 2025-11 data: pinned to that front month
client = db.Historical()

# --- ground truth: trades schema total volume ---
trd_data = client.timeseries.get_range(
    dataset=DATASET, schema="trades",
    symbols=[cfg.dbn_symbol], start=START, end=END,
)
trades_total = sum(int(r.size) for r in trd_data)

# --- our pipeline: run the ACTUAL fixed book.apply(), tally what happens to each T ---
hub = MarketDataHub()
hub.register(cfg)
_, book, agg = hub.instruments["MNQ"]

mbo_data = client.timeseries.get_range(
    dataset=DATASET, schema="mbo",
    symbols=[cfg.dbn_symbol], start=START, end=END,
)

kept_f_vol = 0
kept_t_vol = 0
dropped_t_vol = 0
dropped_t_count = 0

for rec in mbo_data:
    action = _norm(rec.action)
    side = _norm(rec.side)
    tick = round(float(rec.price) / FIXED_PRICE_SCALE / cfg.tick_size)
    order_id = int(getattr(rec, "order_id", 0) or 0)
    size = int(rec.size)

    if action == "T":
        if order_id in book.orders:
            dropped_t_vol += size
            dropped_t_count += 1
        else:
            kept_t_vol += size
    elif action == "F":
        if order_id in book.orders:
            kept_f_vol += min(size, book.orders[order_id][2])

    trade = book.apply(action, side, tick, size,
                        order_id, rec.ts_event)
    if trade is not None:
        agg.on_trade(trade)

our_total = kept_t_vol + kept_f_vol

print(f"trades schema total volume:  {trades_total:,}")
print(f"our pipeline total volume:   {our_total:,}  (T kept: {kept_t_vol:,}, F kept: {kept_f_vol:,})")
print(f"T records dropped by dedup:  {dropped_t_count:,} (volume {dropped_t_vol:,})")
print(f"ratio (ours / trades):       {our_total / trades_total:.3f}")