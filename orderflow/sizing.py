"""Account-mode size presets and drawdown scaling for the live bots.

Modes (sizes per $25,000 of account, scaled linearly with --account-size):
  trial      L2 $175 risk, BTM 0.4 lot, no drawdown scaling (the free-trial set-up)
  challenge  L2 $700 risk, BTM 2.4 lot, drawdown scaling  (pass faster; a failed
             challenge only costs the fee)
  funded     L2 $500 risk, BTM 1.6 lot, drawdown scaling  (keep the funded account
             alive -- research_ftmo_formats.py: ~14% blow-up a year vs ~58% at the
             challenge size)
Drawdown scaling (as simulated in research_pass_odds / research_ftmo_formats):
  factor = clamp((equity - total-loss floor) / (total-loss buffer), 0.25, 1)
i.e. full size at or above the starting balance, shrinking linearly toward the
floor, never below a quarter of full size.
"""
from __future__ import annotations

PRESETS = {                      # per 25k: (L2 risk USD, BTM lots, drawdown scaling)
    "trial": (175.0, 0.4, False),
    "challenge": (700.0, 2.4, True),
    "funded": (500.0, 1.6, True),
}


def preset(mode: str, account_size: float) -> tuple[float, float, bool]:
    risk, lots, dd = PRESETS[mode]
    k = account_size / 25000.0
    return risk * k, round(lots * k, 2), dd


def dd_factor(equity: float, initial: float, total_loss_pct: float = 10.0, floor: float = 0.25) -> float:
    buffer = initial * total_loss_pct / 100.0
    if buffer <= 0:
        return 1.0
    return max(floor, min(1.0, (equity - (initial - buffer)) / buffer))
