"""python tests/test_options.py  (also pytest-compatible).
Part 1: hand-built definition / trade / statistics records, in Databento's
raw formats (fixed-point 1e-9 prices, UNDEF sentinels, one definition
record per spread leg), exercising every rule in orderflow/options.py.
Part 2 (runs only if the diag_nq_*.py .dbn cache is present -- free, no
download): replays real 2025-11-20 data through OptionsEngine and checks it
reproduces diag_nq_spreads.py's independent pandas numbers exactly."""
import os
from datetime import date, datetime, timezone

from orderflow.core import CT
from orderflow.options import (OptionsEngine, STAT_CLEARED_VOLUME,
                               STAT_OPEN_INTEREST, STAT_SETTLEMENT_PRICE,
                               UNDEF_I64, UNDEF_U64)

S = 1_000_000_000


def ct_ts(*args) -> int:
    return int(datetime(*args, tzinfo=CT).timestamp() * S)


class Rec:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def opt_def(iid, sym, cp, strike, exp_ns, underlying, mult, action="A"):
    return Rec(instrument_id=iid, raw_symbol=sym, asset=sym.split(" ")[0][:-2],
               instrument_class=cp, strike_price=round(strike * S), expiration=exp_ns,
               underlying=underlying, unit_of_measure_qty=round(mult * S),
               security_update_action=action, leg_count=0, leg_index=0,
               leg_instrument_id=0, leg_side="N", leg_ratio_qty_numerator=0,
               leg_ratio_qty_denominator=0)


def leg_def(iid, n, idx, leg_iid, side, ratio):
    return Rec(instrument_id=iid, raw_symbol=f"UD:2V: VT {iid}", asset="QN3",
               instrument_class="T", strike_price=UNDEF_I64, expiration=0,
               underlying="", unit_of_measure_qty=UNDEF_I64,
               security_update_action="A", leg_count=n, leg_index=idx,
               leg_instrument_id=leg_iid, leg_side=side,
               leg_ratio_qty_numerator=ratio, leg_ratio_qty_denominator=1)


def trade(iid, side, price, size, ts):
    return Rec(action="T", side=side, price=round(price * S), size=size,
               instrument_id=iid, ts_event=ts)


def stat(iid, st, qty=UNDEF_I64, price=UNDEF_I64, ts_ref=UNDEF_U64, upd=1):
    return Rec(stat_type=st, instrument_id=iid, quantity=qty, price=price,
               ts_ref=ts_ref, update_action=upd)


# ---------------------------------------------------------------- part 1
EXP_TODAY = ct_ts(2025, 11, 21, 15, 0)          # Fri 15:00 CT expiry
EXP_OLD = ct_ts(2025, 11, 20, 15, 0)
T0 = ct_ts(2025, 11, 21, 9, 0)                  # inside trade date 2025-11-21

eng = OptionsEngine()
trades = []
eng.flow.on_trade(trades.append)
feed = lambda *rs: [x for r in rs for x in eng.process_record(r)]

feed(opt_def(1, "QN3X5 C24300", "C", 24300, EXP_TODAY, "NQZ5", 20),
     opt_def(2, "QN3X5 C24400", "C", 24400, EXP_TODAY, "NQZ5", 20),
     opt_def(3, "MQ3X5 C24300", "C", 24300, EXP_TODAY, "MNQZ5", 2),
     opt_def(4, "Q3DX5 P24000", "P", 24000, EXP_OLD, "NQZ5", 20),
     # vertical: buy 1x C24300, sell 1x C24400 -- one record PER LEG
     leg_def(100, 2, 0, 1, "B", 1), leg_def(100, 2, 1, 2, "A", 1),
     # ratio spread with a futures hedge leg (instrument 999 is not an option)
     leg_def(101, 2, 0, 1, "B", 2), leg_def(101, 2, 1, 999, "A", 1),
     # incomplete spread: only 1 of 2 legs defined so far
     leg_def(102, 2, 0, 1, "B", 1))
reg = eng.registry
assert set(reg.contracts) == {1, 2, 3, 4}
c1 = reg.contracts[1]
assert c1.strike == 24300.0 and c1.cp == "C" and c1.multiplier == 20.0 and c1.product == "QN3"
assert c1.expiry_date == date(2025, 11, 21)
assert reg.contracts[3].future == "NQZ5" and reg.contracts[3].nq_eq == 0.1
assert reg.spreads[100].complete and not reg.spreads[102].complete

# outright: buyer aggressed 10 @ 12.50 on NQ, seller 5 on MNQ
out = feed(trade(1, "B", 12.50, 10, T0), trade(3, "A", 12.25, 5, T0 + 1))
assert [(t.source, t.size, t.sign) for t in out] == [("outright", 10, 1), ("outright", 5, -1)]
assert out[0].premium_usd == 12.50 * 10 * 20
assert eng.flow.dte(out[0]) == 0

# spread 100, SELLER aggressed 3: legs flip -> C24300 -3 (sold), C24400 +3 (bought)
legs = feed(trade(100, "A", 1.75, 3, T0 + 2))
assert [(t.contract.instrument_id, t.size, t.sign, t.source, t.price) for t in legs] == \
    [(1, 3, -1, "leg", None), (2, 3, 1, "leg", None)]
assert all(t.spread_id == 100 for t in legs)

# spread 101: ratio 2 on the option leg, futures leg counted separately
legs = feed(trade(101, "B", 3.0, 4, T0 + 3))
assert [(t.contract.instrument_id, t.size, t.sign) for t in legs] == [(1, 8, 1)]
assert eng.flow.non_option_leg_volume == 4

# unknown instrument and incomplete spread -> nothing emitted, counted
assert feed(trade(555, "B", 1.0, 7, T0 + 4), trade(102, "B", 1.0, 2, T0 + 5)) == []
assert eng.flow.unknown_volume == 9
assert len(trades) == 5

# session StrikeFlow: NQ-equivalent, MNQ at 0.1, legs in their own channel
sf = eng.flow.strikes[("NQZ5", date(2025, 11, 21), 24300.0, "C")]
assert sf.buy_volume == 10 and abs(sf.sell_volume - 0.5) < 1e-9
assert abs(sf.net - 9.5) < 1e-9
assert sf.leg_volume == 3 + 8 and sf.leg_net == -3 + 8
assert abs(sf.volume - (10 + 0.5 + 11)) < 1e-9
assert sf.premium_usd == 12.50 * 10 * 20 + 12.25 * 5 * 2
sf2 = eng.flow.strikes[("NQZ5", date(2025, 11, 21), 24400.0, "C")]
assert sf2.buy_volume == 0 and sf2.leg_net == 3

# session rollover at 17:00 CT resets totals (real Friday opens are Sunday
# 17:00 CT; only the reset and trade-date rule are checked here)
eng.process_record(trade(2, "B", 1.0, 1, ct_ts(2025, 11, 21, 17, 5)))
assert list(eng.flow.strikes) == [("NQZ5", date(2025, 11, 21), 24400.0, "C")]
assert eng.flow.trade_date(ct_ts(2025, 11, 21, 17, 5)) == date(2025, 11, 22)
assert eng.flow.trade_date(ct_ts(2025, 11, 21, 15, 59)) == date(2025, 11, 21)

# statistics: OI with ts_ref (= previous day), settlement, UNDEF ignored, DELETE
ref = int(datetime(2025, 11, 20, tzinfo=timezone.utc).timestamp() * S)   # real ts_ref: UTC midnight
feed(stat(1, STAT_OPEN_INTEREST, qty=1000, ts_ref=ref),
     stat(3, STAT_OPEN_INTEREST, qty=500, ts_ref=ref),
     stat(4, STAT_OPEN_INTEREST, qty=50, ts_ref=ref),          # expired contract
     stat(2, STAT_OPEN_INTEREST),                               # UNDEF quantity
     stat(1, STAT_SETTLEMENT_PRICE, price=round(11.5 * S)),
     stat(1, STAT_CLEARED_VOLUME, qty=321),
     stat(1, 8, price=round(9.0 * S)))                          # HIGHEST_BID: ignored
oi = eng.oi
assert oi.oi == {1: 1000, 3: 500, 4: 50} and oi.settlement == {1: 11.5}
assert oi.cleared_volume == {1: 321} and oi.ref_date[1] == date(2025, 11, 20)
assert oi.by_strike(date(2025, 11, 21)) == {("NQZ5", date(2025, 11, 21), 24300.0, "C"): 1050.0}
feed(stat(3, STAT_OPEN_INTEREST, upd=2))
assert 3 not in oi.oi

# real files carry D's preliminary settle, THEN D-1's final: newer ref wins
d20 = int(datetime(2025, 11, 20, tzinfo=timezone.utc).timestamp() * S)
d21 = int(datetime(2025, 11, 21, tzinfo=timezone.utc).timestamp() * S)
feed(stat(2, STAT_SETTLEMENT_PRICE, price=round(7.0 * S), ts_ref=d21),
     stat(2, STAT_SETTLEMENT_PRICE, price=round(6.0 * S), ts_ref=d20))
assert oi.settlement[2] == 7.0 and oi.settlement_date[2] == date(2025, 11, 21)
feed(stat(2, STAT_SETTLEMENT_PRICE, price=round(7.25 * S), ts_ref=d21))   # same day: update
assert oi.settlement[2] == 7.25

# definition DELETE and prune
feed(opt_def(2, "QN3X5 C24400", "C", 24400, EXP_TODAY, "NQZ5", 20, action="D"))
assert 2 not in reg.contracts
assert reg.prune_expired(date(2025, 11, 21)) == 1 and 4 not in reg.contracts
print("part 1 passed: definitions, legs, signs, ratios, unknowns, NQ-eq flow, session reset, OI")


# ---------------------------------------------------------------- part 2
def test_real_nov20():
    root = os.path.join(os.path.dirname(__file__), "..")
    need = [f"{s}_{g}_2025-11-20.dbn" for s in ("definition", "tbbo")
            for g in ("NQ_OPT", "MNQ_OPT", "NQ_WEEKLY", "MNQ_WEEKLY")]
    need += [f"statistics_{g}_2025-11-21.dbn" for g in ("NQ_OPT", "MNQ_OPT", "NQ_WEEKLY", "MNQ_WEEKLY")]
    if not all(os.path.exists(os.path.join(root, f)) for f in need):
        print("part 2 skipped: diag .dbn cache not present")
        return
    import heapq

    import databento as db
    stores = [iter(db.DBNStore.from_file(os.path.join(root, f)))
              for f in need if not f.startswith("statistics")]
    e = OptionsEngine()
    vol: dict[int, int] = {}
    src = {"outright": 0, "leg": 0}
    signed = {("outright", "C"): 0, ("outright", "P"): 0, ("leg", "C"): 0, ("leg", "P"): 0}

    @e.flow.on_trade
    def count(t):
        vol[t.contract.instrument_id] = vol.get(t.contract.instrument_id, 0) + t.size
        src[t.source] += t.size
        signed[(t.source, t.contract.cp)] += t.sign * t.size

    for rec in heapq.merge(*stores, key=lambda r: r.ts_recv):
        e.process_record(rec)
    # expected values from diag_nq_spreads.py (pandas, independent code path)
    assert src == {"outright": 121_636, "leg": 61_206}, src
    assert e.flow.non_option_leg_volume == 10 and e.flow.unknown_volume == 0
    assert signed == {("outright", "C"): -1_299, ("outright", "P"): 4_370,
                      ("leg", "C"): 735, ("leg", "P"): -569}, signed

    # 2025-11-21 statistics carry 2025-11-20 cleared volume + OI
    for f in need:
        if f.startswith("statistics"):
            for rec in db.DBNStore.from_file(os.path.join(root, f)):
                e.process_record(rec)
    cv = {i: q for i, q in e.oi.cleared_volume.items() if i in e.registry.contracts}
    total = sum(cv.values())
    assert total == 185_509, total
    assert abs(100 * sum(vol.values()) / total - 98.6) < 0.05
    assert set(e.oi.ref_date.values()) == {date(2025, 11, 20)}
    print(f"part 2 passed: real 2025-11-20 replay = outright {src['outright']:,} + "
          f"legs {src['leg']:,} = {100 * sum(vol.values()) / total:.1f}% of CME cleared volume")


if __name__ == "__main__":
    test_real_nov20()
    print("ALL OPTIONS TESTS PASSED")
