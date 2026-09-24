"""python tests/test_core.py  (also pytest-compatible).
Hand-built MBO sequence — the foundation every signal will sit on.
Prices are passed in Databento's raw fixed-point format (1 unit = 1e-9),
matching what hub.py actually receives from real records.

Ordinary CME MBO fills are reported TWICE per execution: an 'F' against
the RESTING order (different order_id, book bookkeeping only) and a 'T'
under the AGGRESSOR's own order_id (or a synthetic one with no resting
book entry), which carries the actual trade price/size/side. Confirmed
against real Databento data (diagnose_volume.py): treating 'F' as a
second trade source double-counted volume ~2x. So 'F' never emits a
Trade here — only 'T' does. This test pairs each simulated fill with
both records, matching that reality."""
from datetime import datetime

from orderflow.config import InstrumentConfig
from orderflow.core import CT, Side
from orderflow.hub import MarketDataHub

FIXED_PRICE_SCALE = 1_000_000_000


def dbn(price: float) -> int:
    """Convert a human-readable price to Databento's raw fixed-point int."""
    return round(price * FIXED_PRICE_SCALE)


class Rec:
    def __init__(self, action, side, price, size, order_id, ts):
        self.action, self.side = action, side
        self.price, self.size, self.order_id = price, size, order_id
        self.ts_event = ts


def ct_ts(*args) -> int:
    return int(datetime(*args, tzinfo=CT).timestamp() * 1_000_000_000)


T0 = ct_ts(2025, 11, 18, 12, 0, 0)          # Tue 12:00 CT — inside session
CFG = InstrumentConfig("TEST", "TEST.FUT", 0.25)

hub = MarketDataHub()
hub.register(CFG)
bars = []
hub.on_bar(lambda s, b: bars.append(b))
feed = lambda *recs: [hub.process_record("TEST", r) for r in recs]

# 1) build book: 100 @5000.00 bid (tick 20000), 100 @5000.25 ask (tick 20001)
feed(Rec("A", "B", dbn(5000.00), 100, 1, T0), Rec("A", "A", dbn(5000.25), 100, 2, T0))
_, book, _ = hub.instruments["TEST"]
assert book.bids == {20000: 100} and book.asks == {20001: 100}

# 2) resting ASK (order 2) filled for 40 -> aggressor BUY 40 @5000.25.
#    'F' is book bookkeeping only; the paired 'T' (different order_id,
#    the aggressor's) is what actually reports the trade.
feed(Rec("F", "A", dbn(5000.25), 40, 2, T0 + 1))
feed(Rec("T", "B", dbn(5000.25), 40, 500, T0 + 1))

# 3) resting BID (order 1) filled for 60 -> aggressor SELL 60 @5000.00
feed(Rec("F", "B", dbn(5000.00), 60, 1, T0 + 2))
feed(Rec("T", "A", dbn(5000.00), 60, 501, T0 + 2))
assert book.bids == {20000: 40} and book.asks == {20001: 60}

# 4) trade in the next minute closes bar 0
feed(Rec("T", "B", dbn(4999.75), 10, 0, T0 + 65_000_000_000))     # 'T': side B IS the aggressor (T0 + 65s)
b0 = bars[0]
assert b0.levels[20001].ask_vol == 40 and b0.levels[20001].bid_vol == 0
assert b0.levels[20000].bid_vol == 60
assert b0.delta == -20 and b0.cvd == -20 and b0.volume == 100
assert b0.open == 5000.25 and b0.close == 5000.00

# 5) full cancel + reprice modify (bar 1 is still open here — don't index bars[1] yet)
feed(Rec("C", "A", dbn(5000.25), 60, 2, T0 + 66_000_000_000))     # full cancel (T0 + 66s)
assert book.best_ask() is None
feed(Rec("M", "B", dbn(4999.75), 40, 1, T0 + 67_000_000_000))     # bid repriced down a tick (T0 + 67s)
assert book.bids == {19999: 40}

# 6) CVD: bar 1 closes at -10; session rolls at 17:00 CT -> CVD resets to 0.
#    This fill's own volume falls outside the session (16:00 CT close)
#    and is correctly discarded — it exists only as the boundary event
#    that forces bar 1 to flush.
feed(Rec("F", "B", dbn(4999.75), 5, 1, ct_ts(2025, 11, 18, 16, 59, 59)))
feed(Rec("T", "A", dbn(4999.75), 5, 502, ct_ts(2025, 11, 18, 16, 59, 59)))
b1 = bars[1]                                     # bar 1 only exists once flushed above
assert b1.levels[19999].ask_vol == 10
feed(Rec("T", "B", dbn(4999.75), 2, 0, ct_ts(2025, 11, 18, 17, 1, 0)))   # new session, new bar
feed(Rec("T", "B", dbn(4999.75), 3, 0, ct_ts(2025, 11, 18, 17, 1, 30)))  # same bar, 30s later
feed(Rec("T", "B", dbn(4999.75), 1, 0, ct_ts(2025, 11, 18, 17, 2, 0)))   # next bar -> closes the 17:01 bar
b_last = bars[-1]
assert b_last.delta == 5 and b_last.cvd == 5, "CVD must reset at session start"
assert b_last.session_id != b1.session_id, "session_id must change across a session rollover"

print("ALL TESTS PASSED — aggressor convention, book math, delta signs, CVD reset, F/T dedup verified")