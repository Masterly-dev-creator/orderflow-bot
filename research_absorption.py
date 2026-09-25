"""Footprint absorption at key levels, on FRESH 2026 sessions.

PRE-REGISTERED (written before any 2026 data was loaded):
  sessions  weekdays 2026-01-05..04-02, excluding 01-19, 02-16, 04-03 and
            the roll week 03-09..03-13; MNQH6 before the roll, MNQM6 after
  data      footprint bars (1-min, bid/ask volume per price, delta) built
            from the `trades` schema through the normal MarketDataHub,
            08:30-12:00 CT; GEX from the previous trading day's options;
            ATR seed + prior-day levels from ohlcv-1m
  levels    call wall, put wall, zero gamma (point-in-time GexTracker) and
            the prior session's RTH (08:30-15:00 CT) high and low
  LONG      bar opens above a level L, low <= L + 2 ticks, close > L;
            delta <= -2 x median |delta| of the previous 30 bars (heavy
            selling absorbed); close in the upper half of the bar
  SHORT     mirror at resistance (opens below L, high >= L - 2 ticks,
            close < L, delta >= +2 x median |delta|, close in lower half)
  exec      next bar open; SL 2 ticks beyond the bar's extreme; TP 2R; skip
            if SL > 1.5 x ATR(14) or 0 contracts; $300 risk; 1 tick
            slippage; $0.75/side; max 3/session, one at a time; signals
            08:35-11:30 CT, flat at 12:00 CT
  PRIMARY   the above + the short-gamma fade veto (orderflow/filters.py,
            08:30-anchored VWAP from the footprint bars)
  PASS      avg R > 0 AND session-bootstrap 95% CI lower bound > 0 with
            >= 30 trades (fewer = INCONCLUSIVE)
  diagnostics (not deciding): no veto; GEX levels only; prior-day levels
  only; by gamma regime

  python research_absorption.py --cost
  python research_absorption.py
"""
import argparse
import bisect
import os
import random
import statistics as st
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS
from orderflow.filters import short_gamma_fade_veto
from orderflow.indicators import AnchoredVWAP
from orderflow.options import OPTION_PARENT_GROUPS
from orderflow.risk import RiskModel, RiskPlan
from orderflow.trade import BracketManager

A, B = date(2026, 1, 5), date(2026, 4, 2)
HOLIDAYS = {date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3)}
ROLL = (date(2026, 3, 9), date(2026, 3, 13))
OHLCV = "calibration/ohlcv1m_MNQ.v.0_2025-12-26_2026-04-04.dbn"
CFG = INSTRUMENTS["MNQ"]
TICK = CFG.tick_size


def trading_days():
    d = date(2025, 12, 29)
    while d <= B:
        if d.weekday() < 5 and d not in HOLIDAYS and d != date(2026, 1, 1):
            yield d
        d += timedelta(days=1)


def sessions():
    days = list(trading_days())
    for i, d in enumerate(days):
        if d < A or ROLL[0] <= d <= ROLL[1]:
            continue
        yield d, days[i - 1], ("MNQH6" if d < ROLL[0] else "MNQM6")


def utc_window(d: date) -> tuple[str, str]:
    """08:30-12:00 CT in UTC for that date (handles the DST switch)."""
    a = datetime.combine(d, time(8, 30), tzinfo=CT).astimezone(timezone.utc)
    b = datetime.combine(d, time(12, 0), tzinfo=CT).astimezone(timezone.utc)
    return a.strftime("%Y-%m-%dT%H:%M"), b.strftime("%Y-%m-%dT%H:%M")


def cost() -> None:
    import databento as db
    c = db.Historical()
    tr = op = 0.0
    for d, prev, fut in sessions():
        a, b = utc_window(d)
        tr += c.metadata.get_cost(dataset="GLBX.MDP3", schema="trades", symbols=[fut], start=a, end=b)
        end = (prev + timedelta(days=1)).isoformat()
        for label, syms in OPTION_PARENT_GROUPS.items():
            for s in ("definition", "statistics"):
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{prev}.dbn"):
                    op += c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                              symbols=syms, start=prev.isoformat(), end=end)
    oh = 0.0 if os.path.exists(OHLCV) else c.metadata.get_cost(
        dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous", symbols=["MNQ.v.0"],
        start="2025-12-26", end="2026-04-04")
    n = len(list(sessions()))
    print(f"{n} sessions: trades ${tr:.2f} + options ${op:.2f} + ohlcv ${oh:.2f} = ${tr + op + oh:.2f}")


def footprint_bars(d, fut):
    """Replay the session's trades through MarketDataHub -> closed FootprintBars."""
    import databento as db
    from orderflow.adapters import fetch_to_cache
    from orderflow.hub import MarketDataHub
    a, b = utc_window(d)
    path = f"calibration/trades_{fut}_{a.replace(':', '')}_{b.replace(':', '')}.dbn"
    if not os.path.exists(path):
        fetch_to_cache(db.Historical(), path, dataset="GLBX.MDP3", schema="trades",
                       symbols=[fut], start=a, end=b)
    cfg = replace(CFG, dbn_symbol=fut)
    hub = MarketDataHub()
    hub.register(cfg)
    bars = []
    hub.on_bar(lambda s, bar: bars.append(bar))
    for rec in db.DBNStore.from_file(path):
        hub.process_record(cfg.symbol, rec)
    return bars


def load_ohlcv():
    import databento as db
    from orderflow.adapters import fetch_to_cache
    if not os.path.exists(OHLCV):
        fetch_to_cache(db.Historical(), OHLCV, dataset="GLBX.MDP3", schema="ohlcv-1m",
                       stype_in="continuous", symbols=["MNQ.v.0"], start="2025-12-26", end="2026-04-04")
    recs = sorted({(r.ts_event, r.high / 1e9, r.low / 1e9) for r in db.DBNStore.from_file(OHLCV)})
    return recs, [r[0] for r in recs]


def ct(d, hm):
    return int(datetime.combine(d, time.fromisoformat(hm), tzinfo=CT).timestamp()) * NS


REJECTS: dict[str, int] = {}          # why signals did not become trades (diagnostic)


def _reject(why: str) -> None:
    REJECTS[why] = REJECTS.get(why, 0) + 1


def simulate(bars, levels_at, regime_at, rm_seed, prev_hilo, use_veto, level_set):
    rm = RiskModel(CFG)
    rm.seed(rm_seed)
    vw = AnchoredVWAP()
    m = BracketManager(CFG, 1, 0.75)
    deltas = []
    n = 0
    pending = None
    for i, bar in enumerate(bars):
        ts = bar.start_ts
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if pending is not None:
            dirn, plan, tag = pending
            m.fill_now(dirn, plan, bar.open, ts, tag)
            pending = None
        m.on_bar(bar.open, bar.high, bar.low, ts)
        if hm >= "12:00":
            m.flatten(bar.open, ts)
            break
        rm.update(bar)
        vw.update(bar)
        delta = bar.delta
        base = deltas[-30:]
        deltas.append(delta)
        if not ("08:35" <= hm <= "11:30") or not m.flat or n >= 3 or len(base) < 15:
            continue
        med = st.median(abs(x) for x in base)
        if med <= 0:
            continue
        close_ts = ts + 60 * NS
        lv = {}
        if level_set in ("all", "gex"):
            lv.update({k: v for k, v in levels_at(close_ts).items() if v is not None})
        if level_set in ("all", "prior"):
            lv.update({"pd_high": prev_hilo[0], "pd_low": prev_hilo[1]})
        mid = (bar.high + bar.low) / 2
        for name, L in lv.items():
            if L is None:
                continue
            long_ = (bar.open > L and bar.low <= L + 2 * TICK and bar.close > L
                     and delta <= -2 * med and bar.close >= mid)
            short = (bar.open < L and bar.high >= L - 2 * TICK and bar.close < L
                     and delta >= 2 * med and bar.close <= mid)
            if not (long_ or short):
                continue
            dirn = 1 if long_ else -1
            reg = regime_at(close_ts)
            _reject("signal")
            if use_veto and short_gamma_fade_veto(dirn, bar.close, vw.vwap, reg):
                _reject("veto")
                break
            stop = bar.low - 2 * TICK if dirn > 0 else bar.high + 2 * TICK
            sp = round(abs(bar.close - stop) / TICK) * TICK
            atr = rm.atr
            if sp <= 0 or atr is None or sp > 1.5 * atr:
                _reject(f"stop>1.5ATR (sp {sp:.2f}, atr {atr or 0:.2f})" if atr else "no ATR")
                break
            cnt = min(int(300 // (sp * CFG.point_value)), 10)
            if cnt <= 0:
                _reject("0 contracts")
                break
            plan = RiskPlan(dirn, bar.close, bar.close - dirn * sp, bar.close + dirn * 2 * sp,
                            sp, 2 * sp, cnt, cnt * sp * CFG.point_value, atr, 1.0)
            pending = (dirn, plan, f"{name}|{reg}")
            n += 1
            break
    if m.position is not None and bars:
        m.flatten(bars[-1].close, bars[-1].start_ts)
    return m.closed


def main() -> None:
    from orderflow.adapters import options_backfill
    from orderflow.gex import GexTracker
    from orderflow.options import OptionsEngine
    ohlcv, idx = load_ohlcv()
    variants = {"PRIMARY": dict(use_veto=True, level_set="all"),
                "no veto": dict(use_veto=False, level_set="all"),
                "GEX levels only": dict(use_veto=True, level_set="gex"),
                "prior-day levels only": dict(use_veto=True, level_set="prior")}
    out = {v: {} for v in variants}
    for d, prev, fut in sessions():
        bars = footprint_bars(d, fut)
        if len(bars) < 150:
            print(f"{d}: skipped ({len(bars)} bars)")
            continue
        eng = OptionsEngine()
        options_backfill(eng, prev.isoformat(), schemas=("definition", "statistics"))
        tr = GexTracker(eng, fut)
        ctxs = {}
        for bar in bars:                      # point-in-time GEX at each bar close
            ctxs[bar.start_ts + 60 * NS] = tr.update(bar.start_ts + 60 * NS, bar.close)

        def levels_at(t):
            c = ctxs.get(t)
            return {} if c is None else {"call_wall": c.call_wall, "put_wall": c.put_wall,
                                         "zero_gamma": c.zero_gamma}

        def regime_at(t):
            c = ctxs.get(t)
            return c.regime if c else None

        o_ns = ct(d, "08:30")
        i0 = bisect.bisect_left(idx, o_ns)
        seed = [(r[0], r[1] - r[2]) for r in ohlcv[max(0, i0 - 14):i0]]
        a, b = bisect.bisect_left(idx, ct(prev, "08:30")), bisect.bisect_left(idx, ct(prev, "15:00"))
        rth = ohlcv[a:b]
        hilo = (max(r[1] for r in rth), min(r[2] for r in rth)) if rth else (None, None)
        for v, kw in variants.items():
            out[v][d.isoformat()] = simulate(bars, levels_at, regime_at, seed, hilo, **kw)
        print(f"{d}: {len(bars)} bars  " + "  ".join(f"{v} {len(out[v][d.isoformat()])}" for v in variants),
              flush=True)

    def line(res, label):
        by = {s: [p.r_multiple for p in ps] for s, ps in res.items() if ps}
        rs = [x for v in by.values() for x in v]
        if not rs:
            return f"  {label:<26} 0 trades", 0, 0.0, 0.0
        random.seed(31)
        keys = list(by)
        boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]])
                       for _ in range(4000))
        pnl = sum(p.pnl_usd for ps in res.values() for p in ps)
        return (f"  {label:<26}{len(rs):>4} trades {len(keys):>3} sess  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%"
                f"  avg {st.mean(rs):+.3f}R  CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]  net ${pnl:>+8,.0f}",
                len(rs), st.mean(rs), boots[100])

    print(f"\n{len(out['PRIMARY'])} sessions")
    for v in variants:
        print(line(out[v], v + (" (pre-registered)" if v == "PRIMARY" else ""))[0])
    for reg in ("short", "long"):
        sub = {s: [p for p in ps if p.tag.endswith("|" + reg)] for s, ps in out["PRIMARY"].items()}
        print(line(sub, f"PRIMARY / {reg} gamma")[0])
    _, n, avg, lo = line(out["PRIMARY"], "")
    verdict = "INCONCLUSIVE" if n < 30 else "PASS" if avg > 0 and lo > 0 else "FAIL"
    print(f"\nVERDICT: {verdict}  ({n} trades, avg {avg:+.3f}R, CI lower {lo:+.3f})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    cost() if a.cost else main()
