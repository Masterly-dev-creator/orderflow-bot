"""Diagnostic #3: full event history for the 3 specific order_ids behind
the extreme outlier fills (2025-11-18 window)."""
from dataclasses import replace
import databento as db

from orderflow.adapters import DATASET
from orderflow.config import INSTRUMENTS
from orderflow.core import CT
from orderflow.hub import _norm
from datetime import datetime

TARGET_IDS = {6869102839726, 6869115718806, 6869120536023}
FIXED_PRICE_SCALE = 1_000_000_000

cfg = replace(INSTRUMENTS["MNQ"], dbn_symbol="MNQZ5")  # 2025-11 data: pinned to that front month
client = db.Historical()
data = client.timeseries.get_range(
    dataset=DATASET, schema="mbo",
    symbols=[cfg.dbn_symbol], start="2025-11-18T14:30", end="2025-11-18T16:30",
)

for rec in data:
    oid = int(getattr(rec, "order_id", 0) or 0)
    if oid not in TARGET_IDS:
        continue
    action = _norm(rec.action)
    side = _norm(rec.side)
    price = float(rec.price) / FIXED_PRICE_SCALE
    t = datetime.fromtimestamp(rec.ts_event / 1e9, CT).strftime("%H:%M:%S.%f")
    print(f"{t} CT  order_id={oid}  action={action} side={side} "
          f"price={price:.2f} size={rec.size}")

print("done")