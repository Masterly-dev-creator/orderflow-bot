"""ExecutionWorker: the ONE thread that talks to the broker.

ib_async must be driven from the thread (event loop) that connected, and
MT5 is not thread-safe, while Databento delivers each symbol on its own
thread. So bar handlers only enqueue; this worker creates the executor
inside its own thread and does, per command:
  signal  -> AccountGuard.allow_entry -> Executor.open_bracket (if flat)
  tick    -> AccountGuard.must_flatten -> flatten everything; detect
             broker-side SL/TP closes (position went to 0) and book the
             realized PnL into the guard's loss streak
  flatten -> Executor.flatten(symbol)
"""
from __future__ import annotations

import asyncio
import queue
import threading
from typing import Callable

from orderflow.execution import BracketRequest, Executor
from orderflow.guard import AccountGuard


class ExecutionWorker:
    def __init__(self, make_executor: Callable[[], Executor], guard: AccountGuard,
                 log: Callable[[str], None] = print) -> None:
        self.make_executor = make_executor
        self.guard = guard
        self.log = log
        self.q: queue.Queue = queue.Queue()
        self.open_balance: dict[str, float] = {}     # symbol -> balance when opened
        self.open_ids: dict[str, str] = {}           # symbol -> broker order / position id
        self.ready = threading.Event()
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, daemon=True, name="execution")

    def start(self) -> "ExecutionWorker":
        self.thread.start()
        self.ready.wait(30)
        if self.error:
            raise RuntimeError(f"executor failed to start: {self.error}") from self.error
        return self

    # called from any thread
    def signal(self, req: BracketRequest, ts: int) -> None:
        self.q.put(("signal", req, ts))

    def tick(self, ts: int) -> None:
        self.q.put(("tick", None, ts))

    def flatten(self, symbol: str, ts: int) -> None:
        self.q.put(("flatten", symbol, ts))

    def stop(self) -> None:
        self.q.put(("stop", None, 0))

    # worker thread
    def _run(self) -> None:
        asyncio.set_event_loop(asyncio.new_event_loop())      # for ib_async
        try:
            self.ex = self.make_executor()
        except BaseException as e:                             # surface in start()
            self.error = e
            self.ready.set()
            return
        self.ready.set()
        while True:
            try:
                kind, arg, ts = self.q.get(timeout=0.5)
            except queue.Empty:
                self.ex.pump()
                continue
            try:
                if kind == "stop":
                    return
                self.handle(kind, arg, ts)
            except Exception as e:                             # keep the worker alive
                self.log(f"[exec] {kind} failed: {e!r}")
            self.ex.pump()

    def handle(self, kind: str, arg, ts: int) -> None:
        ex, g = self.ex, self.guard
        balance, equity = ex.account()
        if kind == "flatten":
            ex.flatten(arg)
            return
        # book broker-side closes (SL/TP hit) before anything else. Realized
        # PnL = balance change since the open -- approximate if several
        # symbols close between two checks.
        for sym in list(self.open_balance):
            if ex.position(sym) == 0:
                pnl = balance - self.open_balance.pop(sym)
                pid = self.open_ids.pop(sym, None)
                own = getattr(ex, "position_pnl", None)
                if own and pid:                                # MT5: this bot's deals only -- another bot's
                    exact = own(pid)                           # trades on the same account must not count
                    if exact is not None:
                        pnl = exact
                g.on_close(pnl)
                self.log(f"[exec] {sym} closed at broker, realized {pnl:+,.2f}; "
                         f"loss streak {g.consecutive_losses}")
        why = g.must_flatten(ts, balance, equity)
        if why and self.open_balance:
            for sym in list(self.open_balance):
                ex.flatten(sym)
            self.log(f"[exec] FLATTEN ALL: {why}")
        if kind != "signal":
            return
        req: BracketRequest = arg
        if ex.position(req.symbol) != 0 or req.symbol in self.open_balance:
            return                                             # one position per symbol
        why = g.allow_entry(ts, balance, equity, req.risk)
        if why:
            self.log(f"[exec] {req.symbol} entry blocked: {why}")
            return
        r = ex.open_bracket(req)
        if not r.ok:
            self.log(f"[exec] {req.symbol} order rejected: {r.message}")
            return
        g.on_open(ts, balance)
        self.open_balance[req.symbol] = balance
        self.open_ids[req.symbol] = r.order_id
        self.log(f"[exec] {req.symbol} {'BUY' if req.direction > 0 else 'SELL'} {r.quantity:g} "
                 f"@ ~{r.entry:g}  SL {r.stop:g}  TP {r.target:g}  id {r.order_id}  [{req.tag}]")
