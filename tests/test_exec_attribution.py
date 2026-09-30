"""ExecutionWorker books a closed trade with the bot's OWN deals (position_pnl), so
another bot's P&L on the same account cannot trip this bot's loss streak."""
from orderflow.execution import BracketRequest, BracketResult
from orderflow.guard import AccountGuard, GuardConfig
from orderflow.live_exec import ExecutionWorker


class FakeEx:
    def __init__(self):
        self.bal, self.pos, self.pnl = 25000.0, 0.0, {}

    def account(self):
        return self.bal, self.bal

    def pump(self):
        pass

    def position(self, s):
        return self.pos

    def open_bracket(self, req):
        self.pos = 1.0
        return BracketResult(True, 1.0, req.ref_price, 0, 0, "4242")

    def flatten(self, s):
        self.pos = 0.0

    def position_pnl(self, pid):
        return self.pnl.get(pid)


ts = 1_790_000_000 * 10**9
ex = FakeEx()
g = AccountGuard(GuardConfig(25000, 5.0, 10.0))
w = ExecutionWorker(lambda: ex, g, log=lambda s: None)
w.ex = ex
w.handle("signal", BracketRequest("MNQ", 1, 175.0, 20.0, 40.0, 30000.0, "t"), ts)
assert "MNQ" in w.open_balance and w.open_ids["MNQ"] == "4242"
# while this bot's trade is open, ANOTHER bot on the account loses $300; this trade then wins $80
ex.bal += -300 + 80
ex.pos = 0.0
ex.pnl["4242"] = 80.0
w.handle("tick", None, ts + 60 * 10**9)
assert g.consecutive_losses == 0, "the other bot's loss was booked as this bot's"
# fallback without position_pnl: balance difference (old behaviour)
del FakeEx.position_pnl
ex2 = FakeEx()
g2 = AccountGuard(GuardConfig(25000, 5.0, 10.0))
w2 = ExecutionWorker(lambda: ex2, g2, log=lambda s: None)
w2.ex = ex2
w2.handle("signal", BracketRequest("MNQ", 1, 175.0, 20.0, 40.0, 30000.0, "t"), ts)
ex2.bal -= 50
ex2.pos = 0.0
w2.handle("tick", None, ts + 60 * 10**9)
assert g2.consecutive_losses == 1
print("execution attribution passed - own-deal P&L used, other bots' P&L ignored; balance fallback intact")
