"""The Turtle rules (Covel, "The Complete TurtleTrader", ch. 5) on FTMO CFDs.

PRE-REGISTERED (2026-09-30, before any result; data = fetch_ftmo_d1.py):
  markets  31 FTMO symbols chosen before testing: 9 stock indexes, 4 metals,
           4 energy, 7 agriculture, 7 FX majors (no single stocks, no crypto).
           All daily history FTMO serves (indexes ~2017-, FX/gold ~2014-,
           agriculture 2023-).
  N        Turtle N: N = (19 x N_prev + TR) / 20, started from a 20-day mean TR
  S1       entry: trade through the prior 20-day high (long) / low (short),
           filled at the level or the open if it gapped past; exit: trade
           through the prior 10-day low / high. FILTER: skip the breakout if the
           previous S1 breakout (taken or not) was a winner.
  S2       entry 55-day breakout, exit 20-day breakout, no filter.
  stops    2N from the newest unit's entry, all units' stops moved to it.
  adding   one more unit each 1N (N at the first entry) in favour, 4 units max.
  both breakouts on one day = no entry; stop / exit hit on a gap = the open.
  costs    the spread (max of the bar's and today's) paid per unit round trip;
           FTMO swap (points x point per night, x3 on its triple-swap weekday)
  sizing   each unit = 0.5% of the starting equity per N (a 2N stop = 1%);
           S1 and S2 run side by side, no portfolio unit caps (reported)
  PASS     over all S1 + S2 positions: >= 30, avg P&L > 0, trade-bootstrap
           95% CI lower bound > 0, avg > 0 in both halves (by exit date)
  reported, not judged: S1 / S2 alone, per sector, US100.cash alone,
           portfolio P&L by year and max drawdown (marked to market daily)

  py research_turtle.py
"""
import csv
import json
import random
import statistics as st
from datetime import datetime, timezone

DIR = "calibration/turtle_d1"
SECTORS = {"indexes": ["US100.cash", "US500.cash", "US30.cash", "GER40.cash", "UK100.cash", "JP225.cash",
                       "AUS200.cash", "EU50.cash", "HK50.cash"],
           "metals": ["XAUUSD", "XAGUSD", "XPTUSD", "XCUUSD"],
           "energy": ["USOIL.cash", "UKOIL.cash", "NATGAS.cash", "HEATOIL.c"],
           "agri": ["CORN.c", "WHEAT.c", "SOYBEAN.c", "COFFEE.c", "COCOA.c", "COTTON.c", "SUGAR.c"],
           "fx": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"]}
RF = 0.5          # % of starting equity per N per unit


def load(sym):
    rows = list(csv.DictReader(open(f"{DIR}/{sym}.csv")))
    return [(datetime.fromtimestamp(int(r["time"]), timezone.utc).date(), float(r["open"]), float(r["high"]),
             float(r["low"]), float(r["close"]), int(r["spread_pts"])) for r in rows]


def n_series(b):
    tr = [b[0][2] - b[0][3]] + [max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4]))
                                for i in range(1, len(b))]
    out = [None] * len(b)
    if len(b) < 21:
        return out
    n = st.mean(tr[1:21])
    out[20] = n
    for i in range(21, len(b)):
        n = (19 * n + tr[i]) / 20
        out[i] = n
    return out


def run(sym, meta, entry_len, exit_len, use_filter):
    """-> (positions [(exit_date, pnl_pct)], daily {date: pnl_pct})"""
    b = load(sym)
    m = meta[sym]
    N = n_series(b)
    pt = m["point"]
    sw = {1: m["swap_long"] * pt, -1: m["swap_short"] * pt}
    triple = m["swap_3day"]                      # 0 = Sunday ... 6 = Saturday
    pos, daily = [], {}
    cur = None                                   # dict(dir, units=[(entry, spread_cost)], n0, stop, next_add)
    shadow = None                                # S1 filter: hypothetical 1-unit trade on every breakout
    last_shadow_win = False

    def add_daily(d, x):
        daily[d] = daily.get(d, 0.0) + x

    start = max(entry_len, 21)
    for i in range(start, len(b)):
        d, o, h, l, c, sp = b[i]
        n = N[i - 1]
        hi_e = max(x[2] for x in b[i - entry_len:i])
        lo_e = min(x[3] for x in b[i - entry_len:i])
        hi_x = max(x[2] for x in b[i - exit_len:i])
        lo_x = min(x[3] for x in b[i - exit_len:i])
        spread = max(sp, m["spread"]) * pt
        # ---------------- shadow trade for the S1 filter
        if use_filter:
            if shadow is not None:
                sd, se, sstop = shadow
                ex_lvl = max(sstop, lo_x) if sd > 0 else min(sstop, hi_x)
                if (l <= ex_lvl) if sd > 0 else (h >= ex_lvl):
                    px = min(o, ex_lvl) if sd > 0 else max(o, ex_lvl)
                    last_shadow_win = (px - se) * sd > 0
                    shadow = None
            if shadow is None and n:
                up, dn = h > hi_e, l < lo_e
                if up != dn:
                    sd = 1 if up else -1
                    se = max(o, hi_e) if up else min(o, lo_e)
                    shadow = (sd, se, se - sd * 2 * n)
                    shadow_new = True
                else:
                    shadow_new = False
            else:
                shadow_new = False
        # ---------------- live position
        if cur is not None:
            dr, n0 = cur["dir"], cur["n0"]
            prev_c = b[i - 1][4]
            ex_lvl = max(cur["stop"], lo_x) if dr > 0 else min(cur["stop"], hi_x)
            if (l <= ex_lvl) if dr > 0 else (h >= ex_lvl):
                px = min(o, ex_lvl) if dr > 0 else max(o, ex_lvl)
                day = sum((px - prev_c) * dr for _ in cur["units"]) / n0 * RF
                cost = len(cur["units"]) * spread / 2 / n0 * RF
                add_daily(d, day - cost)
                cur["pnl"] += day - cost
                pos.append((d, cur["pnl"]))
                cur = None
            else:
                day = sum((c - prev_c) * dr for _ in cur["units"]) / n0 * RF
                nights = 3 if d.isoweekday() % 7 == triple else 1
                swap = len(cur["units"]) * sw[dr] * nights / n0 * RF
                add_daily(d, day + swap)
                cur["pnl"] += day + swap
                while len(cur["units"]) < 4 and ((h >= cur["next_add"]) if dr > 0 else (l <= cur["next_add"])):
                    e = max(o, cur["next_add"]) if dr > 0 else min(o, cur["next_add"])
                    cur["units"].append(e)
                    x = ((c - e) * dr - spread / 2) / n0 * RF
                    add_daily(d, x)
                    cur["pnl"] += x
                    cur["stop"] = e - dr * 2 * n0
                    cur["next_add"] = e + dr * n0
        # ---------------- new entry
        if cur is None and n and not (pos and pos[-1][0] == d):
            up, dn = h > hi_e, l < lo_e
            if up != dn:
                if use_filter and shadow_new is False:
                    continue                     # breakout already handled by an open shadow: not a new signal
                if use_filter and last_shadow_win:
                    continue
                dr = 1 if up else -1
                e = max(o, hi_e) if up else min(o, lo_e)
                cur = dict(dir=dr, n0=n, units=[e], stop=e - dr * 2 * n, next_add=e + dr * n, pnl=0.0)
                x = ((c - e) * dr - spread / 2) / n * RF
                add_daily(d, x)
                cur["pnl"] = x
                # the entry day itself can hit the stop: checked from the next bar (daily data)
    if cur is not None:
        pos.append((b[-1][0], cur["pnl"]))
    return pos, daily


def boot_ci(xs):
    random.seed(37)
    bs = sorted(st.mean(random.choices(xs, k=len(xs))) for _ in range(4000))
    return bs[100], bs[-101]


def report(label, pos):
    if not pos:
        print(f"  {label:<24} no trades")
        return None
    xs = [p for _, p in pos]
    ds = sorted(d for d, _ in pos)
    mid = ds[len(ds) // 2]
    h1 = [p for d, p in pos if d < mid]
    h2 = [p for d, p in pos if d >= mid]
    lo, hi = boot_ci(xs)
    print(f"  {label:<24}{len(xs):>5} positions  win {100 * sum(x > 0 for x in xs) / len(xs):3.0f}%  "
          f"avg {st.mean(xs):+.3f}%  CI [{lo:+.3f}, {hi:+.3f}]  halves {st.mean(h1):+.3f}/{st.mean(h2):+.3f}  "
          f"total {sum(xs):+.1f}%  best {max(xs):+.1f}%")
    return len(xs), st.mean(xs), lo, st.mean(h1), st.mean(h2)


def main() -> None:
    meta = json.load(open(f"{DIR}/meta.json"))
    allpos, daily_all, by = [], {}, {}
    for sec, syms in SECTORS.items():
        for s in syms:
            if s not in meta:
                continue
            for sysname, (el, xl, flt) in {"S1": (20, 10, True), "S2": (55, 20, False)}.items():
                p, dly = run(s, meta, el, xl, flt)
                by.setdefault(sysname, []).extend(p)
                by.setdefault(sec, []).extend(p)
                by.setdefault(s, []).extend(p)
                allpos += p
                for d, x in dly.items():
                    daily_all[d] = daily_all.get(d, 0.0) + x
    print("Turtle rules on 31 FTMO CFDs (0.5% of starting equity per N per unit; % = of starting equity)\n")
    res = report("ALL (S1 + S2) PRIMARY", allpos)
    for k in ("S1", "S2", "indexes", "metals", "energy", "agri", "fx", "US100.cash", "XAUUSD"):
        report(k, by.get(k, []))
    eq, peak, mdd, yr = 0.0, 0.0, 0.0, {}
    for d in sorted(daily_all):
        eq += daily_all[d]
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
        yr[d.year] = yr.get(d.year, 0.0) + daily_all[d]
    print("\nportfolio P&L by year (% of starting equity, not compounded):")
    print("  " + "  ".join(f"{y}: {v:+.1f}%" for y, v in sorted(yr.items())))
    worst = min(daily_all.values())
    print(f"  total {eq:+.1f}%   max drawdown {mdd:.1f}%   worst day {worst:+.2f}%")
    if res:
        n, m, lo, m1, m2 = res
        print("\nVERDICT:", "PASS" if n >= 30 and m > 0 and lo > 0 and m1 > 0 and m2 > 0 else "FAIL")


if __name__ == "__main__":
    main()
