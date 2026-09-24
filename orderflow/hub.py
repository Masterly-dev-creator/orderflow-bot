"""MarketDataHub: per-instrument state, record normalization, bar fan-out."""
from __future__ import annotations

from typing import Callable

from orderflow.aggregator import FootprintAggregator
from orderflow.config import InstrumentConfig
from orderflow.core import FootprintBar, OrderBook, Trade

FIXED_PRICE_SCALE = 1_000_000_000  # Databento DBN prices are fixed-point ints, 1e-9 per unit


def _norm(v) -> str:
    """Databento enum/char -> single-char string ('A','B','F',...)."""
    v = getattr(v, "value", v)
    return str(v)[:1].upper()


class MarketDataHub:
    def __init__(self) -> None:
        self.instruments: dict[str, tuple[InstrumentConfig, OrderBook, FootprintAggregator]] = {}
        self.bar_handlers: list[Callable[[str, FootprintBar], None]] = []
        self.trade_handlers: list[Callable[[str, Trade], None]] = []

    def register(self, cfg: InstrumentConfig) -> None:
        self.instruments[cfg.symbol] = (cfg, OrderBook(), FootprintAggregator(cfg))

    def on_bar(self, fn: Callable[[str, FootprintBar], None]) -> Callable:
        """Phase 2 hooks in here: it receives every closed footprint bar."""
        self.bar_handlers.append(fn)
        return fn

    def on_trade(self, fn: Callable[[str, Trade], None]) -> Callable:
        """Every priced trade, BEFORE it is aggregated -- so a bar handler
        that fires on this trade's bar close sees exits up to the prior
        trade, and a signal from that close fills on the next trade."""
        self.trade_handlers.append(fn)
        return fn

    def process_record(self, symbol: str, rec) -> None:
        cfg, book, agg = self.instruments[symbol]
        action = _norm(rec.action)
        side = _norm(rec.side)
        tick = round(float(rec.price) / FIXED_PRICE_SCALE / cfg.tick_size)
        trade: Trade | None = book.apply(
            action, side, tick, int(rec.size),
            int(getattr(rec, "order_id", 0) or 0), rec.ts_event,
        )
        if trade is None:
            return
        trade.price = trade.tick * cfg.tick_size
        for fn in self.trade_handlers:
            fn(symbol, trade)
        for bar in agg.on_trade(trade):
            bb, ba = book.best_bid(), book.best_ask()
            if bb is not None:
                bar.best_bid = bb * cfg.tick_size
            if ba is not None:
                bar.best_ask = ba * cfg.tick_size
            for fn in self.bar_handlers:
                fn(symbol, bar)