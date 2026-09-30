"""run_mt5_btm.reconcile against a FAKE broker (no MT5, no orders): position
changes, lot size from the emergency-stop risk, guard blocks, restart safety."""
from orderflow.execution import BracketResult, lots_for_risk
from orderflow.guard import AccountGuard, GuardConfig
from orderflow.live_exec import ExecutionWorker
from run_mt5_btm import KEY, reconcile


class FakeMT5Ex:
    """US100.cash spec: tick 0.01, tick value 0.01 (= $1 per point per lot), lots 0.01 .. 100."""
    def __init__(self, equity=25000.0):
        self.pos, self.orders, self.eq = 0.0, [], equity

    def account(self):
        return self.eq, self.eq

    def pump(self):
        pass

    def position(self, symbol):
        return self.pos

    def open_bracket(self, req):
        lots = lots_for_risk(req.risk, req.stop_points, 0.01, 0.01, 0.01, 0.01, 100)
        self.pos = req.direction * lots
        self.orders.append(("open", req.direction, lots, req.stop_points, req.target_points))
        return BracketResult(True, lots, req.ref_price, req.ref_price - req.direction * req.stop_points,
                             req.ref_price + req.direction * req.target_points, "1")

    def flatten(self, symbol):
        self.orders.append(("flatten",))
        self.pos = 0.0


def setup(equity=25000.0):
    ex = FakeMT5Ex(equity)
    w = ExecutionWorker(lambda: ex, AccountGuard(GuardConfig(25000, 5.0, 10.0, max_trades_per_day=99,
                                                             max_consecutive_losses=99)), log=lambda s: None)
    w.ex = ex
    return ex, w


ts = 1_790_000_000 * 10**9
ex, w = setup()
assert reconcile(w, ex, 1, 30000.0, 0.4, 1.5, ts) == "opened long"
assert ex.pos == 0.4 and ex.orders[-1][1:] == (1, 0.4, 450.0, 4500.0)      # 0.4 lot, stop 1.5% = 450 pts
assert reconcile(w, ex, 1, 30010.0, 0.4, 1.5, ts) == "" and len(ex.orders) == 1   # already long: nothing
assert reconcile(w, ex, -1, 29990.0, 0.4, 1.5, ts) == "closed long, opened short" and ex.pos == -0.4
assert reconcile(w, ex, 0, 29980.0, 0.4, 1.5, ts) == "closed short" and ex.pos == 0
assert reconcile(w, ex, 0, 29980.0, 0.4, 1.5, ts) == ""
# restart mid-trade: a fresh worker, the account already holds BTM long -> a flat target closes it
ex2, w2 = setup()
ex2.pos = 0.4
assert reconcile(w2, ex2, 0, 30000.0, 0.4, 1.5, ts) == "closed long" and ex2.pos == 0
# guard: account already near FTMO's total floor -> the entry is blocked, nothing opened
ex3, w3 = setup(equity=22700.0)
assert "NOT opened" in reconcile(w3, ex3, 1, 30000.0, 0.4, 1.5, ts) and ex3.pos == 0 and not ex3.orders
print("BTM live reconcile passed - open / hold / flip / flatten / restart / guard block (fake broker)")
