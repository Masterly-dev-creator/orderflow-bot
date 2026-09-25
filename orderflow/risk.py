"""Stop / target / size from trailing realized range, scaled by GEX.

  stop   = stop_atr   * ATR * vol_mult      (rounded out to the tick)
  target = target_atr * ATR * vol_mult
  size   = floor(risk_usd / (stop * point_value)), capped at max_contracts
  vol_mult = clip(exp(GEX_VOL_SLOPE * total GEX in $bn), GEX_MULT_BOUNDS)

WHY GEX IS ONLY A SMALL MULTIPLIER (calibrate_gex_risk.py, 19 MNQ sessions
08:30-10:30 CT, 2025-10-13..12-10, 1,711 bars): session-level, negative-GEX
sessions ran 1.3-1.9x normal range -- but most of that is already visible in
trailing range, which ATR uses anyway. Beyond trailing range, GEX slope was
-0.090 per $1bn (session-bootstrap 95% CI -0.214..-0.026, leave-one-out
-0.142..-0.079), R2 0.729 -> 0.743: x1.09 at -$1bn, x0.91 at +$1bn. Bounds
keep it inside the GEX range the fit saw (about -$1.1bn..+$1.5bn).
GEX showed NO directional edge for stack triggers, so it never changes
direction or whether to trade -- only how wide and how big.

MNQ ONLY. Euro GEX was tested the same way for M6E (calibrate_gex_risk_fx.py,
57 sessions 2025-09-15..12-05, 6E 07:00-12:00 CT): slope +0.0016/$bn,
95% CI -0.020..+0.020, R2 unchanged (0.405) -- no effect, so M6E sizing
uses mult 1.0 (callers pass no GEX). Nearest-expiry implied vol added a
non-significant hint (log-IV slope +0.060, CI -0.014..+0.147). MES / MGC:
no options model -> 1.0.

stop_atr / target_atr / risk_usd are placeholders, like config.py's signal
thresholds: NOT calibrated.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, time

from orderflow.config import InstrumentConfig
from orderflow.core import CT, NS

GEX_VOL_SLOPE = -0.090           # per $1bn total GEX (see module docstring)
GEX_MULT_BOUNDS = (0.80, 1.25)


def gex_vol_multiplier(total_gex_usd: float | None, slope: float = GEX_VOL_SLOPE,
                       bounds: tuple[float, float] = GEX_MULT_BOUNDS) -> float:
    """1.0 when GEX is unknown."""
    if total_gex_usd is None:
        return 1.0
    m = math.exp(slope * total_gex_usd / 1e9)
    return min(max(m, bounds[0]), bounds[1])


@dataclass(slots=True)
class RiskPlan:
    direction: int           # +1 long, -1 short
    entry: float
    stop: float
    target: float
    stop_points: float
    target_points: float
    contracts: int           # 0 = stop too wide for risk_usd -> skip
    risk_usd: float          # contracts * stop_points * point_value
    atr: float
    vol_mult: float


DEFAULT_RISK_USD = 300.0


class RiskModel:
    """Feed every closed bar to update(); ask plan() when a trigger fires.

    ATR = mean high-low range of the last `atr_bars` bars, rolling straight
    through the overnight session and the 17:00 CT open (no reset), so the
    first minutes after the open already have a stop. seed() fills the
    window when a replay / live start has no preceding bars
    (adapters.recent_ranges pulls them from ohlcv-1m).

    OPEN SCALING: overnight bars are far quieter than the open (MNQ: first
    14 minutes after 08:30 CT run a median 2.90x the 14 before, see
    config.py). So once the latest bar is at/after today's cfg.rth_open,
    any bar in the window from BEFORE that open counts as range x
    cfg.open_atr_scale. The effect fades by itself as opening bars replace
    them (~atr_bars minutes); before the open nothing is scaled."""

    def __init__(self, cfg: InstrumentConfig, risk_usd: float = DEFAULT_RISK_USD,
                 atr_bars: int = 14, stop_atr: float = 1.5, target_atr: float = 2.0,
                 max_contracts: int = 10) -> None:
        self.cfg = cfg
        self.risk_usd, self.stop_atr, self.target_atr = risk_usd, stop_atr, target_atr
        self.max_contracts = max_contracts
        self.ranges: deque[tuple[int, float]] = deque(maxlen=atr_bars)   # (start ns, range)
        self._open_hm = time.fromisoformat(cfg.rth_open)

    def seed(self, ranges: list[tuple[int, float]]) -> None:
        """Pre-fill with earlier (bar start ns, range) pairs, oldest first."""
        self.ranges.extend(ranges)

    def update(self, bar) -> None:
        self.ranges.append((bar.start_ts, bar.high - bar.low))

    def _open_ns(self) -> int | None:
        """Today's RTH open (ns) if the latest bar is at/after it, else None."""
        if not self.ranges:
            return None
        now = self.ranges[-1][0]
        dt = datetime.fromtimestamp(now / NS, CT)
        o = int(datetime.combine(dt.date(), self._open_hm, tzinfo=CT).timestamp()) * NS
        return o if now >= o else None

    @property
    def atr(self) -> float | None:
        if len(self.ranges) < self.ranges.maxlen:
            return None
        o = self._open_ns()
        k = self.cfg.open_atr_scale
        return sum(r * k if o is not None and ts < o else r
                   for ts, r in self.ranges) / len(self.ranges)

    def plan(self, direction: int, entry: float, total_gex_usd: float | None = None) -> RiskPlan | None:
        """None until ATR has warmed up."""
        return self.plan_at(self.atr, direction, entry, total_gex_usd)

    def plan_at(self, atr: float | None, direction: int, entry: float,
                total_gex_usd: float | None = None) -> RiskPlan | None:
        """plan() with an explicit ATR (e.g. one recorded at an earlier bar)."""
        if atr is None or atr <= 0:
            return None
        mult = gex_vol_multiplier(total_gex_usd)
        tick = self.cfg.tick_size
        stop_pts = math.ceil(self.stop_atr * atr * mult / tick - 1e-9) * tick
        tgt_pts = math.ceil(self.target_atr * atr * mult / tick - 1e-9) * tick
        per_contract = stop_pts * self.cfg.point_value
        n = min(int(self.risk_usd // per_contract), self.max_contracts) if per_contract > 0 else 0
        return RiskPlan(direction, entry, entry - direction * stop_pts, entry + direction * tgt_pts,
                        stop_pts, tgt_pts, n, n * per_contract, atr, mult)
