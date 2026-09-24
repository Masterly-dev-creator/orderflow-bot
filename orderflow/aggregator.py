"""Session windows + time-bar footprint aggregation with cumulative delta."""
from __future__ import annotations

from datetime import datetime, time, timedelta

from orderflow.config import InstrumentConfig
from orderflow.core import CT, NS, FootprintBar, Trade


class SessionWindow:
    """CME-style session, e.g. 17:00 CT -> 16:00 CT next calendar day
    (handled: if start >= end, the session ends the following day)."""

    def __init__(self, start_hm: str, end_hm: str) -> None:
        self.start = time.fromisoformat(start_hm)
        self.end = time.fromisoformat(end_hm)

    def _anchor(self, dt: datetime) -> datetime:
        a = datetime.combine(dt.date(), self.start, tzinfo=CT)
        if dt < a:
            a -= timedelta(days=1)
        return a

    def session_index(self, ts_ns: int) -> int:
        """Unique session id == session-start timestamp."""
        return int(self._anchor(datetime.fromtimestamp(ts_ns / NS, CT)).timestamp())

    def is_open(self, ts_ns: int) -> bool:
        dt = datetime.fromtimestamp(ts_ns / NS, CT)
        a = self._anchor(dt)
        end = datetime.combine(a.date(), self.end, tzinfo=CT)
        if self.end <= self.start:
            end += timedelta(days=1)
        return a <= dt < end


class FootprintAggregator:
    """Time-based footprint bars. Bars close event-driven (first trade after
    a boundary). Cumulative delta resets at each session start."""

    def __init__(self, cfg: InstrumentConfig) -> None:
        self.cfg = cfg
        self.bar_ns = cfg.bar_seconds * NS
        self.session = SessionWindow(cfg.session_start, cfg.session_end)
        self.cur: FootprintBar | None = None
        self.cvd: int = 0
        self._session_id: int | None = None

    def _close(self) -> FootprintBar:
        done, self.cur = self.cur, None
        self.cvd += done.delta
        done.cvd = self.cvd
        done.session_id = self._session_id or 0
        return done

    def on_trade(self, t: Trade) -> list[FootprintBar]:
        finished: list[FootprintBar] = []
        if not self.session.is_open(t.ts):
            if self.cur is not None:            # session ended mid-bar
                finished.append(self._close())
            return finished
        sid = self.session.session_index(t.ts)
        if sid != self._session_id:             # new session -> reset CVD
            self._session_id = sid
            self.cvd = 0
            if self.cur is not None:
                finished.append(self._close())
        idx = t.ts // self.bar_ns
        if self.cur is not None and idx != self.cur.bar_index:
            finished.append(self._close())
        if self.cur is None:
            self.cur = FootprintBar(self.cfg.symbol, idx, idx * self.bar_ns,
                                    self.cfg.tick_size)
        self.cur.add(t)
        return finished