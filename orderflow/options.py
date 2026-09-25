"""NQ / MNQ options ingestion: instrument registry, trade flow (with spread
decomposition), open interest. Takes raw Databento records, like hub.py.

Every rule below was measured on real GLBX.MDP3 data (diag_nq_*.py,
2025-11-20/21) -- not assumed:

  * PARENTS: NQ.OPT / MNQ.OPT are QUARTERLIES ONLY. Weekly (Mon-Fri) and
    end-of-month options are separate parents (Q1A..Q5D, QN1..QN5, QNE and
    the MNQ D*/MQ*/MQE equivalents) and carry ~94% of volume.
  * FUTURE MAPPING: always use the definition's `underlying`. Expiry month
    is wrong around rolls (e.g. Dec-19 QN3 is on NQH6, Dec-19 NQ on NQZ5).
  * MULTIPLIER: `unit_of_measure_qty` (20 NQ, 2 MNQ). `contract_multiplier`
    is a null sentinel on these instruments.
  * SPREADS: CME does NOT also print spread legs as outright trades.
    Outright trades alone = 65.6% of CME cleared volume; outright + legs
    decomposed here = 98.6%. So every spread trade is decomposed into its
    option legs, and those legs are NOT double counted.
  * AGGRESSOR: trade `side` matched price-vs-BBO 100% (B = buyer lifted the
    ask, A = seller hit the bid). A spread's aggressor is aggressive on the
    PACKAGE, not on each leg, so leg flow is kept in its own channel
    (leg_volume / leg_net) and never mixed into outright buy/sell volume.
  * OPEN INTEREST: statistics published during trade date D carry
    ts_ref = D-1, i.e. yesterday's cleared OI. One value per contract/day.

Feed trades from the `tbbo` or `trades` schema only (one record per trade).
All flow/OI quantities are in NQ-EQUIVALENT contracts (MNQ = 0.1 NQ), keyed
by the NQ future symbol, so NQ and MNQ options aggregate together.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from orderflow.aggregator import SessionWindow
from orderflow.core import CT, NS

FIXED_PRICE_SCALE = 1_000_000_000
UNDEF_I64 = 2**63 - 1          # databento UNDEF_PRICE / UNDEF_STAT_QUANTITY
UNDEF_U64 = 2**64 - 1          # databento UNDEF_TIMESTAMP
NQ_MULTIPLIER = 20.0

_NQ_WEEKLY = ([f"Q{w}{d}.OPT" for d in "ABCD" for w in range(1, 6)]
              + [f"QN{w}.OPT" for w in range(1, 6)] + ["QNE.OPT"])
_MNQ_WEEKLY = ([f"D{w}{d}.OPT" for d in "ABCD" for w in range(1, 6)]
               + [f"MQ{w}.OPT" for w in range(1, 6)] + ["MQE.OPT"])

# label -> parent symbols requested together (labels match the diag cache files)
OPTION_PARENT_GROUPS: dict[str, list[str]] = {
    "NQ.OPT": ["NQ.OPT"],
    "MNQ.OPT": ["MNQ.OPT"],
    "NQ_WEEKLY": _NQ_WEEKLY,
    "MNQ_WEEKLY": _MNQ_WEEKLY,
}
ALL_OPTION_PARENTS = [p for g in OPTION_PARENT_GROUPS.values() for p in g]

# Euro FX options on 6E futures (verified via symbology + definitions,
# 2025-11-20): EUU = monthly/quarterly; 1EU..5EU = Friday weeklies;
# MO/TU/WE/SU 1..5 = Monday..Thursday weeklies; all $125,000/1.0, strikes
# ~0.80-1.37. NOT EW1..EW4 -- those are E-mini S&P 500 weeklies (ES, $50).
EUR_OPTION_PARENT_GROUPS: dict[str, list[str]] = {
    "6E.OPT": ["EUU.OPT"],
    "6E_WEEKLY": ([f"{w}EU.OPT" for w in range(1, 6)]
                  + [f"{d}{w}.OPT" for d in ("MO", "TU", "WE", "SU") for w in range(1, 6)]),
}
ALL_EUR_OPTION_PARENTS = [p for g in EUR_OPTION_PARENT_GROUPS.values() for p in g]

# Databento StatType values used here (databento.StatType.*)
STAT_SETTLEMENT_PRICE = 3
STAT_CLEARED_VOLUME = 6
STAT_OPEN_INTEREST = 9


def _norm(v) -> str:
    """Databento enum/char -> single-char string ('C','P','B',...)."""
    v = getattr(v, "value", v)
    return str(v)[:1].upper()


def _px(raw: int) -> float | None:
    return None if raw == UNDEF_I64 else raw / FIXED_PRICE_SCALE


MICRO_TO_FULL = {"MNQ": "NQ", "MES": "ES", "MGC": "GC", "M6E": "6E"}


def full_future(underlying: str) -> str:
    """Micro -> full-size future of the same month ('MNQZ5' -> 'NQZ5',
    'M6EZ6' -> '6EZ6'), so micro and full options aggregate on one future
    and a micro price maps onto the full contract's options."""
    for micro, full in MICRO_TO_FULL.items():
        if underlying.startswith(micro):
            return full + underlying[len(micro):]
    return underlying


nq_future = full_future          # original name, kept for existing callers


def ct_date(ts_ns: int) -> date:
    return datetime.fromtimestamp(ts_ns / NS, CT).date()


# ---------------------------------------------------------------- instruments

@dataclass(slots=True)
class OptionContract:
    instrument_id: int
    raw_symbol: str          # e.g. "QN3Z5 C24300"
    product: str             # e.g. "QN3" (Databento `asset`)
    cp: str                  # "C" or "P"
    strike: float
    expiration: int          # unix ns (CME: 15:00 CT on expiry day)
    underlying: str          # e.g. "NQZ5" / "MNQZ5" -- from the definition
    multiplier: float        # $ per point: 20 NQ, 2 MNQ

    @property
    def expiry_date(self) -> date:
        return ct_date(self.expiration)

    @property
    def future(self) -> str:
        return full_future(self.underlying)

    @property
    def nq_eq(self) -> float:
        """NQ-equivalent contracts per contract (MNQ = 0.1). Only meaningful
        for NQ/MNQ options -- flow totals for other products are not NQ-eq."""
        return self.multiplier / NQ_MULTIPLIER


@dataclass(slots=True)
class SpreadLeg:
    instrument_id: int
    sign: int                # +1: buying the spread buys this leg, -1: sells it
    ratio: int               # leg contracts per spread contract


@dataclass(slots=True)
class Spread:
    instrument_id: int
    raw_symbol: str
    leg_count: int
    legs: dict[int, SpreadLeg] = field(default_factory=dict)   # leg_index -> leg

    @property
    def complete(self) -> bool:
        return len(self.legs) == self.leg_count


class OptionRegistry:
    """Instrument definitions. Outright options -> OptionContract; spreads
    (Databento sends one definition record PER LEG) -> Spread. Anything
    else (futures etc.) is ignored."""

    def __init__(self) -> None:
        self.contracts: dict[int, OptionContract] = {}
        self.spreads: dict[int, Spread] = {}

    def on_definition(self, rec) -> None:
        iid = int(rec.instrument_id)
        if _norm(rec.security_update_action) == "D":
            self.contracts.pop(iid, None)
            self.spreads.pop(iid, None)
            return
        cls = _norm(rec.instrument_class)
        if cls in ("C", "P"):
            self.contracts[iid] = OptionContract(
                iid, rec.raw_symbol, rec.asset, cls, _px(rec.strike_price),
                int(rec.expiration), rec.underlying,
                rec.unit_of_measure_qty / FIXED_PRICE_SCALE,
            )
            return
        n = int(rec.leg_count)
        if n <= 0:
            return
        sp = self.spreads.get(iid)
        if sp is None or sp.leg_count != n:
            sp = self.spreads[iid] = Spread(iid, rec.raw_symbol, n)
        num, den = int(rec.leg_ratio_qty_numerator), int(rec.leg_ratio_qty_denominator)
        sp.legs[int(rec.leg_index)] = SpreadLeg(
            int(rec.leg_instrument_id),
            1 if _norm(rec.leg_side) == "B" else -1,
            num // den if den else num,
        )

    def prune_expired(self, before: date) -> int:
        """Drop outright contracts expiring before `before`. Returns count."""
        gone = [i for i, c in self.contracts.items() if c.expiry_date < before]
        for i in gone:
            del self.contracts[i]
        return len(gone)


# ---------------------------------------------------------------- trade flow

@dataclass(slots=True)
class OptionTrade:
    ts: int                  # unix ns (ts_event)
    contract: OptionContract
    size: int                # contracts of THIS option (spread size * leg ratio for legs)
    sign: int                # +1 buyer aggressed, -1 seller aggressed, 0 unknown
    price: float | None      # option premium in points; None for spread legs
    source: str              # "outright" or "leg"
    spread_id: int = 0       # spread instrument_id when source == "leg"

    @property
    def nq_eq_size(self) -> float:
        return self.size * self.contract.nq_eq

    @property
    def premium_usd(self) -> float | None:
        if self.price is None:
            return None
        return self.price * self.size * self.contract.multiplier


@dataclass(slots=True)
class StrikeFlow:
    """Session totals for one (future, expiry, strike, cp). NQ-equivalent."""
    volume: float = 0.0          # outright + leg
    buy_volume: float = 0.0      # outright, buyer aggressed
    sell_volume: float = 0.0     # outright, seller aggressed
    leg_volume: float = 0.0      # from decomposed spreads
    leg_net: float = 0.0         # signed leg flow (package aggressor x leg side)
    premium_usd: float = 0.0     # outright only (legs have no per-leg price)

    @property
    def net(self) -> float:
        """Outright aggressor delta."""
        return self.buy_volume - self.sell_volume


FlowKey = tuple[str, date, float, str]     # (NQ future, expiry date, strike, cp)


class OptionFlow:
    """Trades -> OptionTrade events (spreads decomposed into legs) + session
    StrikeFlow totals. Totals reset at the CME session open (17:00 CT)."""

    def __init__(self, registry: OptionRegistry,
                 session: SessionWindow | None = None) -> None:
        self.registry = registry
        self.session = session or SessionWindow("17:00", "16:00")
        self.handlers: list[Callable[[OptionTrade], None]] = []
        self.strikes: dict[FlowKey, StrikeFlow] = {}
        self.session_id: int | None = None
        # contracts in trades we could not attribute (no definition yet /
        # incomplete spread / non-option spread leg such as a futures hedge)
        self.unknown_volume = 0
        self.non_option_leg_volume = 0

    def on_trade(self, fn: Callable[[OptionTrade], None]) -> Callable:
        self.handlers.append(fn)
        return fn

    def trade_date(self, ts_ns: int) -> date:
        """CME trade date: the session that opens 17:00 CT belongs to the
        next calendar day."""
        start = datetime.fromtimestamp(self.session.session_index(ts_ns), CT)
        return (start + timedelta(days=1)).date() if self.session.end <= self.session.start \
            else start.date()

    def dte(self, t: OptionTrade) -> int:
        return (t.contract.expiry_date - self.trade_date(t.ts)).days

    def process_trade(self, rec) -> list[OptionTrade]:
        if _norm(rec.action) != "T":
            return []
        iid, size, ts = int(rec.instrument_id), int(rec.size), int(rec.ts_event)
        side = _norm(rec.side)
        sign = 1 if side == "B" else -1 if side == "A" else 0

        out: list[OptionTrade] = []
        c = self.registry.contracts.get(iid)
        if c is not None:
            out.append(OptionTrade(ts, c, size, sign, _px(rec.price), "outright"))
        else:
            sp = self.registry.spreads.get(iid)
            if sp is None or not sp.complete:
                self.unknown_volume += size
                return []
            for leg in sp.legs.values():
                lc = self.registry.contracts.get(leg.instrument_id)
                if lc is None:
                    self.non_option_leg_volume += size * leg.ratio
                    continue
                out.append(OptionTrade(ts, lc, size * leg.ratio, sign * leg.sign,
                                       None, "leg", iid))

        sid = self.session.session_index(ts)
        if sid != self.session_id:
            self.session_id = sid
            self.strikes.clear()
        for t in out:
            self._accumulate(t)
            for fn in self.handlers:
                fn(t)
        return out

    def _accumulate(self, t: OptionTrade) -> None:
        c = t.contract
        key = (c.future, c.expiry_date, c.strike, c.cp)
        sf = self.strikes.get(key)
        if sf is None:
            sf = self.strikes[key] = StrikeFlow()
        q = t.nq_eq_size
        sf.volume += q
        if t.source == "leg":
            sf.leg_volume += q
            sf.leg_net += t.sign * q
        else:
            if t.sign > 0:
                sf.buy_volume += q
            elif t.sign < 0:
                sf.sell_volume += q
            if t.price is not None:
                sf.premium_usd += t.price * t.size * c.multiplier


# ---------------------------------------------------------------- open interest

class OpenInterest:
    """Latest OI / settlement / cleared volume per instrument from the
    statistics schema, each tagged with the day it refers to (ts_ref).

    OI and cleared volume published on trade date D refer to D-1. A day's
    file also carries D's PRELIMINARY settlements (~15:05 CT) and, later,
    D-1 FINAL settlements for a subset -- so arrival order is not recency:
    a value only replaces one with the same or an older reference date."""

    def __init__(self, registry: OptionRegistry) -> None:
        self.registry = registry
        self.oi: dict[int, int] = {}
        self.cleared_volume: dict[int, int] = {}
        self.settlement: dict[int, float] = {}
        self.ref_date: dict[int, date] = {}          # OI reference date
        self.cleared_date: dict[int, date] = {}
        self.settlement_date: dict[int, date] = {}
        self.version = 0             # bumped on every accepted change
        self.last_update_ns = 0      # ts_recv of the last accepted change

    def on_statistic(self, rec) -> None:
        st = int(getattr(rec.stat_type, "value", rec.stat_type))
        if st == STAT_OPEN_INTEREST:
            values, dates = self.oi, self.ref_date
        elif st == STAT_CLEARED_VOLUME:
            values, dates = self.cleared_volume, self.cleared_date
        elif st == STAT_SETTLEMENT_PRICE:
            values, dates = self.settlement, self.settlement_date
        else:
            return
        iid = int(rec.instrument_id)
        if int(getattr(rec.update_action, "value", rec.update_action)) == 2:  # DELETE
            values.pop(iid, None)
            dates.pop(iid, None)
            self._touched(rec)
            return
        if st == STAT_SETTLEMENT_PRICE:
            v = _px(int(rec.price))
        else:
            v = None if int(rec.quantity) == UNDEF_I64 else int(rec.quantity)
        if v is None:
            return
        # ts_ref is a UTC-midnight date marker: converting to CT would shift
        # it back a day
        ref = (None if int(rec.ts_ref) == UNDEF_U64
               else datetime.fromtimestamp(int(rec.ts_ref) / NS, timezone.utc).date())
        old = dates.get(iid)
        if old is not None and (ref is None or ref < old):
            return
        values[iid] = v
        if ref is not None:
            dates[iid] = ref
        self._touched(rec)

    def _touched(self, rec) -> None:
        self.version += 1
        self.last_update_ns = int(getattr(rec, "ts_recv", 0) or 0)

    def by_strike(self, as_of: date) -> dict[FlowKey, float]:
        """NQ-equivalent OI per (future, expiry, strike, cp), unexpired only."""
        out: dict[FlowKey, float] = {}
        for iid, q in self.oi.items():
            c = self.registry.contracts.get(iid)
            if c is None or c.expiry_date < as_of:
                continue
            key = (c.future, c.expiry_date, c.strike, c.cp)
            out[key] = out.get(key, 0.0) + q * c.nq_eq
        return out


# ---------------------------------------------------------------- engine

class OptionsEngine:
    """One entry point for every record type from the option subscriptions.
    Definitions must be processed before the trades that reference them --
    replaying all schemas merged by ts_recv (as adapters.options_backfill
    does, and as a live session delivers them) guarantees that."""

    def __init__(self, session: SessionWindow | None = None) -> None:
        self.registry = OptionRegistry()
        self.flow = OptionFlow(self.registry, session)
        self.oi = OpenInterest(self.registry)
        # live: records arrive on the options stream thread while bar
        # handlers (GexTracker) read on another -- readers take this lock
        self.lock = threading.Lock()

    def process_record(self, rec) -> list[OptionTrade]:
        with self.lock:
            if hasattr(rec, "stat_type"):
                self.oi.on_statistic(rec)
            elif hasattr(rec, "leg_count"):
                self.registry.on_definition(rec)
            elif hasattr(rec, "action"):
                return self.flow.process_trade(rec)
            return []
