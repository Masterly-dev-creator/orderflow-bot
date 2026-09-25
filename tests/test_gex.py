"""python -m tests.test_gex  (also pytest-compatible).
Part 1: Black-76 math and GexModel on synthetic settlements generated from
known forwards / vols -- every recovered number is checked against the
truth it was built from. Part 2 (only if the diag .dbn cache is present --
free): real 2025-11-21 settlements must give consistent parity forwards
and plausible IVs."""
import math
import os
from datetime import datetime, timezone

import numpy as np

from orderflow.core import CT
from orderflow.gex import GexModel, _norm_cdf, black76, black76_gamma, implied_vol
from orderflow.options import (OptionContract, OptionsEngine, STAT_OPEN_INTEREST,
                               STAT_SETTLEMENT_PRICE)

S = 1_000_000_000
R = 0.04

# ---------------------------------------------------------------- math
x = np.linspace(-6, 6, 241)
exact = np.array([0.5 * (1 + math.erf(v / math.sqrt(2))) for v in x])
assert np.max(np.abs(_norm_cdf(x) - exact)) < 2e-7

F, T = 20000.0, 30 / 365
K = np.array([18000, 19500, 20000, 20500, 22000], dtype=float)
sig = np.array([0.35, 0.25, 0.20, 0.18, 0.22])
for call in (True, False):
    px = black76(F, K, T, sig, R, call)
    assert np.max(np.abs(implied_vol(px, F, K, T, R, call) - sig)) < 1e-6
# gamma == finite-difference second derivative of an EXACT (math.erf) call
# price -- the fast cdf's 1e-7 error would swamp a 2nd difference / h^2
def exact_call(f, k, t, s):
    sd = s * math.sqrt(t)
    d1 = (math.log(f / k) + 0.5 * sd * sd) / sd
    n = lambda v: 0.5 * (1 + math.erf(v / math.sqrt(2)))
    return math.exp(-R * t) * (f * n(d1) - k * n(d1 - sd))


h = 1.0
fd = np.array([(exact_call(F + h, k, T, s) - 2 * exact_call(F, k, T, s)
                + exact_call(F - h, k, T, s)) / h ** 2 for k, s in zip(K, sig)])
assert np.max(np.abs(black76_gamma(F, K, T, sig, R) - fd) / fd) < 1e-4
# put-call parity of the pricer itself
c, p = black76(F, K, T, sig, R, True), black76(F, K, T, sig, R, False)
assert np.max(np.abs((c - p) - math.exp(-R * T) * (F - K))) < 1e-6
# below-intrinsic price -> NaN
assert np.isnan(implied_vol(np.array([1.0]), F, np.array([19000.0]), T, R, True))[0]
print("math passed: norm cdf, IV round-trip, gamma vs finite difference, parity")

# ---------------------------------------------------------------- model
AS_OF = int(datetime(2025, 11, 21, 16, 0, tzinfo=CT).timestamp() * S)
EXP1 = int(datetime(2025, 12, 19, 15, 0, tzinfo=CT).timestamp() * S)   # on NQZ5
EXP2 = int(datetime(2026, 1, 16, 15, 0, tzinfo=CT).timestamp() * S)    # on NQH6
F_Z5, F_H6 = 20000.0, 20200.0
VOL = lambda k, f: 0.20 + 0.10 * ((k - f) / f) ** 2 * 10 - 0.05 * (k - f) / f   # smile

eng = OptionsEngine()
reg, oi = eng.registry, eng.oi
iid = 0
truth = {}
for fut, und, fwd, exp, mult in (("NQZ5", "NQZ5", F_Z5, EXP1, 20.0),
                                 ("MNQZ5", "MNQZ5", F_Z5, EXP1, 2.0),
                                 ("NQH6", "NQH6", F_H6, EXP2, 20.0)):
    t = (exp - AS_OF) / (365 * 86400 * S)
    for k in range(17000, 23501, 250):
        for cp in "CP":
            iid += 1
            reg.contracts[iid] = OptionContract(iid, f"{fut} {cp}{k}", fut, cp, float(k),
                                                exp, und, mult)
            v = VOL(k, fwd)
            px = float(black76(fwd, k, t, v, R, cp == "C"))
            oi.settlement[iid] = round(px / 0.05) * 0.05        # tick-rounded, like CME
            truth[iid] = (fwd, v, t)

# real-data failure mode (2025-11-13): a far strike with C = P = 0.0 settles
bogus = [i for i, c in reg.contracts.items() if c.product == "NQZ5" and c.strike == 17500]
saved = {i: oi.settlement[i] for i in bogus}
for i in bogus:
    oi.settlement[i] = 0.0
m = GexModel(eng, AS_OF, r=R, min_price=0.25)
assert not set(bogus) & set(m.iid.tolist()), "0.0 settles must be dropped"
assert abs(m.forwards["NQZ5"] - F_Z5) < 0.5
# and a pair that survives the price filter but is inconsistent (C = P = 5.0)
for i in bogus:
    oi.settlement[i] = 5.0
m = GexModel(eng, AS_OF, r=R, min_price=0.25)
assert abs(m.forwards["NQZ5"] - F_Z5) < 0.5, "median parity must ignore one bad pair"
oi.settlement.update(saved)
m = GexModel(eng, AS_OF, r=R, min_price=0.25)
assert m.ref_future == "NQZ5"
assert abs(m.forwards["NQZ5"] - F_Z5) < 0.5 and abs(m.forwards["NQH6"] - F_H6) < 0.5
ok = ~np.isnan(m.raw_iv)
err = np.abs(m.raw_iv[ok] - np.array([truth[i][1] for i in m.iid[ok]]))
assert err.max() < 0.005, err.max()              # tick rounding only
assert not np.isnan(m.iv).any()
# H6 strike 20200 sits at level 20000 in Z5 terms (basis 200)
i_h6 = next(i for i in range(len(m.iid)) if m.future[i] == "NQH6" and m.strike[i] == 20250)
assert abs(m.level[i_h6] - 20050) < 0.5

# GEX: no OI -> zero everywhere; then put OI low, call OI high
assert not m.gex().any()


def set_oi(pairs):
    oi.oi.clear()
    for i, q in pairs:
        oi.oi[i] = q


def find(fut, k, cp):
    return next(i for i, c in reg.contracts.items()
                if c.product == fut and c.strike == k and c.cp == cp)


nq_c, mnq_c = find("NQZ5", 20000, "C"), find("MNQZ5", 20000, "C")
set_oi([(nq_c, 100), (mnq_c, 1000)])       # 1000 MNQ = 100 NQ in dollars
m = GexModel(eng, AS_OF, r=R)
g = dict(zip(m.iid, m.gex()))
assert g[nq_c] > 0 and abs(g[mnq_c] / g[nq_c] - 1) < 1e-9, "MNQ x1000 must equal NQ x100"
j = list(m.iid).index(nq_c)
expect = black76_gamma(m.F0[j], 20000, m.T[j], m.iv[j], R) * 100 * 20 * m.F0[j] ** 2 * 0.01
assert abs(g[nq_c] - expect) < 1e-6 * expect

put_k, call_k = find("NQZ5", 19000, "P"), find("NQZ5", 21000, "C")
set_oi([(put_k, 1000), (call_k, 1000)])
m = GexModel(eng, AS_OF, r=R)
g = m.gex()
assert g[m.is_call].sum() > 0 and g[~m.is_call].sum() < 0
# the two walls; flip sits between them
assert m.walls() == (21000.0, 19000.0)
zg = m.zero_gamma(around=20000)
assert zg is not None and 19000 < zg < 21000, zg
lo_g, hi_g = m.profile(19200, 20800, 1600)
assert lo_g[1] < 0 < hi_g[1]                 # short gamma below, long above
# dte filter: nearest expiry is 28 days out
assert m._dte_mask(7).sum() == 0 and m.walls(max_dte=7) == (None, None)
assert m._dte_mask(30).sum() > 0 and m.walls(max_dte=30) == (21000.0, 19000.0)
print("model passed: parity forwards, IV recovery, basis levels, $ scaling NQ/MNQ, "
      "signs, walls, zero gamma")

# ---------------------------------------------------------------- time + tracker
from orderflow.gex import GexTracker  # noqa: E402

# vectorized profile == per-price gex sums
prof = m.profile(19500, 20500, 250)
assert all(abs(g - m.gex(p).sum()) < 1e-6 * max(1, abs(g)) for p, g in prof)
# now_ns: ATM gamma grows as expiry nears; after expiry the contracts drop out
atm = find("NQZ5", 20000, "C")
set_oi([(atm, 100)])
m = GexModel(eng, AS_OF, r=R)
j = list(m.iid).index(atm)
later = EXP1 - 2 * 86400 * S
assert m.gex(now_ns=later)[j] > 2 * m.gex()[j] > 0
assert not m.gex(now_ns=EXP1 + 1).any()
assert m.zero_gamma(now_ns=EXP1 + 1) is None and m.walls(now_ns=EXP1 + 1) == (None, None)
assert abs(m.to_ref(20200, "NQH6") - 20000) < 0.5 and m.to_ref(20000, "MNQZ5") == 20000
try:
    m.to_ref(1, "NQM6")
    raise AssertionError("unknown future must raise")
except KeyError:
    pass

set_oi([(put_k, 1000), (call_k, 1000)])
tr = GexTracker(eng, "MNQZ5", r=R, refresh_s=900, settle_quiet_s=30)
ctx = tr.update(AS_OF, 20000.0)
assert tr.builds == 1 and ctx.ref_price == 20000.0
assert abs(ctx.total_gex - tr.model.gex(20000.0, AS_OF).sum()) < 1e-6
assert ctx.call_wall == 21000.0 and ctx.put_wall == 19000.0
assert 19000 < ctx.zero_gamma < 21000 and ctx.regime in ("long", "short")
assert abs(ctx.dist_to_flip - (20000.0 - ctx.zero_gamma)) < 1e-9
assert ctx.near_gex == 0.0                      # nothing within 7 days
tr.update(AS_OF + 60 * S, 20010.0)
assert tr.builds == 1                           # no new data -> no rebuild

# new OI burst: no rebuild while it is still arriving, rebuild once quiet
t_burst = AS_OF + 120 * S
rec = type("R", (), dict(stat_type=STAT_OPEN_INTEREST, instrument_id=call_k, quantity=5000,
                         price=0, ts_ref=int(datetime(2025, 11, 21, tzinfo=timezone.utc).timestamp() * S),
                         update_action=1, ts_recv=t_burst))()
eng.process_record(rec)
tr.update(t_burst + 10 * S, 20000.0)
assert tr.builds == 1
ctx2 = tr.update(t_burst + 31 * S, 20000.0)
assert tr.builds == 2 and ctx2.total_gex > ctx.total_gex    # 5x call OI
# no data at all -> None, and only one build attempt per data version
empty = GexTracker(OptionsEngine(), "MNQZ5")
assert empty.update(AS_OF, 20000.0) is None and empty._tried_version == 0
print("tracker passed: time decay, expiry drop-out, basis mapping, rebuild on quiet OI burst")

# ---------------------------------------------------------------- euro FX scale
from orderflow.gex import TRACKER_PARAMS  # noqa: E402
from orderflow.options import full_future  # noqa: E402

assert [full_future(s) for s in ("MNQZ6", "M6EZ6", "MESZ6", "MGCZ6", "NQZ6", "6EZ6")] == \
    ["NQZ6", "6EZ6", "ESZ6", "GCZ6", "NQZ6", "6EZ6"]
fx = OptionsEngine()
F_E, V_E = 1.1550, 0.065
EXP_D1 = AS_OF + 24 * 3600 * S                       # expires in 24h
EXP_M = int(datetime(2025, 12, 5, 9, 0, tzinfo=CT).timestamp() * S)
iid = 10_000
for exp in (EXP_D1, EXP_M):
    t = (exp - AS_OF) / (365 * 86400 * S)
    for k in [round(1.10 + 0.005 * j, 4) for j in range(23)]:
        for cp in "CP":
            iid += 1
            fx.registry.contracts[iid] = OptionContract(iid, f"EUU {cp}{k}", "EUU", cp, k, exp,
                                                        "6EZ5", 125_000.0)
            px = float(black76(F_E, k, t, V_E, R, cp == "C"))
            fx.oi.settlement[iid] = round(px / 0.00005) * 0.00005           # euro option tick
            fx.oi.oi[iid] = 100
pe = TRACKER_PARAMS["M6E"]
mf = GexModel(fx, AS_OF, r=R, min_price=pe["min_price"])
assert mf.ref_future == "6EZ5" and abs(mf.forwards["6EZ5"] - F_E) < 0.00005
iv, e = mf.atm_iv()
assert abs(iv - V_E) < 0.003 and e == datetime(2025, 11, 22).date()     # nearest, 24h left
mv = mf.expected_move(F_E)
assert abs(mv - F_E * iv * (1 / 365) ** 0.5) < 1e-12 and 0.003 < mv < 0.005   # ~39 pips
assert mf.atm_iv(now_ns=EXP_D1 - 3600 * S)[1] == datetime(2025, 12, 5).date(), "skips < 12h"
# the NQ-scaled default floor (0.25) would drop every euro option
assert np.isnan(GexModel(fx, AS_OF, r=R).raw_iv).all()
trf = GexTracker(fx, "M6EZ5", r=R, **pe)
cf = trf.update(AS_OF, 1.1550)
assert cf is not None and abs(cf.atm_iv - iv) < 1e-12 and cf.expected_move_24h > 0
assert cf.zero_gamma is None or 1.0 < cf.zero_gamma < 1.3
print("euro FX passed: micro->full mapping, forward, nearest ATM IV, 24h expected move, FX params")


# ---------------------------------------------------------------- real data
def test_real_nov21():
    root = os.path.join(os.path.dirname(__file__), "..")
    need = [f"{s}_{g}_2025-11-21.dbn" for s in ("definition", "statistics", "tbbo")
            for g in ("NQ_OPT", "MNQ_OPT", "NQ_WEEKLY", "MNQ_WEEKLY")]
    if not all(os.path.exists(os.path.join(root, f)) for f in need):
        print("real-data part skipped: diag .dbn cache not present")
        return
    from orderflow.adapters import options_backfill
    e = OptionsEngine()
    options_backfill(e, "2025-11-21", cache_dir=root)
    assert set(e.oi.settlement_date.values()) == {datetime(2025, 11, 21).date()}
    mm = GexModel(e, AS_OF)
    assert mm.ref_future == "NQZ5"
    z5 = [ef.forward for ef in mm.expiry_forwards if ef.future == "NQZ5"]
    h6 = [ef.forward for ef in mm.expiry_forwards if ef.future == "NQH6"]
    assert len(z5) >= 10 and max(z5) - min(z5) < 1.0, z5     # parity agrees across expiries
    assert max(h6) - min(h6) < 1.0 and 100 < mm.forwards["NQH6"] - mm.forwards["NQZ5"] < 400
    near = (mm.future == "NQZ5") & (np.abs(mm.strike - mm.forwards["NQZ5"]) < 100)
    assert 0.15 < np.median(mm.iv[near]) < 0.40
    assert mm.zero_gamma() is not None
    print(f"real-data passed: NQZ5 F={mm.forwards['NQZ5']:.2f}, NQH6 F={mm.forwards['NQH6']:.2f}, "
          f"ATM IV {np.median(mm.iv[near]):.3f}, total GEX ${mm.gex().sum() / 1e6:,.0f}M/1%, "
          f"zero gamma {mm.zero_gamma():.0f}")

    # tracker over the next session (Sun 17:00 CT open), one update per minute
    import time as _time
    t0 = int(datetime(2025, 11, 23, 17, 0, tzinfo=CT).timestamp() * S)
    tr = GexTracker(e, "MNQZ5")
    tic = _time.perf_counter()
    ctxs = [tr.update(t0 + i * 60 * S, 24300.0 + (i % 20) * 5) for i in range(120)]
    per = (_time.perf_counter() - tic) / 120
    assert tr.builds == 1 and all(c is not None for c in ctxs)
    assert per < 0.05, f"{per * 1e3:.1f} ms per update"
    # Mon 2025-11-24 15:00 CT expiry (Q4A/D4A) drops out of near-dated GEX
    t_before = int(datetime(2025, 11, 24, 14, 59, tzinfo=CT).timestamp() * S)
    t_after = int(datetime(2025, 11, 24, 15, 1, tzinfo=CT).timestamp() * S)
    exp_mon = mm.expiry == datetime(2025, 11, 24).date()
    assert (mm.gex(24300, t_before) * exp_mon).any() and not (mm.gex(24300, t_after) * exp_mon).any()
    print(f"real-data tracker passed: {per * 1e3:.1f} ms/update (incl. one build), "
          f"first ctx gex ${ctxs[0].total_gex / 1e6:,.0f}M {ctxs[0].regime}, flip {ctxs[0].zero_gamma:.0f}")


def test_real_eur_nov20():
    root = os.path.join(os.path.dirname(__file__), "..")
    need = [f"{s}_{g}_2025-11-20.dbn" for s in ("definition", "statistics") for g in ("6E_OPT", "6E_WEEKLY")]
    if not all(os.path.exists(os.path.join(root, f)) for f in need):
        print("real euro part skipped: .dbn cache not present")
        return
    from orderflow.adapters import options_backfill
    from orderflow.options import EUR_OPTION_PARENT_GROUPS
    e = OptionsEngine()
    options_backfill(e, "2025-11-20", groups=EUR_OPTION_PARENT_GROUPS, cache_dir=root,
                     schemas=("definition", "statistics"))
    as_of = int(datetime(2025, 11, 20, 16, 0, tzinfo=CT).timestamp() * S)
    m = GexModel(e, as_of, min_price=TRACKER_PARAMS["M6E"]["min_price"], ref_future="6EZ5")
    z5 = [ef.forward for ef in m.expiry_forwards if ef.future == "6EZ5"]
    assert len(z5) >= 8 and max(z5) - min(z5) < 0.0002, z5          # parity agrees across expiries
    assert 1.10 < m.forwards["6EZ5"] < 1.20 and m.forwards["6EH6"] > m.forwards["6EZ5"]   # USD-EUR carry
    iv, _ = m.atm_iv()
    assert 0.03 < iv < 0.12
    mv = m.expected_move(m.ref_forward)
    print(f"real euro passed: 6EZ5 F={m.forwards['6EZ5']:.5f}, nearest ATM IV {iv:.2%}, "
          f"24h 1-sigma {mv:.5f} ({mv / 0.0001:.0f} pips)")


if __name__ == "__main__":
    test_real_nov21()
    test_real_eur_nov20()
    print("ALL GEX TESTS PASSED")
