"""Cross-check: compare our MBO-derived per-minute bars against Databento's
own `trades` schema for the same window. `trades` carries Databento's OWN
aggressor-side attribution (independent of our F/T dedup logic), so this
checks both OHLC and delta/volume against a second derivation."""
from dataclasses import replace
from collections import defaultdict
from datetime import datetime

import databento as db

from orderflow.adapters import DATASET
from orderflow.config import INSTRUMENTS
from orderflow.core import CT
from orderflow.hub import _norm

FIXED_PRICE_SCALE = 1_000_000_000
cfg = replace(INSTRUMENTS["MNQ"], dbn_symbol="MNQZ5")  # 2025-11 data: pinned to that front month

client = db.Historical()
data = client.timeseries.get_range(
    dataset=DATASET, schema="trades",
    symbols=[cfg.dbn_symbol], start="2025-11-18T14:30", end="2025-11-18T16:30",
)

bars = defaultdict(lambda: {"o": None, "h": float("-inf"), "l": float("inf"),
                             "c": None, "vol": 0, "delta": 0})

for rec in data:
    price = float(rec.price) / FIXED_PRICE_SCALE
    size = int(rec.size)
    side = _norm(rec.side)  # 'B' = buy aggressor, 'A' = sell aggressor — Databento's own attribution
    minute = rec.ts_event // (60 * 1_000_000_000)
    b = bars[minute]
    if b["o"] is None:
        b["o"] = price
    b["h"] = max(b["h"], price)
    b["l"] = min(b["l"], price)
    b["c"] = price
    b["vol"] += size
    b["delta"] += size if side == "B" else -size

for minute in sorted(bars):
    b = bars[minute]
    t = datetime.fromtimestamp(minute * 60, CT).strftime("%H:%M:%S")
    print(f"{t} CT  O={b['o']:.2f} H={b['h']:.2f} L={b['l']:.2f} C={b['c']:.2f} "
          f"delta={b['delta']:+d} vol={b['vol']}")

print("done")