"""Entry vetoes: rules that only ever REMOVE trades.

SHORT-GAMMA FADE VETO: in short gamma (total GEX < 0, dealers amplify
moves) block entries AGAINST price's side of the 08:30-anchored VWAP --
no shorts above VWAP, no longs below it.
Evidence (research_regime.py, 56 fresh sessions, pre-registered): fading
from beyond VWAP +/- 1 SD in short gamma averaged -0.65R, 95% CI
[-1.03, -0.21], 90% losers (21 trades / 9 sessions) -- the one result that
held out of sample. This veto is the broader VWAP-side form of it; on the
19 stack-trigger sessions it moved -0.034R -> +0.030R (not independent
evidence: those sessions also informed the VWAP idea). Only active when
both a GEX regime and today's anchored VWAP exist.
"""
from __future__ import annotations


def short_gamma_fade_veto(direction: int, price: float, vwap: float | None,
                          regime: str | None) -> str:
    """'' = allowed; otherwise the reason the entry is blocked."""
    if regime != "short" or vwap is None:
        return ""
    if (price - vwap) * direction < 0:
        side = "above" if price > vwap else "below"
        return (f"short-gamma fade veto: {'short' if direction < 0 else 'long'} with price "
                f"{side} VWAP {vwap:.2f}")
    return ""
