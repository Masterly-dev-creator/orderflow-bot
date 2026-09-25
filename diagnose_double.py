"""Diagnostic #4: correlate raw MBO 'F' fills against the 'trades' schema
for one narrow slice, to determine whether the ~2x volume gap is genuine
double-counting of single executions."""
from dataclasses import replace
from datetime import datetime

import databento as db

from orderflow.adapters import DATASET
from orderflow.config import INSTRUMENTS
from orderflow.core import CT
from orderflow.hub import _norm

FIXED_PRICE_SCALE = 1_000_000_000
cfg = replace(INSTRUMENTS["MNQ"], dbn_symbol="MNQZ5")  # 2025-11 data: pinned to that front month
client = db.Historical()

print("=== MBO 'F' events, 08:30:00-08:31:00 CT ===")
mbo = client.timeseries.get_range(
    dataset=DATASET, schema="mbo",
    symbols=[cfg.dbn_symbol], start="2025-11-18T14:30", end="2025-11-18T14:31",
)
for rec in mbo:
    action = _norm(rec.action)
    if action != "F":
        continue
    side = _norm(rec.side)
    price = float(rec.price) / FIXED_PRICE_SCALE
    t = datetime.fromtimestamp(rec.ts_event / 1e9, CT).strftime("%H:%M:%S.%f")
    oid = getattr(rec, "order_id", None)
    print(f"{t} CT  F  side={side} price={price:.2f} size={rec.size} order_id={oid}")

print("\n=== trades schema, 08:30:00-08:31:00 CT ===")
trd = client.timeseries.get_range(
    dataset=DATASET, schema="trades",
    symbols=[cfg.dbn_symbol], start="2025-11-18T14:30", end="2025-11-18T14:31",
)
for rec in trd:
    side = _norm(rec.side)
    price = float(rec.price) / FIXED_PRICE_SCALE
    t = datetime.fromtimestamp(rec.ts_event / 1e9, CT).strftime("%H:%M:%S.%f")
    print(f"{t} CT  T  side={side} price={price:.2f} size={rec.size}")

print("\ndone")