"""Short-gamma GEX-level break on FRESH, short-gamma-rich sessions.

PRE-REGISTERED (written before any Mar-May 2025 data was pulled):
  sessions  weekdays 2025-03-03..05-30 (untouched by every earlier test;
            includes the April tariff selloff), excluding the roll week
            03-10..03-14, Good Friday 04-18 and Memorial Day 05-26; front
            month MNQH5 before the roll, MNQM5 after; GEX from the previous
            trading day's options (point-in-time)
  PRIMARY   research_gex_break.py rule (close through call wall / put wall /
            zero gamma, trade the break; ATR 1.5/2.0 brackets x GEX mult;
            $300 risk; 1 tick; $0.75/side; max 3/session; flat 14:55),
            taken ONLY in SHORT gamma and only if the short-gamma fade veto
            allows it (no entries against the 08:30-anchored VWAP side)
  PASS      avg R > 0 AND session-bootstrap 95% CI lower bound > 0, with
            >= 30 trades; fewer than 30 trades = INCONCLUSIVE, not a pass
  reported, not deciding: the rule in all regimes ("base"), and short
  gamma without the veto
Motivation (all from earlier, overlapping samples -- hence this test):
fading in short gamma -0.65R (fresh sessions); VWAP-trend filters worked in
the short-gamma Nov sessions; short-gamma GEX breaks +0.28R on 18 trades.

  python research_short_gamma.py --cost   # free
  python research_short_gamma.py          # BILLED for uncached data
"""
import argparse
import os
from datetime import date, timedelta

from orderflow.filters import short_gamma_fade_veto

A, B = date(2025, 3, 3), date(2025, 5, 30)
HOLIDAYS = {date(2025, 4, 18), date(2025, 5, 26)}
ROLL = (date(2025, 3, 10), date(2025, 3, 14))
OHLCV = "calibration/ohlcv1m_MNQ.v.0_2025-02-26_2025-05-31.dbn"


def trading_days():
    d = date(2025, 2, 26)
    while d <= B:
        if d.weekday() < 5 and d not in HOLIDAYS:
            yield d
        d += timedelta(days=1)


def sessions():
    days = list(trading_days())
    for i, d in enumerate(days):
        if d < A or ROLL[0] <= d <= ROLL[1]:
            continue
        yield d, days[i - 1], ("MNQH5" if d < ROLL[0] else "MNQM5")


def cost() -> None:
    import databento as db
    from orderflow.options import OPTION_PARENT_GROUPS
    c = db.Historical()
    tot = 0.0
    days = sorted({p for _, p, _ in sessions()})
    for od in days:
        end = (od + timedelta(days=1)).isoformat()
        for label, syms in OPTION_PARENT_GROUPS.items():
            for s in ("definition", "statistics"):
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{od}.dbn"):
                    tot += c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                               symbols=syms, start=od.isoformat(), end=end)
    oh = 0.0 if os.path.exists(OHLCV) else c.metadata.get_cost(
        dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous", symbols=["MNQ.v.0"],
        start="2025-02-26", end="2025-05-31")
    print(f"{len(list(sessions()))} sessions, {len(days)} options days: options ${tot:.2f} + "
          f"ohlcv ${oh:.2f} = ${tot + oh:.2f}")


def load():
    import databento as db
    if not os.path.exists(OHLCV):
        db.Historical().timeseries.get_range(dataset="GLBX.MDP3", schema="ohlcv-1m",
                                             stype_in="continuous", symbols=["MNQ.v.0"],
                                             start="2025-02-26", end="2025-05-31", path=OHLCV)
    recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                   for r in db.DBNStore.from_file(OHLCV)})
    return recs, [r[0] for r in recs]


def main() -> None:
    import random
    import statistics as st

    from research_gex_break import line, run
    gates = {
        "short_gamma": lambda ts, dirn, regime=None, **_: regime == "short",
        "PRIMARY": lambda ts, dirn, regime=None, close=None, vwap=None, **_:
            regime == "short" and not short_gamma_fade_veto(dirn, close, vwap, regime),
    }
    rows = run(gates=gates, out="calibration/shortgamma_trades.csv", sess=list(sessions()),
               ohlcv=load())
    prim = [r for r in rows if r["variant"] == "PRIMARY"]
    print(f"\n{len({r['session'] for r in rows})} sessions with trades")
    print(line(prim, "PRIMARY (pre-registered)"))
    print(line([r for r in rows if r["variant"] == "short_gamma"], "short gamma, no veto"))
    print(line([r for r in rows if r["variant"] == "base"], "base (all regimes)"))
    for reg in ("short", "long"):
        print(line([r for r in rows if r["variant"] == "base" and r["regime"] == reg], f"base / {reg} gamma"))
    # verdict, per the pre-registered bar
    rs = [float(r["r"]) for r in prim]
    if len(rs) < 30:
        print(f"\nVERDICT: INCONCLUSIVE ({len(rs)} trades < 30)")
        return
    by = {}
    for r in prim:
        by.setdefault(r["session"], []).append(float(r["r"]))
    random.seed(13)
    keys = list(by)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    ok = st.mean(rs) > 0 and boots[100] > 0
    print(f"\nVERDICT: {'PASS' if ok else 'FAIL'}  (avg {st.mean(rs):+.3f}R, CI lower {boots[100]:+.3f}, "
          f"{len(rs)} trades)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    cost() if a.cost else main()
