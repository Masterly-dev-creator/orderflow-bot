"""Does orderflow/l2.py reproduce the tested L2? Replays every MNQ session of
2023 / 2024 / Apr-Sep 2026 through L2Engine inside the same fill loop as
research_nso.run_bars (fill next open + 1 tick, flat 14:55 CT, one position
at a time) and compares each trade with research_nso.s1_his_band.

  py research_l2_engine_check.py        -> must print "IDENTICAL"
"""
from datetime import datetime, timezone

import research_nso as R
from orderflow.core import CT, NS
from orderflow.l2 import L2Engine, Levels, previous_week


def engine_trades(bars, levels):
    eng = L2Engine(levels)
    m = R.BracketManager(R.CFG, 1, 0.75)
    pending = None
    for b in bars:
        ts, o, h, l, c, v = b
        if pending is not None:
            entry = o + pending.direction * R.CFG.tick_size
            plan = R.sized(entry, pending.stop, pending.target)
            if plan is not None and (pending.target - entry) * pending.direction > 0 \
                    and (entry - pending.stop) * pending.direction > 0:
                m.fill_now(pending.direction, plan, o, ts, "l2")
                eng.filled()
            pending = None
        m.on_bar(o, h, l, ts)
        if datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M") >= "14:55":
            m.flatten(o, ts)
            break
        s = eng.on_bar(b, flat=m.flat)
        if s:
            pending = s
    if m.position is not None:
        m.flatten(bars[-1][4], bars[-1][0])
    return m.closed


def main() -> None:
    n = same = 0
    diffs = []
    for period in ("2023", "2024", "2026"):
        R.use_period(period)
        nq, nq_i = R.load_1m("MNQ")
        daily = R.load_1d()
        for d, prev, _ in R.sessions():
            bars = R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))
            if len(bars) < 300:
                continue
            cx = R.Ctx(d, prev, nq, nq_i, None, None, daily, None, None, lambda t: None, None)
            ref = R.s1_his_band(cx)
            ds = [x for x in daily if datetime.fromtimestamp(x[0] / NS, CT).date() < d] if False else \
                 [x for x in daily if datetime.utcfromtimestamp(x[0] / NS).date() < d]
            wk = [b for dd in previous_week(d) for b in R.window(nq, nq_i, R.ct(dd, "08:30"), R.ct(dd, "15:00"))]
            lv = Levels.build(d, ds, R.window(nq, nq_i, R.ct(prev, "08:30"), R.ct(prev, "15:00")), wk)
            got = engine_trades(bars, lv)
            key = lambda ps: [(p.entry_ts, p.direction, round(p.entry, 2), round(p.r_multiple, 4)) for p in ps]
            n += 1
            if key(ref) == key(got):
                same += 1
            else:
                diffs.append((d, key(ref), key(got)))
    print(f"{n} sessions, identical on {same}")
    for d, a, b in diffs[:10]:
        print("  DIFF", d, "\n     research", a, "\n     engine  ", b)
    print("IDENTICAL" if not diffs else f"{len(diffs)} sessions differ")


if __name__ == "__main__":
    main()
