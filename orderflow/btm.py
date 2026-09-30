"""Beat-the-Market noise-area momentum (Zarattini, Aziz & Barbon 2024) as pure
functions, identical to research_beat_the_market.py (tests/test_btm.py checks
it day by day). Minutes are counted from the 08:30 CT open: m = 0 .. 389.

  noise   sigma[m] = mean |close_m / open - 1| over the previous 14 days (>= 13)
  bands   UB = max(open, prev close) x (1 + sigma), LB = min(...) x (1 - sigma)
  signal  +1 above UB and VWAP, -1 below LB and VWAP, else 0 -- read only at
          the close of minutes 29, 59, ... (10:00, 10:30 ... ET) and held
          until the next check; flat at the close
  gap     |open / prev close - 1| > 2% -> fade it from the open to minute 29's close
"""
from __future__ import annotations

import statistics as st

N_MIN = 390
MIN_NS = 60 * 1_000_000_000
GAP_THRESHOLD = 0.02


def minute_arrays(bars: list[tuple], open_ns: int) -> tuple[float, list[float], list[float]] | None:
    """bars = (ts_ns, o, h, l, c, v) opening at/after open_ns -> (open, closes, vwap) per minute
    up to the last bar present (missing minutes forward-filled). None if the 08:30 bar is missing."""
    if not bars or bars[0][0] != open_ns:
        return None
    by = {(b[0] - open_ns) // MIN_NS: b for b in bars}
    last_m = min(max(by), N_MIN - 1)
    closes, vwap, pv, vv, last = [], [], 0.0, 0.0, bars[0]
    for m in range(last_m + 1):
        b = by.get(m)
        if b is None:
            b = (0, last[4], last[4], last[4], last[4], 0.0)
        last = b
        pv += (b[2] + b[3] + b[4]) / 3 * b[5]
        vv += b[5]
        closes.append(b[4])
        vwap.append(pv / vv if vv else b[4])
    return bars[0][1], closes, vwap


def moves(o: float, closes: list[float]) -> list[float]:
    return [abs(c / o - 1) for c in closes]


def sigma(history: list[list[float]]) -> list[float] | None:
    """history = the previous days' full 390-minute move lists, oldest first (uses the last 14)."""
    h = [x for x in history[-14:] if len(x) == N_MIN]
    if len(h) < 13:
        return None
    return [st.mean(x[m] for x in h) for m in range(N_MIN)]


def signal_at(m: int, o: float, pc: float, closes: list[float], vwap: list[float], sig: list[float]) -> int:
    c = closes[m]
    ub, lb = max(o, pc) * (1 + sig[m]), min(o, pc) * (1 - sig[m])
    return 1 if (c > ub and c > vwap[m]) else -1 if (c < lb and c < vwap[m]) else 0


def exposure(o: float, pc: float, closes: list[float], vwap: list[float], sig: list[float]) -> list[int]:
    """Position held DURING each minute (decided at the previous checkpoint's close)."""
    n = len(closes)
    expo, cur = [0] * n, 0
    for m in range(n):
        if (m + 1) % 30 == 0:
            cur = signal_at(m, o, pc, closes, vwap, sig)
        if m + 1 < n:
            expo[m + 1] = cur
    return expo


def day_result(o: float, pc: float, closes: list[float], vwap: list[float], sig: list[float],
               cost_per_side: float) -> tuple[float, float]:
    """(momentum return, gap return) as fractions of 1x notional, net of costs, for a full day."""
    expo = exposure(o, pc, closes, vwap, sig)
    pnl = sum(expo[m] * (closes[m] - closes[m - 1]) for m in range(1, len(closes)))
    changes = sum(abs(expo[m] - expo[m - 1]) for m in range(1, len(closes))) + abs(expo[-1])
    g = gap_side(o, pc)
    r_gap = (g * (closes[29] - o) - 2 * abs(g) * cost_per_side) / o
    return (pnl - changes * cost_per_side) / o, r_gap


def gap_side(o: float, pc: float) -> int:
    on = o / pc - 1
    return (-1 if on > 0 else 1) if abs(on) > GAP_THRESHOLD else 0
