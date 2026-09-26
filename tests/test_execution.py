"""python -m tests.test_execution  (also pytest-compatible).
AccountGuard (FTMO-style limits, Prague day roll, streaks, news, weekend),
sizing helpers, CME contract parsing, MT5Executor against a fake MetaTrader5
module, and ExecutionWorker against a fake broker. No broker needed."""
import time as _time
from datetime import datetime
from types import SimpleNamespace

from orderflow.config import INSTRUMENTS
from orderflow.core import CT
from orderflow.execution import FTMO_SYMBOLS, BracketRequest, BracketResult, MT5Executor, cme_contract, lots_for_risk
from orderflow.guard import PRAGUE, AccountGuard, GuardConfig
from orderflow.live_exec import ExecutionWorker

S = 1_000_000_000


def ts(*a, tz=CT):
    return int(datetime(*a, tzinfo=tz).timestamp()) * S


# ---------------------------------------------------------------- guard
g = AccountGuard(GuardConfig(100_000, news_blackouts_ct=[("07:30", 3)]))
T = ts(2025, 11, 19, 9, 0)                                   # Wednesday
assert g.daily_floor() == 95_000 and g.total_floor() == 90_000
assert g.allow_entry(T, 100_000, 100_000, 300) == ""
# daily room with buffer 0.8: 5000 - 1000 = 4000
assert g.allow_entry(T, 100_000, 100_000, 4_000) == ""
assert "daily room" in g.allow_entry(T, 100_000, 100_000, 4_001)
# after a -3,500 day, room is 500
assert "daily room" in g.allow_entry(T, 100_000, 96_500, 600)
assert g.allow_entry(T, 100_000, 96_500, 500) == ""
# near the floor -> flatten
assert g.must_flatten(T, 100_000, 95_200) != ""
# total floor dominates when the account is already down
g2 = AccountGuard(GuardConfig(100_000))
assert "total room" in g2.allow_entry(T, 91_500, 91_500, 600)     # 1,500 - 1,000 = 500 room
# streaks and trade count
for _ in range(3):
    g.on_open(T, 100_000)
    g.on_close(-300)
assert "losses in a row" in g.allow_entry(T, 100_000, 99_100, 300)
g.on_close(+50)
assert g.consecutive_losses == 0
g3 = AccountGuard(GuardConfig(100_000, max_trades_per_day=2))
g3.on_open(T, 100_000), g3.on_open(T, 100_000)
assert "max 2 trades" in g3.allow_entry(T, 100_000, 100_000, 300)
# day rolls at midnight PRAGUE (= 17:00 CT in winter) -> counters reset, new start balance
nxt = ts(2025, 11, 20, 0, 1, tz=PRAGUE)
assert g3.allow_entry(nxt, 99_000, 99_000, 300) == "" and g3.day_start_balance == 99_000
assert g3.daily_floor() == 94_000                          # 5% of INITIAL from today's start
# news blackout and weekend
assert "news" in g.allow_entry(ts(2025, 11, 20, 7, 32), 100_000, 100_000, 300)
assert "weekend" in g.must_flatten(ts(2025, 11, 21, 15, 51), 100_000, 100_000)
assert AccountGuard(GuardConfig(100_000, weekend_flat=False)).must_flatten(
    ts(2025, 11, 21, 15, 51), 100_000, 100_000) == ""
print("guard passed")

# ---------------------------------------------------------------- helpers
# US100-style CFD: tick 0.01, $0.01 per tick per lot (=$1/pt/lot); $300 risk, 40pt stop -> 7.5 lots
assert lots_for_risk(300, 40, 0.01, 0.01, 0.01, 0.01, 100) == 7.5
assert lots_for_risk(300, 40, 0.01, 0.01, 0.01, 0.1, 100) == 7.5
assert lots_for_risk(300, 45, 0.01, 0.01, 0.01, 0.1, 100) == 6.6       # floor to step
assert lots_for_risk(1, 400, 0.01, 0.01, 0.01, 0.01, 100) == 0.0        # below min lot
assert lots_for_risk(1e9, 1, 0.01, 0.01, 0.01, 0.01, 50) == 50          # max lot cap
assert cme_contract("MNQZ6", 2026) == ("MNQ", "202612")
assert cme_contract("MNQH7", 2026) == ("MNQ", "202703")
assert cme_contract("MNQZ5", 2026) == ("MNQ", "202512")                 # stale config -> broker rejects
assert cme_contract("M6EU6", 2026) == ("M6E", "202609")
print("helpers passed")


# ---------------------------------------------------------------- MT5 (fake module)
class FakeMT5:
    TRADE_ACTION_DEAL, ORDER_TYPE_BUY, ORDER_TYPE_SELL = 1, 0, 1
    ORDER_TIME_GTC, ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 0, 1, 2
    TRADE_RETCODE_DONE, POSITION_TYPE_BUY, POSITION_TYPE_SELL = 10009, 0, 1

    def __init__(self):
        self.sent, self.positions = [], []

    def initialize(self, **kw):
        self.init_kw = kw
        return True

    def symbol_select(self, s, on):
        return True

    def last_error(self):
        return (0, "ok")

    def account_info(self):
        return SimpleNamespace(balance=100_000.0, equity=100_050.0)

    def symbol_info(self, s):
        return SimpleNamespace(trade_tick_size=0.01, trade_tick_value=0.01, volume_min=0.01,
                               volume_step=0.01, volume_max=100.0, filling_mode=2)

    def symbol_info_tick(self, s):
        return SimpleNamespace(bid=21000.00, ask=21000.50)

    def order_send(self, req):
        self.sent.append(req)
        return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, price=req["price"], order=555, comment="")

    def positions_get(self, symbol=None):
        return [p for p in self.positions if p.symbol == symbol]


fake = FakeMT5()
ex = MT5Executor(INSTRUMENTS, login=123, password="x", server="FTMO-Demo", mt5=fake)
assert fake.init_kw == {"login": 123, "password": "x", "server": "FTMO-Demo"}
r = ex.open_bracket(BracketRequest("MNQ", 1, 300, 40.0, 60.0, 24500.0, "score +4"))
o = fake.sent[-1]
assert r.ok and r.quantity == 7.5 and o["symbol"] == "US100.cash"
assert o["type"] == fake.ORDER_TYPE_BUY and o["price"] == 21000.50          # buys at the ask
assert o["sl"] == 20960.50 and o["tp"] == 21060.50                          # distances, not futures prices
assert o["type_filling"] == fake.ORDER_FILLING_IOC and o["magic"] == ex.magic
r = ex.open_bracket(BracketRequest("MNQ", -1, 300, 40.0, 60.0, 24500.0))
o = fake.sent[-1]
assert o["price"] == 21000.00 and o["sl"] == 21040.00 and o["tp"] == 20940.00
assert not ex.open_bracket(BracketRequest("MNQ", 1, 0.5, 400.0, 60.0, 24500.0)).ok   # too small
# position + flatten only touch this bot's magic number
fake.positions = [SimpleNamespace(symbol="US100.cash", volume=7.5, type=0, magic=ex.magic, ticket=9),
                  SimpleNamespace(symbol="US100.cash", volume=1.0, type=1, magic=1, ticket=10)]
assert ex.position("MNQ") == 7.5
n = len(fake.sent)
ex.flatten("MNQ")
assert len(fake.sent) == n + 1 and fake.sent[-1]["position"] == 9
assert fake.sent[-1]["type"] == fake.ORDER_TYPE_SELL and fake.sent[-1]["price"] == 21000.00
assert ex.missing == []
# other MT5 firms (e.g. FundedNext): custom names, logged-in terminal, missing symbols reported
from run_webhook import parse_symbol_map
m = parse_symbol_map("mnq = NDX100, MES=SPX500")
assert m["MNQ"] == "NDX100" and m["MES"] == "SPX500" and m["MGC"] == "XAUUSD"
assert parse_symbol_map("") == FTMO_SYMBOLS
for bad in ("MNQ", "MNQ=", "ES=SPX500"):
    try:
        parse_symbol_map(bad)
        raise AssertionError(bad)
    except ValueError:
        pass
fake2 = FakeMT5()
fake2.symbol_select = lambda s, on: s != "SPX500"
ex2 = MT5Executor(INSTRUMENTS, m, mt5=fake2)
assert fake2.init_kw == {} and ex2.missing == ["SPX500"]
fake3 = FakeMT5()
MT5Executor(INSTRUMENTS, mt5=fake3, path=r"C:\FTMO\terminal64.exe")
assert fake3.init_kw == {"path": r"C:\FTMO\terminal64.exe"}     # picks the terminal when several are installed
ex2.open_bracket(BracketRequest("MNQ", 1, 300, 40.0, 60.0, 24500.0))
assert fake2.sent[-1]["symbol"] == "NDX100"
print("MT5 executor passed")


# ---------------------------------------------------------------- worker (fake broker)
class FakeBroker:
    def __init__(self):
        self.balance = self.equity = 100_000.0
        self.pos = {}
        self.opened, self.flattened = [], []

    def account(self):
        return self.balance, self.equity

    def position(self, s):
        return self.pos.get(s, 0)

    def open_bracket(self, req):
        self.opened.append(req)
        self.pos[req.symbol] = req.direction
        return BracketResult(True, 1, req.ref_price, 0, 0, "1")

    def flatten(self, s):
        self.flattened.append(s)
        self.pos[s] = 0

    def pump(self):
        pass


broker = FakeBroker()
logs = []
w = ExecutionWorker(lambda: broker, AccountGuard(GuardConfig(100_000, max_consecutive_losses=2)),
                    log=logs.append).start()


def drain():
    for _ in range(100):
        if w.q.empty():
            _time.sleep(0.05)
            return
        _time.sleep(0.02)


req = BracketRequest("MNQ", 1, 300, 40, 60, 24500)
w.signal(req, T)
w.signal(req, T)                                  # already in a position -> ignored
drain()
assert len(broker.opened) == 1
broker.pos["MNQ"] = 0                              # broker-side stop hit
broker.balance = broker.equity = 99_700
w.tick(T)
w.signal(req, T)                                   # books the loss, then opens again
drain()
assert len(broker.opened) == 2 and any("realized -300.00" in m for m in logs)
broker.pos["MNQ"] = 0
broker.balance = broker.equity = 99_400
w.tick(T)
w.signal(req, T)                                   # 2 losses in a row -> blocked
drain()
assert len(broker.opened) == 2 and any("losses in a row" in m for m in logs)
w.flatten("MES", T)
drain()
assert broker.flattened == ["MES"]
w.stop()
# executor that fails to start surfaces in start()
try:
    ExecutionWorker(lambda: (_ for _ in ()).throw(RuntimeError("no TWS")),
                    AccountGuard(GuardConfig(1))).start()
    raise AssertionError("should raise")
except RuntimeError as e:
    assert "no TWS" in str(e)
print("ALL EXECUTION TESTS PASSED — guard limits, sizing, contract months, MT5 orders, worker")
