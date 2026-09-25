"""Regime-conditional entries on FRESH sessions (ohlcv-1m + GEX), bar-level.

PRE-REGISTERED (written before any of these sessions were looked at):
  hypothesis: trend entries work in SHORT gamma, fade entries in LONG gamma
  ORB   (trend): opening range = 08:30-08:44 CT high/low; stop-entry 1 tick
        beyond it, 08:45-11:00 CT, first break only, max 1 per session;
        SL 1.5 ATR, TP 2.0 ATR (x GEX multiplier, risk.py)
  FADE  (reversion): 09:00-14:30 CT, a close beyond RTH-VWAP +/- 1 SD
        (VWAP anchored 08:30, typical price, ohlcv volume) -> fade at next
        bar open; TP = VWAP at the trigger, SL 1.5 ATR; skip if TP distance
        < 0.5 x SL; max 3 per session
  both rules run in BOTH regimes (2x2); regime = GexTracker at the signal
  bar, from the previous trading day's options (point-in-time)
  $300 risk, 1 tick slippage, $0.75/side, flat 14:55 CT
  test passes ("tradeable") if the regime-switch strategy (ORB only in
  short gamma + FADE only in long gamma) has avg R > 0 AND the session-
  bootstrap 95% CI lower bound > 0. "Supports hypothesis" if ORB(short) >
  ORB(long) and FADE(long) > FADE(short).
Sessions: weekdays 2025-08-18..12-10, excluding the 19 already used, US
holidays / half days, and the Sep roll week. Front month: MNQU5 before the
roll, MNQZ5 after.

  python research_regime.py --cost   # free
  python research_regime.py          # BILLED for uncached options days + ohlcv
"""
import argparse
import os
import random
import statistics as st
from datetime import date, datetime, time, timedelta

from orderflow.core import CT, NS

START, END = date(2025, 8, 18), date(2025, 12, 10)
USED = {"2025-10-13", "2025-10-15", "2025-11-07", "2025-11-14", "2025-11-18", "2025-11-19",
        "2025-11-20", "2025-11-21", "2025-11-24", "2025-11-25", "2025-11-26", "2025-12-01",
        "2025-12-02", "2025-12-03", "2025-12-04", "2025-12-05", "2025-12-08", "2025-12-09",
        "2025-12-10"}
HOLIDAYS = {date(2025, 9, 1), date(2025, 11, 27), date(2025, 11, 28)}   # Labor Day, Thanksgiving + half day
ROLL_WEEK = (date(2025, 9, 8), date(2025, 9, 12))
OHLCV_PATH = "calibration/ohlcv1m_MNQ.v.0_{a}_{b}.dbn"


def trading_days():
    d = date(2025, 8, 1)
    while d <= END:
        if d.weekday() < 5 and d not in HOLIDAYS:
            yield d
        d += timedelta(days=1)


def sessions():
    days = list(trading_days())
    for i, d in enumerate(days):
        if d < START or d.isoformat() in USED or ROLL_WEEK[0] <= d <= ROLL_WEEK[1]:
            continue
        prev = days[i - 1]
        if prev == date(2025, 11, 26) and d == date(2025, 12, 1):
            prev = date(2025, 11, 28)           # the half day still has settlements
        yield d, prev, ("MNQU5" if d < ROLL_WEEK[0] else "MNQZ5")


def cost() -> None:
    import databento as db
    from orderflow.options import OPTION_PARENT_GROUPS
    c = db.Historical()
    tot, n, days = 0.0, 0, set()
    for d, prev, fut in sessions():
        n += 1
        days.add(prev)
    for od in sorted(days):
        end = (od + timedelta(days=1)).isoformat()
        for label, syms in OPTION_PARENT_GROUPS.items():
            for s in ("definition", "statistics"):
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{od}.dbn"):
                    tot += c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                               symbols=syms, start=od.isoformat(), end=end)
    oh = c.metadata.get_cost(dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous",
                             symbols=["MNQ.v.0"], start="2025-08-01", end="2025-09-15")
    print(f"{n} sessions, {len(days)} options days: options ${tot:.2f} (uncached) + ohlcv ${oh:.2f}"
          f" = ${tot + oh:.2f}")


def load_ohlcv():
    """(ts, o, h, l, c, v) for MNQ.v.0, both cached ranges (fetches the
    Aug-Sep one on first use)."""
    import databento as db
    ranges = [("2025-08-01", "2025-09-15"), ("2025-09-15", "2025-12-10")]
    recs = []
    for a, b in ranges:
        path = OHLCV_PATH.format(a=a, b=b)
        if not os.path.exists(path):
            db.Historical().timeseries.get_range(
                dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous", symbols=["MNQ.v.0"],
                start=a, end=(date.fromisoformat(b) + timedelta(days=1)).isoformat(), path=path)
        recs += [(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                 for r in db.DBNStore.from_file(path)]
    recs = sorted(set(recs))
    return recs, [r[0] for r in recs]


class _Bar:
    __slots__ = ("start_ts", "high", "low")

    def __init__(self, ts, h, l):
        self.start_ts, self.high, self.low = ts, h, l


def ct_ns(d: date, hm: str) -> int:
    return int(datetime.combine(d, time.fromisoformat(hm), tzinfo=CT).timestamp()) * NS


def run() -> None:
    import bisect
    import csv
    from dataclasses import replace

    from orderflow.adapters import options_backfill
    from orderflow.config import INSTRUMENTS
    from orderflow.gex import GexTracker
    from orderflow.options import OptionsEngine
    from orderflow.risk import RiskModel
    from orderflow.trade import BracketManager

    cfg = INSTRUMENTS["MNQ"]
    tick = cfg.tick_size
    recs, ts_index = load_ohlcv()
    rows = []
    for d, prev, fut in sessions():
        eng = OptionsEngine()
        options_backfill(eng, prev.isoformat(), schemas=("definition", "statistics"))
        tracker = GexTracker(eng, fut)
        o_ns, end_ns = ct_ns(d, "08:30"), ct_ns(d, "14:55")
        i0, i1 = bisect.bisect_left(ts_index, o_ns), bisect.bisect_left(ts_index, end_ns)
        if i1 - i0 < 300:                                  # missing data day
            print(f"{d}: skipped ({i1 - i0} RTH bars)")
            continue
        rm = RiskModel(cfg)
        rm.seed([(r[0], r[2] - r[3]) for r in recs[max(0, i0 - 14):i0]])
        orb, fade = (BracketManager(cfg, 1, 0.75) for _ in range(2))
        or_hi = or_lo = None
        orb_done, n_fade = False, 0
        pv = v = p2v = 0.0
        ctx = tracker.update(o_ns, recs[i0][1])
        for ts, o, h, l, c, vol in recs[i0:i1]:
            orb.on_bar(o, h, l, ts)
            fade.on_bar(o, h, l, ts)
            hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
            reg = ctx.regime if ctx else "?"
            g_usd = ctx.total_gex if ctx else None
            # ORB: stop-entry inside the bar, exits from the next bar on
            if or_hi is not None and "08:45" <= hm < "11:00" and not orb_done and orb.flat:
                up, dn = h >= or_hi + tick, l <= or_lo - tick
                if up and dn:
                    orb_done = True                        # both sides in one bar: ambiguous, skip
                elif up or dn:
                    dirn = 1 if up else -1
                    trig = or_hi + tick if up else or_lo - tick
                    px = max(o, trig) if up else min(o, trig)   # gap through -> open
                    orb.fill_now(dirn, rm.plan(dirn, px, g_usd), px, ts, tag=reg)
                    orb_done = True
            # bar close: state updates
            rm.update(_Bar(ts, h, l))
            tp_ = (h + l + c) / 3
            pv, v, p2v = pv + tp_ * vol, v + vol, p2v + tp_ * tp_ * vol
            if hm <= "08:44":
                or_hi = h if or_hi is None else max(or_hi, h)
                or_lo = l if or_lo is None else min(or_lo, l)
            ctx = tracker.update(ts + 60 * NS, c) or ctx
            # FADE: signal at the close, fill next bar open
            if "09:00" <= hm < "14:30" and n_fade < 3 and fade.flat and v > 0:
                vw = pv / v
                sd = max(0.0, p2v / v - vw * vw) ** 0.5
                dirn = -1 if c > vw + sd else 1 if c < vw - sd else 0
                if dirn:
                    plan = rm.plan(dirn, c, g_usd)
                    if plan is not None:
                        dist = round(abs(c - vw) / tick) * tick
                        if dist >= 0.5 * plan.stop_points:
                            plan = replace(plan, target_points=dist, target=c + dirn * dist)
                            if fade.signal(dirn, plan, tag=reg):
                                n_fade += 1
        last = recs[i1] if i1 < len(recs) else recs[i1 - 1]
        for name, m in (("ORB", orb), ("FADE", fade)):
            m.flatten(last[1], last[0])
            for p in m.closed:
                rows.append(dict(session=d.isoformat(), strat=name, regime=p.tag,
                                 r=p.r_multiple, pnl=p.pnl_usd, reason=p.reason))
        print(f"{d}: ORB {len(orb.closed)} FADE {len(fade.closed)} trades", flush=True)

    with open("calibration/regime_trades.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["session", "strat", "regime", "r", "pnl", "reason"])
        w.writeheader()
        w.writerows(rows)
    report(rows)


def report(rows) -> None:
    def line(sel, label):
        if not sel:
            return f"  {label:<28} 0 trades"
        by = {}
        for x in sel:
            by.setdefault(x["session"], []).append(x["r"])
        keys = list(by)
        random.seed(9)
        boots = sorted(st.mean([r for k in random.choices(keys, k=len(keys)) for r in by[k]])
                       for _ in range(4000))
        rs = [x["r"] for x in sel]
        return (f"  {label:<28}{len(rs):>4} trades {len(keys):>3} sess  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%"
                f"  avg {st.mean(rs):+.3f}R  CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]"
                f"  net ${sum(x['pnl'] for x in sel):>+8,.0f}")

    print(f"\n{len({x['session'] for x in rows})} fresh sessions")
    for s in ("ORB", "FADE"):
        for reg in ("short", "long"):
            print(line([x for x in rows if x["strat"] == s and x["regime"] == reg], f"{s} in {reg} gamma"))
        print(line([x for x in rows if x["strat"] == s], f"{s} unconditional"))
    switch = [x for x in rows if (x["strat"], x["regime"]) in (("ORB", "short"), ("FADE", "long"))]
    print(line(switch, "REGIME SWITCH (pre-registered)"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    ap.add_argument("--report", action="store_true", help="re-print from calibration/regime_trades.csv")
    a = ap.parse_args()
    if a.cost:
        cost()
    elif a.report:
        import csv
        with open("calibration/regime_trades.csv", newline="") as f:
            report([dict(r, r=float(r["r"]), pnl=float(r["pnl"])) for r in csv.DictReader(f)])
    else:
        run()
