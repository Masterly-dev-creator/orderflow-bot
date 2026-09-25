"""python -m tests.test_netdrift  (also pytest-compatible).
Net Drift sign conventions, anchor/reset, outright-only, DTE filter, at()."""
from datetime import datetime

from orderflow.core import CT
from orderflow.netdrift import NetDrift
from orderflow.options import OptionContract, OptionTrade

S = 1_000_000_000


def ts(d, h, m):
    return int(datetime(2025, 11, d, h, m, tzinfo=CT).timestamp()) * S


EXP0 = ts(21, 15, 0)                      # same-day expiry (Nov 21)
EXP7 = ts(28, 15, 0)
CALL = OptionContract(1, "QN3X5 C24300", "QN3", "C", 24300.0, EXP0, "NQZ5", 20.0)
PUT = OptionContract(2, "QN3X5 P24000", "QN3", "P", 24000.0, EXP0, "NQZ5", 20.0)
MCALL = OptionContract(3, "MQ3X5 C24300", "MQ3", "C", 24300.0, EXP0, "MNQZ5", 2.0)
FAR = OptionContract(4, "QNEX5 C25000", "QNE", "C", 25000.0, EXP7, "NQZ5", 20.0)


def tr(c, size, sign, price, t, source="outright"):
    return OptionTrade(t, c, size, sign, price, source)


nd = NetDrift(record=True)
nd.on_trade(tr(CALL, 5, +1, 10.0, ts(21, 8, 0)))          # before 08:30: ignored
assert nd.drift == 0 and not nd.history
nd.on_trade(tr(CALL, 5, +1, 10.0, ts(21, 8, 31)))         # calls bought: +1,000
nd.on_trade(tr(PUT, 2, +1, 25.0, ts(21, 8, 32)))          # puts bought:  -1,000 to drift
nd.on_trade(tr(PUT, 4, -1, 25.0, ts(21, 8, 33)))          # puts sold:    +2,000 to drift
nd.on_trade(tr(MCALL, 10, -1, 10.0, ts(21, 8, 34)))       # MNQ calls sold: -200
assert nd.net_call == 1000 - 200 and nd.net_put == 1000 - 2000
assert nd.drift == 800 - (-1000) == 1800
nd.on_trade(tr(CALL, 5, +1, None, ts(21, 8, 35), source="leg"))   # spread leg: no premium
nd.on_trade(tr(CALL, 5, 0, 10.0, ts(21, 8, 36)))                  # unknown side
assert nd.drift == 1800
# at(): as-of lookup, no lookahead
assert nd.at(ts(21, 8, 30)) == 0.0
assert nd.at(ts(21, 8, 31)) == 1000.0
assert nd.at(ts(21, 8, 32) + 30 * S) == 0.0               # after the put buy: 1000 - 1000
assert nd.at(ts(21, 12, 0)) == 1800.0
# next day: resets at the anchor; at() does not carry yesterday
nd.on_trade(tr(CALL, 1, +1, 5.0, ts(22, 9, 0)))
assert nd.drift == 100.0 and nd.at(ts(22, 8, 45)) == 0.0

# DTE filter: same-day expiries only
z = NetDrift(max_dte=0)
z.on_trade(tr(FAR, 5, +1, 10.0, ts(21, 9, 0)))
z.on_trade(tr(CALL, 1, +1, 10.0, ts(21, 9, 1)))
assert z.drift == 200.0
print("ALL NET DRIFT TESTS PASSED — signs, anchor/reset, outright-only, DTE filter, as-of lookup")
