"""One-off diagnostic: find which raw MBO record(s) produced the outlier
highs seen in the first backfill (09:14, 09:52, 10:10 CT on 2025-11-18)."""
from dataclasses import replace
from datetime import datetime
import databento as db

from orderflow.adapters import DATASET
from orderflow.config import INSTRUMENTS
from orderflow.core import CT

FIXED_PRICE_SCALE = 1_000_000_000

cfg = replace(INSTRUMENTS["MNQ"], dbn_symbol="MNQZ5")  # 2025-11 data: pinned to that front month
client = db.Historical()
data = client.timeseries.get_range(
    dataset=DATASET, schema="mbo",
    symbols=[cfg.dbn_symbol], start="2025-11-18T14:30", end="2025-11-18T16:30",
)

last_price = None
for rec in data:
    action = str(getattr(rec.action, "value", rec.action))[:1].upper()
    if action not in ("F", "T"):
        continue
    price = float(rec.price) / FIXED_PRICE_SCALE
    if last_price is not None and abs(price - last_price) > 200:
        t = datetime.fromtimestamp(rec.ts_event / 1e9, CT).strftime("%H:%M:%S.%f")
        side = getattr(rec.side, "value", rec.side)
        oid = getattr(rec, "order_id", None)
        print(f"{t} CT  action={action} side={side} price={price:.2f} "
              f"size={rec.size} order_id={oid}  (prev trade price={last_price:.2f})")
    last_price = price

print("done")