"""US market calendar helpers shared by the live bots."""
from __future__ import annotations

from datetime import date

_FALLBACK_EARLY_CLOSES = {"2026-11-27", "2026-12-24", "2027-11-26", "2027-12-24"}


def early_close(d: date) -> bool:
    """NYSE half day (index markets shut ~12:00-12:15 CT). The bots do not trade live then:
    the backtests never traded those days, and their close-time flattens (L2 14:55, BTM 15:00)
    would come after the early close. Uses exchange_calendars (XNYS); falls back to a known list."""
    try:
        import exchange_calendars as xc
        return any(x.date() == d for x in xc.get_calendar("XNYS").early_closes)
    except Exception:
        return d.isoformat() in _FALLBACK_EARLY_CLOSES
