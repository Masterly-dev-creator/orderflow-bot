"""GEX-level break test (idea from a TikTok: "break of GEX level + PMI
volatility = 2.4R"), on the 56 fresh sessions of research_regime.py.
Free: all ohlcv-1m and options data are cached by that run.

PRE-REGISTERED (written before running):
  levels   call wall, put wall, zero gamma from GexTracker (point-in-time:
           a break is judged against the levels known at the PREVIOUS bar,
           so a 15-min level refresh cannot fake a cross)
  trigger  a 1-min close through a level (prev close on one side, this
           close on the other), 08:31-14:30 CT; direction = the break
  exec     next bar open; SL 1.5 ATR, TP 2.0 ATR (x GEX mult); $300 risk,
           1 tick slippage, $0.75/side; one position at a time; max 3 per
           session; each level once per direction per session; flat 14:55
  news     proxy window 08:44-09:05 CT (08:45 PMI / 09:00 ISM release
           times; no calendar here) -> report all / inside / outside
  splits   gamma regime at the signal bar; level type
  bar      "promising" only if overall avg R > 0 AND CI lower bound > 0
CAVEAT: these 56 sessions were already used for the regime test, so this is
a screen, not a clean out-of-sample proof.
"""
import csv
import random
import statistics as st
from datetime import datetime

from orderflow.core import CT, NS
from research_regime import ct_ns, load_ohlcv, sessions, _Bar

NEWS = ("08:44", "09:05")


def run(setup=None, gates=None, out="calibration/gexbreak_trades.csv",
        on_bar=None, sess=None, ohlcv=None) -> list[dict]:
    """setup(engine, day) runs after the GEX options load (e.g. to attach
    Net Drift and replay that day's option trades). gates: {name: fn(ts,
    dirn, regime=, close=, vwap=) -> bool}; each gate trades its own
    independent copy of the rule ("base" = ungated, always included).
    vwap = RTH VWAP anchored 08:30 CT (typical price x ohlcv volume).
    on_bar(day, ts, close) is called at every RTH bar close (for predictive
    tests). sess / ohlcv default to research_regime's sessions and data."""
    import bisect

    from orderflow.adapters import options_backfill
    from orderflow.config import INSTRUMENTS
    from orderflow.gex import GexTracker
    from orderflow.options import OptionsEngine
    from orderflow.risk import RiskModel
    from orderflow.trade import BracketManager

    gates = {"base": lambda ts, dirn, **_: True, **(gates or {})}
    cfg = INSTRUMENTS["MNQ"]
    recs, ts_index = ohlcv or load_ohlcv()
    rows = []
    for d, prev, fut in (sess if sess is not None else sessions()):
        eng = OptionsEngine()
        options_backfill(eng, prev.isoformat(), schemas=("definition", "statistics"))
        if setup:
            setup(eng, d)
        tracker = GexTracker(eng, fut)
        o_ns, end_ns = ct_ns(d, "08:30"), ct_ns(d, "14:55")
        i0, i1 = bisect.bisect_left(ts_index, o_ns), bisect.bisect_left(ts_index, end_ns)
        if i1 - i0 < 300:
            print(f"{d}: skipped")
            continue
        rm = RiskModel(cfg)
        rm.seed([(r[0], r[2] - r[3]) for r in recs[max(0, i0 - 14):i0]])
        st_ = {g: dict(m=BracketManager(cfg, 1, 0.75), meta={}, fired=set(), n=0) for g in gates}

        def book(g, s, closed):
            for p in closed:
                rows.append(dict(variant=g, session=d.isoformat(), r=p.r_multiple, pnl=p.pnl_usd,
                                 reason=p.reason, **s["meta"].pop(id(p.plan), {})))

        ctx = tracker.update(o_ns, recs[i0][1])
        prev_close = recs[i0 - 1][4]
        pv = vv = 0.0
        for ts, o, h, l, c, vol in recs[i0:i1]:
            for g, s in st_.items():
                before = len(s["m"].closed)
                s["m"].on_bar(o, h, l, ts)
                book(g, s, s["m"].closed[before:])
            hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
            rm.update(_Bar(ts, h, l))
            pv, vv = pv + (h + l + c) / 3 * vol, vv + vol
            vwap = pv / vv if vv else None
            if on_bar:
                on_bar(d, ts + 60 * NS, c)
            levels = {}
            if ctx is not None:
                levels = {k: v for k, v in (("call_wall", ctx.call_wall), ("put_wall", ctx.put_wall),
                                            ("zero_gamma", ctx.zero_gamma)) if v is not None}
            reg = ctx.regime if ctx else "?"
            g_usd = ctx.total_gex if ctx else None
            for g, s in st_.items():
                m = s["m"]
                if not ("08:31" <= hm <= "14:30" and m.flat and s["n"] < 3):
                    continue
                for name, L in levels.items():
                    dirn = 1 if prev_close <= L < c else -1 if prev_close >= L > c else 0
                    if dirn == 0 or (name, dirn) in s["fired"] or not gates[g](
                            ts + 60 * NS, dirn, regime=reg, close=c, vwap=vwap):
                        continue
                    plan = rm.plan(dirn, c, g_usd)
                    if m.signal(dirn, plan, tag=reg):
                        s["fired"].add((name, dirn))
                        s["n"] += 1
                        s["meta"][id(plan)] = dict(level=name, regime=reg,
                                                   news=NEWS[0] <= hm <= NEWS[1], dirn=dirn)
                        break
            ctx = tracker.update(ts + 60 * NS, c) or ctx
            prev_close = c
        last = recs[i1] if i1 < len(recs) else recs[i1 - 1]
        for g, s in st_.items():
            before = len(s["m"].closed)
            s["m"].flatten(last[1], last[0])
            book(g, s, s["m"].closed[before:])
        print(f"{d}: " + "  ".join(f"{g} {len(s['m'].closed)}" for g, s in st_.items()), flush=True)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["variant", "session", "level", "regime", "news", "dirn",
                                          "r", "pnl", "reason"])
        w.writeheader()
        w.writerows(rows)
    return rows


def line(sel, label):
    if not sel:
        return f"  {label:<24}   0 trades"
    by = {}
    for x in sel:
        by.setdefault(x["session"], []).append(float(x["r"]))
    keys = list(by)
    random.seed(13)
    boots = sorted(st.mean([r for k in random.choices(keys, k=len(keys)) for r in by[k]])
                   for _ in range(4000))
    rs = [float(x["r"]) for x in sel]
    return (f"  {label:<24}{len(rs):>4} trades {len(keys):>3} sess  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%"
            f"  avg {st.mean(rs):+.3f}R  CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]"
            f"  net ${sum(float(x['pnl']) for x in sel):>+8,.0f}")


def report(rows) -> None:
    print(f"\n{len({x['session'] for x in rows})} sessions")
    print(line(rows, "ALL (pre-registered)"))
    print(line([x for x in rows if str(x["news"]) == "True"], "in news window"))
    print(line([x for x in rows if str(x["news"]) != "True"], "outside news window"))
    for reg in ("short", "long"):
        print(line([x for x in rows if x["regime"] == reg], f"{reg} gamma"))
    for lv in ("call_wall", "put_wall", "zero_gamma"):
        print(line([x for x in rows if x["level"] == lv], lv))
    print(line([x for x in rows if int(x["dirn"]) > 0], "long breaks"))
    print(line([x for x in rows if int(x["dirn"]) < 0], "short breaks"))


if __name__ == "__main__":
    report(run())    # single "base" variant = the pre-registered test
