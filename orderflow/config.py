"""Per-instrument calibration. Thresholds are placeholders -- every value
MUST be re-calibrated per instrument and session before trusting signals."""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class InstrumentConfig:
    symbol: str              # internal key, e.g. "MNQ"
    dbn_symbol: str          # explicit contract, e.g. "MNQZ5" — NOT parent/continuous
    tick_size: float
    bar_seconds: int = 60
    session_start: str = "17:00"   # CT — CVD resets here (CME session open)
    session_end: str = "16:00"     # CT — bars kept inside window (16:00–17:00 halt)
    # Phase 2 signal params (NOT calibrated yet)
    imbalance_ratio: float = 3.0
    stack_depth: int = 3
    point_value: float = 1.0       # $ per 1.0 price move per contract (CME spec)
    # Risk: once the open (CT) has passed, pre-open bars still in the ATR
    # window are scaled by open_atr_scale (orderflow/risk.py). Values are the
    # median open/pre-open 14-bar ATR ratio, calibrate_open_scale.py,
    # ohlcv-1m front month, ~61-63 sessions 2025-09-15..12-10.
    rth_open: str = "08:30"
    open_atr_scale: float = 1.0


# dbn_symbol = the LIVE front month (Dec 2026 as of 2026-09). Roll these
# before each expiry: equity index/FX micros roll ~8 days before the
# 3rd-Friday expiry (MNQ/MES/M6E -> H7 around 2026-12-10); MGC before its
# delivery month (-> MGCG7 in late Nov 2026). Replays of older data pass
# run_backfill.py --contract (e.g. MNQZ5 for the 2025 calibration sessions).
INSTRUMENTS: dict[str, InstrumentConfig] = {
    # MNQ 2.90 (IQR 2.62-3.32)
    "MNQ": InstrumentConfig("MNQ", "MNQZ6", 0.25, point_value=2.0, open_atr_scale=2.90),
    # MES 2.51 (IQR 2.31-2.80)
    "MES": InstrumentConfig("MES", "MESZ6", 0.25, point_value=5.0, open_atr_scale=2.51),
    # MGC: 08:30 CT equity open 1.70 (IQR 1.42-1.98) beat its 07:20 open (1.21)
    "MGC": InstrumentConfig("MGC", "MGCZ6", 0.10, session_end="16:30",
                            imbalance_ratio=2.5, point_value=10.0, open_atr_scale=1.70),
    # M6E: weak/noisy, 08:30 CT 1.23 (IQR 0.97-1.84)
    "M6E": InstrumentConfig("M6E", "M6EZ6", 0.0001, imbalance_ratio=2.0,
                            stack_depth=2, point_value=12_500.0, open_atr_scale=1.23),
}