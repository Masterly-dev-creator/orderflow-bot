"""Account-level guardrails checked before every new entry (all brokers).

Defaults mirror FTMO's standard challenge rules -- VERIFY against FTMO's
current rulebook and your account type before trading:
  * max daily loss 5% of the INITIAL balance; the day resets at midnight
    Europe/Prague, and the loss is measured from that day's starting
    balance, open (floating) PnL included
  * max total loss 10% of the initial balance (equity may never go below
    90% of it)
  * normal (non-Swing) accounts: no positions over the weekend; funded
    accounts: no trading around high-impact news
`buffer` stops new entries BEFORE a limit is touched (0.8 = stop at 80% of
the allowed loss), because an open position can still lose its full stop.

Own limits on top: max trades per day, cooldown after N consecutive losses,
manual news blackout windows (CT times -- there is no news feed here, so
keep the list current, e.g. 07:30 CT data days, 13:00 CT FOMC).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from orderflow.core import CT, NS

PRAGUE = ZoneInfo("Europe/Prague")


@dataclass
class GuardConfig:
    initial_balance: float
    max_daily_loss_pct: float = 5.0
    max_total_loss_pct: float = 10.0
    buffer: float = 0.8
    max_trades_per_day: int = 8
    max_consecutive_losses: int = 3
    news_blackouts_ct: list[tuple[str, int]] = field(default_factory=list)  # ("07:30", minutes each side)
    weekend_flat: bool = True
    friday_flat_ct: str = "15:50"
    day_tz: ZoneInfo = PRAGUE


class AccountGuard:
    def __init__(self, cfg: GuardConfig) -> None:
        self.cfg = cfg
        self.day: datetime | None = None
        self.day_start_balance = cfg.initial_balance
        self.trades_today = 0
        self.consecutive_losses = 0
        self.halted_reason = ""

    # -- bookkeeping ------------------------------------------------------
    def _roll_day(self, ts: int, balance: float) -> None:
        d = datetime.fromtimestamp(ts / NS, self.cfg.day_tz).date()
        if d != self.day:
            self.day = d
            self.day_start_balance = balance
            self.trades_today = 0
            self.consecutive_losses = 0
            self.halted_reason = ""

    def on_open(self, ts: int, balance: float) -> None:
        self._roll_day(ts, balance)
        self.trades_today += 1

    def on_close(self, pnl: float) -> None:
        self.consecutive_losses = self.consecutive_losses + 1 if pnl < 0 else 0

    # -- limits ----------------------------------------------------------
    def daily_floor(self) -> float:
        return self.day_start_balance - self.cfg.initial_balance * self.cfg.max_daily_loss_pct / 100

    def total_floor(self) -> float:
        return self.cfg.initial_balance * (1 - self.cfg.max_total_loss_pct / 100)

    def must_flatten(self, ts: int, balance: float, equity: float) -> str:
        """Non-empty reason = close everything now (limit nearly breached,
        or weekend approaching)."""
        self._roll_day(ts, balance)
        hard = max(self.daily_floor(), self.total_floor())
        # flatten when equity has used 95% of the distance to the nearest floor
        if equity <= hard + 0.05 * (self.day_start_balance - hard):
            return f"equity {equity:,.2f} within 5% of loss floor {hard:,.2f}"
        if self.cfg.weekend_flat:
            now = datetime.fromtimestamp(ts / NS, CT)
            if now.weekday() == 4 and now.time() >= time.fromisoformat(self.cfg.friday_flat_ct):
                return "weekend: flat before Friday close"
        return ""

    def allow_entry(self, ts: int, balance: float, equity: float, risk: float) -> str:
        """'' if a new trade risking `risk` (account currency) is allowed,
        else the reason it is blocked."""
        self._roll_day(ts, balance)
        c = self.cfg
        why = self.must_flatten(ts, balance, equity)
        if why:
            return why
        daily_room = (equity - self.daily_floor()) - (1 - c.buffer) * c.initial_balance * c.max_daily_loss_pct / 100
        total_room = (equity - self.total_floor()) - (1 - c.buffer) * c.initial_balance * c.max_total_loss_pct / 100
        if risk > daily_room:
            return f"risk {risk:,.2f} exceeds daily room {max(daily_room, 0):,.2f}"
        if risk > total_room:
            return f"risk {risk:,.2f} exceeds total room {max(total_room, 0):,.2f}"
        if self.trades_today >= c.max_trades_per_day:
            return f"max {c.max_trades_per_day} trades today"
        if self.consecutive_losses >= c.max_consecutive_losses:
            return f"{self.consecutive_losses} losses in a row: done for the day"
        now = datetime.fromtimestamp(ts / NS, CT)
        for hm, mins in c.news_blackouts_ct:
            t = datetime.combine(now.date(), time.fromisoformat(hm), tzinfo=CT)
            if abs(now - t) <= timedelta(minutes=mins):
                return f"news blackout {hm} CT +/-{mins}m"
        return ""
