"""Net Drift tests on the 56 fresh sessions (research_regime.py list).

PRE-REGISTERED (written before running):
  drift    orderflow/netdrift.py, anchored 08:30 CT, all NQ/MNQ options
           (primary) and same-day expiries only (secondary, "0DTE")
  signal   s = sign(drift(t) - drift(t - 15 min)) at each 1-min bar close
  T1       predictive: 09:00-14:30 CT, MNQ move over the next 15 / 30 min
           in direction s (points); "predictive" only if the 30-min mean's
           session-bootstrap 95% CI lower bound > 0
  T2       filter: research_gex_break.py rule, gated to breaks where s
           agrees with the break direction; "tradeable" only if avg R > 0
           AND CI lower bound > 0. The ungated "base" must reproduce the
           earlier GEX-break result (88 trades, -0.034R).
Data: option tbbo + definitions of each session day (BILLED unless cached,
~$0.08 + ~$0.06 per day); GEX from the previous day as before.

  python research_net_drift.py --cost
  python research_net_drift.py
"""
import argparse
import os
import random
import statistics as st
from datetime import timedelta

from orderflow.core import NS
from research_regime import sessions

WIN = 15 * 60 * NS


def cost() -> None:
    import databento as db
    from orderflow.options import OPTION_PARENT_GROUPS
    c = db.Historical()
    tot = 0.0
    for d, _, _ in sessions():
        end = (d + timedelta(days=1)).isoformat()
        for label, syms in OPTION_PARENT_GROUPS.items():
            for s in ("definition", "tbbo"):
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{d}.dbn"):
                    tot += c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                               symbols=syms, start=d.isoformat(), end=end)
    print(f"uncached tbbo + definitions: ${tot:.2f}")


def sgn(x: float) -> int:
    return 1 if x > 0 else -1 if x < 0 else 0


def boot(by: dict[str, list[float]], seed: int = 21) -> tuple[float, float, float]:
    keys = [k for k, v in by.items() if v]
    allv = [x for k in keys for x in by[k]]
    random.seed(seed)
    b = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]])
               for _ in range(4000))
    return st.mean(allv), b[100], b[-101]


def main() -> None:
    from orderflow.adapters import options_backfill
    from orderflow.netdrift import NetDrift
    from research_gex_break import line, run

    cur: list[NetDrift] = []
    obs: list[tuple] = []          # (day, ts, close, s_all, s_0dte)

    def setup(eng, d):
        nd, nd0 = NetDrift(record=True), NetDrift(max_dte=0, record=True)
        eng.flow.on_trade(nd.on_trade)
        eng.flow.on_trade(nd0.on_trade)
        options_backfill(eng, d.isoformat(), schemas=("definition", "tbbo"))
        cur[:] = [nd, nd0]

    def s_of(nd, ts):
        return sgn(nd.at(ts) - nd.at(ts - WIN))

    def on_bar(d, ts, c):
        obs.append((d.isoformat(), ts, c, s_of(cur[0], ts), s_of(cur[1], ts)))

    gates = {"drift_agree": lambda ts, dirn, **_: s_of(cur[0], ts) == dirn,
             "drift0_agree": lambda ts, dirn, **_: s_of(cur[1], ts) == dirn}
    rows = run(setup, gates, out="calibration/netdrift_gexbreak_trades.csv", on_bar=on_bar)

    # ---- T1: predictive power
    from datetime import datetime

    from orderflow.core import CT
    by_day: dict[str, list[tuple]] = {}
    for o in obs:
        by_day.setdefault(o[0], []).append(o)
    print("\nT1  drift 15-min change -> MNQ move in that direction (points), 09:00-14:30 CT")
    for k, label in ((3, "all expiries"), (4, "0DTE only")):
        for h in (15, 30):
            by: dict[str, list[float]] = {}
            hits = n = 0
            for day, os_ in by_day.items():
                for i, o in enumerate(os_):
                    hm = datetime.fromtimestamp((o[1] - 60 * NS) / NS, CT).strftime("%H:%M")
                    if not ("09:00" <= hm <= "14:30") or o[k] == 0 or i + h >= len(os_):
                        continue
                    mv = o[k] * (os_[i + h][2] - o[2])
                    by.setdefault(day, []).append(mv)
                    hits += mv > 0
                    n += 1
            mean, lo, hi = boot(by)
            print(f"  {label:<13} next {h:>2} min: {n:>6} obs  hit {100 * hits / n:4.1f}%  "
                  f"mean {mean:+.2f} pts  CI [{lo:+.2f}, {hi:+.2f}]")

    # ---- T2: as a filter on the GEX-break rule
    print("\nT2  GEX-break rule, ungated vs gated by drift agreement")
    for v in ("base", "drift_agree", "drift0_agree"):
        print(line([r for r in rows if r["variant"] == v], v))
    for v in ("drift_agree", "drift0_agree"):
        for reg in ("short", "long"):
            print(line([r for r in rows if r["variant"] == v and r["regime"] == reg], f"{v} / {reg}"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    cost() if a.cost else main()
