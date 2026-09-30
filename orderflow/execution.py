"""Broker execution: one interface, two adapters. Signals always come from
CME order flow (Databento); only execution differs.

  * IBKRExecutor -- CME micro futures (MNQ/MES/MGC/M6E) via ib_async and
    TWS / IB Gateway. Native bracket: market parent + take-profit limit +
    stop-loss stop, OCA-linked children.
  * MT5Executor  -- FTMO (or any MT5 broker) CFDs via the official
    MetaTrader5 package (Windows, terminal running and logged in). SL/TP are
    attached to the market order itself.

Stop / target are sent as DISTANCES (points) from the plan and re-anchored
to the execution venue's own price, because a CFD (US100 cash index, XAUUSD
spot, EURUSD spot) does not trade at the futures price. The point scale is
the same for these pairs (NQ vs Nasdaq-100 cash within ~1%), so a 40-pt MNQ
stop is a 40-pt US100 stop. Size is recomputed per venue from the $ risk.

Neither adapter has been run against a real TWS / MT5 terminal from here --
tests use fakes. Start with IBKR paper (port 7497 TWS / 4002 Gateway) and
the FTMO Free Trial, and check every symbol mapping in the terminal.
Broker libraries are imported lazily: pip install ib_async MetaTrader5
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

from orderflow.config import InstrumentConfig

# CME micro -> FTMO MT5 symbol (FTMO naming as commonly listed; VERIFY in
# the terminal's Market Watch -- suffixes differ between servers)
FTMO_SYMBOLS = {"MNQ": "US100.cash", "MES": "US500.cash", "MGC": "XAUUSD", "M6E": "EURUSD"}
CME_MONTHS = "FGHJKMNQUVXZ"


@dataclass(slots=True)
class BracketRequest:
    symbol: str              # internal key, e.g. "MNQ"
    direction: int           # +1 buy, -1 sell
    risk: float              # account currency to lose if the stop is hit
    stop_points: float
    target_points: float
    ref_price: float         # signal price (futures); venue re-anchors
    tag: str = ""


@dataclass(slots=True)
class BracketResult:
    ok: bool
    quantity: float = 0.0    # contracts (IBKR) or lots (MT5)
    entry: float = 0.0
    stop: float = 0.0
    target: float = 0.0
    order_id: str = ""
    message: str = ""


class Executor(Protocol):
    def open_bracket(self, req: BracketRequest) -> BracketResult: ...
    def flatten(self, symbol: str) -> None: ...
    def position(self, symbol: str) -> float: ...
    def account(self) -> tuple[float, float]: ...        # (balance, equity)
    def pump(self) -> None: ...                          # let the client process events


# ---------------------------------------------------------------- helpers

def lots_for_risk(risk: float, stop_points: float, tick_size: float, tick_value: float,
                  vol_min: float, vol_step: float, vol_max: float) -> float:
    """MT5 position size so that a stop `stop_points` away loses <= `risk`.
    tick_value = account-currency value of one tick_size move for 1 lot
    (MT5 symbol_info.trade_tick_value, already in account currency).
    Rounded DOWN to vol_step; 0.0 if even vol_min would risk too much."""
    if stop_points <= 0 or tick_size <= 0 or tick_value <= 0:
        return 0.0
    loss_per_lot = stop_points / tick_size * tick_value
    lots = math.floor(risk / loss_per_lot / vol_step + 1e-9) * vol_step
    lots = min(lots, vol_max)
    return round(lots, 8) if lots >= vol_min else 0.0


def round_to(price: float, tick: float) -> float:
    return round(round(price / tick) * tick, 10)


def cme_contract(dbn_symbol: str, current_year: int) -> tuple[str, str]:
    """'MNQZ6' -> ('MNQ', '202612'). The year digit is resolved to the
    nearest year >= current_year - 1 (so a stale config fails loudly at the
    broker instead of silently trading a wrong decade)."""
    root, code, digit = dbn_symbol[:-2], dbn_symbol[-2], int(dbn_symbol[-1])
    month = CME_MONTHS.index(code) + 1
    year = current_year - current_year % 10 + digit
    if year < current_year - 1:
        year += 10
    return root, f"{year}{month:02d}"


# ---------------------------------------------------------------- dry run

class DryRunExecutor:
    """No broker: accepts every bracket, sizes it like IBKR would (contracts
    from $ risk and the instrument's $/point), logs it, holds no position.
    For testing the webhook -> guard -> execution pipeline end to end."""

    def __init__(self, instruments: dict[str, InstrumentConfig], balance: float,
                 log=print, max_contracts: int = 10) -> None:
        self.instruments, self.balance = instruments, balance
        self.log, self.max_contracts = log, max_contracts
        self.orders: list[tuple[BracketRequest, BracketResult]] = []

    def account(self) -> tuple[float, float]:
        return self.balance, self.balance

    def position(self, symbol: str) -> float:
        return 0.0

    def pump(self) -> None:
        pass

    def flatten(self, symbol: str) -> None:
        self.log(f"[dry-run] flatten {symbol}")

    def open_bracket(self, req: BracketRequest) -> BracketResult:
        cfg = self.instruments[req.symbol]
        per = req.stop_points * cfg.point_value
        qty = min(int(req.risk // per), self.max_contracts) if per > 0 else 0
        if qty <= 0:
            return BracketResult(False, message=f"stop {req.stop_points} too wide for risk {req.risk:.2f}")
        sl = round_to(req.ref_price - req.direction * req.stop_points, cfg.tick_size)
        tp = round_to(req.ref_price + req.direction * req.target_points, cfg.tick_size)
        r = BracketResult(True, qty, req.ref_price, sl, tp, f"dry{len(self.orders) + 1}")
        self.orders.append((req, r))
        return r


# ---------------------------------------------------------------- MT5 / FTMO

class MT5Executor:
    """`mt5` is the MetaTrader5 module (injectable for tests)."""

    def __init__(self, instruments: dict[str, InstrumentConfig], symbols: dict[str, str] | None = None,
                 login: int | None = None, password: str | None = None, server: str | None = None,
                 path: str | None = None,
                 magic: int = 770077, deviation_points: int = 20, mt5=None) -> None:
        if mt5 is None:
            import MetaTrader5 as mt5  # noqa: N813 -- Windows only
        self.mt5 = mt5
        self.instruments = instruments
        self.symbols = symbols or FTMO_SYMBOLS
        self.magic, self.deviation = magic, deviation_points
        kw = {k: v for k, v in (("path", path), ("login", login), ("password", password), ("server", server)) if v}
        if not mt5.initialize(**kw):
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        acc = mt5.account_info()
        print(f"MT5: connected to account {getattr(acc, 'login', '?')} on {getattr(acc, 'server', '?')} "
              f"({getattr(acc, 'company', '?')})")
        self.missing = [s for s in self.symbols.values() if not mt5.symbol_select(s, True)]
        if self.missing:
            print(f"MT5: symbols not found on this server: {', '.join(self.missing)} "
                  f"-- alerts for them will be rejected (python mt5_check.py lists the names)")

    def account(self) -> tuple[float, float]:
        a = self.mt5.account_info()
        return a.balance, a.equity

    def pump(self) -> None:
        pass                                     # MT5 calls are synchronous

    def _positions(self, symbol: str):
        return [p for p in (self.mt5.positions_get(symbol=self.symbols[symbol]) or [])
                if p.magic == self.magic]

    def position(self, symbol: str) -> float:
        return sum(p.volume if p.type == self.mt5.POSITION_TYPE_BUY else -p.volume
                   for p in self._positions(symbol))

    def open_bracket(self, req: BracketRequest) -> BracketResult:
        mt5 = self.mt5
        sym = self.symbols[req.symbol]
        info, tick = mt5.symbol_info(sym), mt5.symbol_info_tick(sym)
        if info is None or tick is None:
            return BracketResult(False, message=f"{sym}: no symbol info / tick")
        lots = lots_for_risk(req.risk, req.stop_points, info.trade_tick_size, info.trade_tick_value,
                             info.volume_min, info.volume_step, info.volume_max)
        if lots <= 0:
            return BracketResult(False, message=f"{sym}: stop {req.stop_points} too wide for risk "
                                                f"{req.risk:.2f} at min volume {info.volume_min}")
        price = tick.ask if req.direction > 0 else tick.bid
        sl = round_to(price - req.direction * req.stop_points, info.trade_tick_size)
        tp = round_to(price + req.direction * req.target_points, info.trade_tick_size)
        filling = (mt5.ORDER_FILLING_IOC if info.filling_mode & 2 else
                   mt5.ORDER_FILLING_FOK if info.filling_mode & 1 else mt5.ORDER_FILLING_RETURN)
        r = mt5.order_send({
            "action": mt5.TRADE_ACTION_DEAL, "symbol": sym, "volume": lots,
            "type": mt5.ORDER_TYPE_BUY if req.direction > 0 else mt5.ORDER_TYPE_SELL,
            "price": price, "sl": sl, "tp": tp, "deviation": self.deviation,
            "magic": self.magic, "comment": req.tag[:31],
            "type_time": mt5.ORDER_TIME_GTC, "type_filling": filling,
        })
        if r is None or r.retcode != mt5.TRADE_RETCODE_DONE:
            return BracketResult(False, lots, message=f"order_send failed: "
                                 f"{getattr(r, 'retcode', None)} {getattr(r, 'comment', mt5.last_error())}")
        return BracketResult(True, lots, r.price or price, sl, tp, str(r.order))

    def position_pnl(self, position_id: str) -> float | None:
        """Net result (profit + commission + swap + fee) of all deals of one position --
        this bot's own trade only, even when other bots trade the same account.
        None if MT5 has no deals for it (yet)."""
        try:
            deals = self.mt5.history_deals_get(position=int(position_id))
        except Exception:
            return None
        if not deals:
            return None
        return sum(d.profit + d.commission + d.swap + getattr(d, "fee", 0.0) for d in deals)

    def flatten(self, symbol: str) -> None:
        mt5 = self.mt5
        sym = self.symbols[symbol]
        for p in self._positions(symbol):
            tick = mt5.symbol_info_tick(sym)
            buy = p.type == mt5.POSITION_TYPE_BUY
            mt5.order_send({
                "action": mt5.TRADE_ACTION_DEAL, "symbol": sym, "volume": p.volume,
                "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY,
                "position": p.ticket, "price": tick.bid if buy else tick.ask,
                "deviation": self.deviation, "magic": self.magic, "comment": "flatten",
                "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_IOC,
            })


# ---------------------------------------------------------------- IBKR

class IBKRExecutor:
    """`ib` is a connected ib_async.IB (injectable for tests). Contracts come
    from each InstrumentConfig.dbn_symbol -- keep those on the front month."""

    def __init__(self, instruments: dict[str, InstrumentConfig], host: str = "127.0.0.1",
                 port: int = 7497, client_id: int = 17, ib=None, current_year: int | None = None,
                 max_contracts: int = 10) -> None:
        from datetime import date
        if ib is None:
            from ib_async import IB
            ib = IB()
            ib.connect(host, port, clientId=client_id)
        self.ib = ib
        self.instruments = instruments
        self.max_contracts = max_contracts
        self.year = current_year or date.today().year
        self._contracts: dict[str, object] = {}

    def _contract(self, symbol: str):
        if symbol not in self._contracts:
            from ib_async import Future
            root, month = cme_contract(self.instruments[symbol].dbn_symbol, self.year)
            exch = "COMEX" if root == "MGC" else "CME"
            c = Future(root, lastTradeDateOrContractMonth=month, exchange=exch, currency="USD")
            q = self.ib.qualifyContracts(c)
            if not q:
                raise RuntimeError(f"IBKR could not qualify {root} {month} -- update config dbn_symbol")
            self._contracts[symbol] = q[0]
        return self._contracts[symbol]

    def pump(self) -> None:
        self.ib.sleep(0)                         # process queued IB messages

    def account(self) -> tuple[float, float]:
        v = {x.tag: float(x.value) for x in self.ib.accountSummary()
             if x.tag in ("TotalCashValue", "NetLiquidation") and x.currency == "USD"}
        return v.get("TotalCashValue", 0.0), v.get("NetLiquidation", 0.0)

    def position(self, symbol: str) -> float:
        c = self._contract(symbol)
        return sum(p.position for p in self.ib.positions() if p.contract.conId == c.conId)

    def open_bracket(self, req: BracketRequest) -> BracketResult:
        from ib_async import LimitOrder, MarketOrder, StopOrder
        cfg = self.instruments[req.symbol]
        per = req.stop_points * cfg.point_value
        qty = min(int(req.risk // per), self.max_contracts) if per > 0 else 0
        if qty <= 0:
            return BracketResult(False, message=f"stop {req.stop_points} too wide for risk {req.risk:.2f}")
        c = self._contract(req.symbol)
        buy = req.direction > 0
        act, exit_act = ("BUY", "SELL") if buy else ("SELL", "BUY")
        tp = round_to(req.ref_price + req.direction * req.target_points, cfg.tick_size)
        sl = round_to(req.ref_price - req.direction * req.stop_points, cfg.tick_size)
        parent = MarketOrder(act, qty, transmit=False, orderRef=req.tag[:40])
        parent.orderId = self.ib.client.getReqId()
        take = LimitOrder(exit_act, qty, tp, parentId=parent.orderId, transmit=False, tif="GTC")
        stop = StopOrder(exit_act, qty, sl, parentId=parent.orderId, transmit=True, tif="GTC")
        for o in (parent, take, stop):
            self.ib.placeOrder(c, o)
        return BracketResult(True, qty, req.ref_price, sl, tp, str(parent.orderId))

    def flatten(self, symbol: str) -> None:
        from ib_async import MarketOrder
        c = self._contract(symbol)
        for t in self.ib.openTrades():             # cancel working SL/TP first
            if t.contract.conId == c.conId:
                self.ib.cancelOrder(t.order)
        pos = self.position(symbol)
        if pos:
            self.ib.placeOrder(c, MarketOrder("SELL" if pos > 0 else "BUY", abs(pos)))
