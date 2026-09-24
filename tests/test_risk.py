"""python -m tests.test_risk  (also pytest-compatible).
GEX volatility multiplier, ATR warm-up / overnight carry / seeding,
stop/target/size math with tick rounding for MNQ, MGC and M6E, and that
GEX never flips direction."""
import math
from datetime import datetime

from orderflow.config import INSTRUMENTS, InstrumentConfig
from orderflow.core import CT
from orderflow.risk import GEX_MULT_BOUNDS, GEX_VOL_SLOPE, RiskModel, gex_vol_multiplier

# ---------------------------------------------------------------- multiplier
assert gex_vol_multiplier(None) == 1.0 and gex_vol_multiplier(0.0) == 1.0
assert abs(gex_vol_multiplier(-1e9) - math.exp(-GEX_VOL_SLOPE)) < 1e-12      # x1.09
assert abs(gex_vol_multiplier(1e9) - math.exp(GEX_VOL_SLOPE)) < 1e-12        # x0.91
assert gex_vol_multiplier(-1e9) > 1.0 > gex_vol_multiplier(1e9)              # short gamma -> wider
assert gex_vol_multiplier(-50e9) == GEX_MULT_BOUNDS[1]
assert gex_vol_multiplier(50e9) == GEX_MULT_BOUNDS[0]
assert INSTRUMENTS["MNQ"].point_value == 2.0


# ---------------------------------------------------------------- model
S = 1_000_000_000
T_PRE = int(datetime(2025, 11, 21, 7, 0, tzinfo=CT).timestamp()) * S     # before the 08:30 CT open
_clock = [T_PRE]


class Bar:
    """Consecutive 1-minute bars from 07:00 CT unless `ts` is given."""
    def __init__(self, high, low, session_id=1, close=None, ts=None):
        self.high, self.low, self.session_id = high, low, session_id
        self.close = close if close is not None else (high + low) / 2
        if ts is None:
            ts = _clock[0]
            _clock[0] += 60 * S
        self.start_ts = ts


cfg = InstrumentConfig("MNQ", "MNQZ5", 0.25, point_value=2.0)
rm = RiskModel(cfg, risk_usd=100.0, atr_bars=4, stop_atr=1.5, target_atr=2.0, max_contracts=10)
for _ in range(3):
    rm.update(Bar(100.0, 96.0))                  # range 4
assert rm.atr is None and rm.plan(1, 98.0) is None, "no plan before ATR warm-up"
rm.update(Bar(101.0, 96.0))                      # range 5 -> ATR (4+4+4+5)/4 = 4.25
assert rm.atr == 4.25

p = rm.plan(1, 98.0)                              # no GEX -> mult 1
assert p.vol_mult == 1.0
assert p.stop_points == 6.5                       # 1.5*4.25 = 6.375 -> rounded OUT to 6.5
assert p.target_points == 8.5                     # 2.0*4.25 = 8.5 exactly (no spurious extra tick)
assert p.stop == 91.5 and p.target == 106.5
assert p.contracts == 7 and p.risk_usd == 7 * 6.5 * 2.0      # floor(100 / 13)

s = rm.plan(-1, 98.0)
assert s.stop == 104.5 and s.target == 89.5 and s.contracts == 7

# short gamma widens the stop and cuts size; long gamma the opposite; same direction
wide = rm.plan(1, 98.0, total_gex_usd=-1.1e9)
tight = rm.plan(1, 98.0, total_gex_usd=+1.5e9)
assert wide.stop_points > p.stop_points > tight.stop_points
assert wide.contracts <= p.contracts <= tight.contracts
assert wide.direction == tight.direction == 1 and wide.stop < 98.0 < wide.target

# stop too wide for the risk budget -> 0 contracts (skip), never negative
big = RiskModel(cfg, risk_usd=10.0, atr_bars=1)
big.update(Bar(150.0, 100.0))
assert big.plan(1, 125.0).contracts == 0
# cap
cheap = RiskModel(cfg, risk_usd=1e6, atr_bars=1, max_contracts=3)
cheap.update(Bar(100.25, 100.0))
assert cheap.plan(1, 100.0).contracts == 3

# ATR rolls straight through the 17:00 CT session open (carried overnight)
rm.update(Bar(104.0, 100.0, session_id=2))       # range 4 replaces the oldest 4
assert rm.atr == 4.25
# plan_at uses a recorded ATR regardless of current state
assert rm.plan_at(4.25, 1, 98.0).stop_points == 6.5
# seed(): a cold start gets a plan on its first bar
cold = RiskModel(cfg, atr_bars=4)
cold.seed([(T_PRE - (3 - i) * 60 * S, 3.0) for i in range(3)])
assert cold.atr is None
cold.update(Bar(103.0, 100.0, ts=T_PRE + 60 * S))
assert cold.atr == 3.0 and cold.plan(1, 101.0) is not None
cold2 = RiskModel(cfg, atr_bars=3)
cold2.seed([(T_PRE + i, r) for i, r in enumerate([9.0, 1.0, 2.0, 3.0])])   # keeps the newest 3
assert cold2.atr == 2.0

# open scaling: MNQ pre-open bars count x2.90 once 08:30 CT has passed, fading
# out as opening bars replace them; nothing scaled before the open
OPEN = int(datetime(2025, 11, 21, 8, 30, tzinfo=CT).timestamp()) * S
mnq = RiskModel(INSTRUMENTS["MNQ"], atr_bars=4)
k = INSTRUMENTS["MNQ"].open_atr_scale
assert k == 2.90
mnq.seed([(OPEN - (4 - i) * 60 * S, 2.0) for i in range(4)])       # 08:26..08:29, range 2
assert mnq.atr == 2.0                                                # still pre-open
mnq.update(Bar(110.0, 100.0, ts=OPEN))                               # 08:30 bar, range 10
assert abs(mnq.atr - (3 * 2.0 * k + 10.0) / 4) < 1e-9                # 3 pre-open scaled
for m in (1, 2):
    mnq.update(Bar(110.0, 100.0, ts=OPEN + m * 60 * S))
assert abs(mnq.atr - (2.0 * k + 30.0) / 4) < 1e-9
mnq.update(Bar(110.0, 100.0, ts=OPEN + 3 * 60 * S))
assert mnq.atr == 10.0                                               # fully replaced
# the next overnight (after 17:00 CT, next CT date before 08:30): unscaled again
eve = RiskModel(INSTRUMENTS["MNQ"], atr_bars=2)
eve.update(Bar(101.0, 100.0, ts=OPEN + 9 * 3600 * S))                # 17:30 CT same day
eve.update(Bar(101.0, 100.0, ts=OPEN + 9 * 3600 * S + 60 * S))
assert eve.atr == 1.0                                                # bars are after today's open
# no scaling for an instrument whose scale is 1.0
assert InstrumentConfig("X", "X", 0.25).open_atr_scale == 1.0
assert RiskModel(cfg).risk_usd == 300.0

# gold and euro: same math, their own tick / $ per point, no GEX -> mult 1.0
mgc = RiskModel(INSTRUMENTS["MGC"], atr_bars=1)  # tick 0.10, $10/pt
mgc.update(Bar(4001.3, 3997.3))                   # ATR 4.0
p = mgc.plan(1, 4000.0)
assert p.vol_mult == 1.0 and abs(p.stop_points - 6.0) < 1e-9       # 1.5*4.0
assert p.contracts == 5 and abs(p.risk_usd - 300.0) < 1e-9          # 300 // 60
m6e = RiskModel(INSTRUMENTS["M6E"], atr_bars=1)  # tick 0.0001, $12,500/pt
m6e.update(Bar(1.16235, 1.16185))                 # ATR 0.0005
p = m6e.plan(-1, 1.1621)
assert abs(p.stop_points - 0.0008) < 1e-12        # 1.5*0.0005 = 0.00075 -> out to 0.0008
assert p.contracts == 10                          # 300 // (0.0008*12500 = $10) = 30 -> max_contracts cap
assert p.stop > 1.1621 > p.target
print("ALL RISK TESTS PASSED — multiplier, bounds, warm-up, tick rounding, sizing, "
      "overnight carry, seeding, MGC/M6E")
