"""L2 Monte Carlo + live tracking (Davey, "Building Winning Algorithmic
Trading Systems", ch. 14 / 23).

  py l2_monitor.py            Monte Carlo from the backtest trades + live trades from MT5 -> chart
  py l2_monitor.py --no-mt5   Monte Carlo only
  py l2_monitor.py --rebuild  recompute the backtest trades (slow; from the Databento cache)

EXPECTATION = every L2 backtest trade on MNQ: 2023, 2024, 2026 (research
period) + 2025 (held-out year), exactly as tested (research_nso.s1_his_band).
Cached in calibration/l2_expected_trades.csv.

QUIT RULE (set 2026-09-30, before any live result is compared):
  after >= 20 live L2 trades, if cumulative live R is below the Monte Carlo
  10th percentile for that trade count -> stop trading L2 and review.
  Independently, FTMO's 10% total limit = $2,500 = 14.3R at $175 a trade.

Live R = net profit (profit + commission + swap + fee) of each closed MT5
position with the bot's magic number, divided by the $175 risk.
"""
import argparse
import csv
import os
import random
import statistics as st
from datetime import datetime, timedelta, timezone

CACHE = "calibration/l2_expected_trades.csv"
CHART = "calibration/l2_tracking.html"
RISK_USD = 175.0
MAGIC = 770077
FTMO_LIMIT_R = 2500 / RISK_USD
MIN_LIVE = 20
SIMS = 20000


def rebuild():
    import databento as db
    import research_l2_2025 as Y25
    import research_nso as R
    from research_adam_profiles import Y25_main_period, load_year
    rows = []
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
            daily = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                            for f in Y25.D1_FILES for r in db.DBNStore.from_file(f)})
        R.use_period(y)
        if y != "2025":
            daily = R.load_1d()
        for d, prev, _ in R.sessions():
            if len(R.window(nq, nq_i, R.ct(d, "08:30"), R.ct(d, "15:00"))) < 300:
                continue
            cx = R.Ctx(d, prev, nq, nq_i, None, None, daily, None, None, lambda t: None, None)
            for p in R.s1_his_band(cx):
                rows.append((d.isoformat(), round(p.r_multiple, 4)))
        print(f"{y}: {sum(1 for r in rows if r[0].startswith(y))} trades", flush=True)
    with open(CACHE, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "r"])
        w.writerows(rows)


def load_expected():
    return [(r["date"], float(r["r"])) for r in csv.DictReader(open(CACHE))]


def monte_carlo(rs, n_max, trades_per_year):
    random.seed(7)
    paths = []
    for _ in range(SIMS):
        eq, path = 0.0, []
        for r in random.choices(rs, k=n_max):
            eq += r
            path.append(eq)
        paths.append(path)
    bands = []
    for n in range(n_max):
        col = sorted(p[n] for p in paths)
        bands.append((col[int(0.10 * SIMS)], col[int(0.50 * SIMS)], col[int(0.90 * SIMS)]))
    yr = int(round(trades_per_year))
    dds, rets, ruin1, ruin2 = [], [], 0, 0
    for p in paths:
        peak, mdd = 0.0, 0.0
        for x in p[:yr]:
            peak = max(peak, x)
            mdd = max(mdd, peak - x)
        dds.append(mdd)
        rets.append(p[yr - 1])
        ruin1 += min(p[:yr]) <= -FTMO_LIMIT_R
        ruin2 += min(p[:2 * yr]) <= -FTMO_LIMIT_R
    return bands, dds, rets, ruin1 / SIMS, ruin2 / SIMS


def live_trades():
    import MetaTrader5 as mt5
    if not mt5.initialize(path=r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe"):
        raise SystemExit(f"MT5: {mt5.last_error()}")
    deals = mt5.history_deals_get(datetime(2026, 1, 1, tzinfo=timezone.utc), datetime.now(timezone.utc) + timedelta(days=1))
    pos = {}
    for x in deals or []:
        if x.magic != MAGIC:
            continue
        p = pos.setdefault(x.position_id, {"net": 0.0, "closed": False, "time": x.time, "comment": ""})
        p["net"] += x.profit + x.commission + x.swap + getattr(x, "fee", 0.0)
        if x.entry == mt5.DEAL_ENTRY_IN:
            p["comment"] = x.comment
            p["time"] = x.time
        if x.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY):
            p["closed"] = True
    out = [(datetime.fromtimestamp(p["time"], timezone.utc).strftime("%Y-%m-%d %H:%M"), p["net"] / RISK_USD, p["comment"])
           for p in pos.values() if p["closed"] and "test" not in p["comment"].lower()]
    return sorted(out)


def chart(bands, live, n_show):
    W, H, L, Rm, T, B = 760, 380, 56, 20, 24, 44
    lo = min(min(b[0] for b in bands[:n_show]), min([0.0] + [x for x in live]))
    hi = max(max(b[2] for b in bands[:n_show]), max([0.0] + [x for x in live]))
    pad = 0.08 * (hi - lo)
    lo, hi = lo - pad, hi + pad
    X = lambda n: L + (W - L - Rm) * n / n_show
    Y = lambda v: T + (H - T - B) * (hi - v) / (hi - lo)
    band = " ".join(f"{X(n + 1):.1f},{Y(b[2]):.1f}" for n, b in enumerate(bands[:n_show])) + " " + \
           " ".join(f"{X(n + 1):.1f},{Y(b[0]):.1f}" for n, b in reversed(list(enumerate(bands[:n_show]))))
    med = " ".join(f"{X(n + 1):.1f},{Y(b[1]):.1f}" for n, b in enumerate(bands[:n_show]))
    p10 = " ".join(f"{X(n + 1):.1f},{Y(b[0]):.1f}" for n, b in enumerate(bands[:n_show]))
    act = f"{X(0):.1f},{Y(0):.1f} " + " ".join(f"{X(n + 1):.1f},{Y(v):.1f}" for n, v in enumerate(live))
    step = 5 if (hi - lo) < 40 else 10
    grid = ""
    v = step * int(lo // step)
    while v <= hi:
        grid += (f'<line x1="{L}" x2="{W - Rm}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="grid{" zero" if v == 0 else ""}"/>'
                 f'<text x="{L - 8}" y="{Y(v) + 4:.1f}" class="tick" text-anchor="end">{v:+d}R</text>')
        v += step
    xt = "".join(f'<text x="{X(n):.1f}" y="{H - B + 18}" class="tick" text-anchor="middle">{n}</text>'
                 for n in range(0, n_show + 1, 20))
    pts = "".join(f'<circle cx="{X(n + 1):.1f}" cy="{Y(v):.1f}" r="4" class="pt"><title>trade {n + 1}: {v:+.2f}R '
                  f'(10th pct {bands[n][0]:+.1f}R, median {bands[n][1]:+.1f}R)</title></circle>' for n, v in enumerate(live))
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>L2 Live Tracking</title><style>
:root{{--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--grid:#e4e3df;--band:#cde2fb;--exp:#2a78d6;--act:#eb6834}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--surface:#1a1a19;--ink:#fff;--ink2:#c3c2b7;--grid:#383835;--band:#184f95;--exp:#3987e5;--act:#d95926}}}}
:root[data-theme="dark"]{{--surface:#1a1a19;--ink:#fff;--ink2:#c3c2b7;--grid:#383835;--band:#184f95;--exp:#3987e5;--act:#d95926}}
body{{background:var(--surface);color:var(--ink);font:14px/1.45 system-ui,sans-serif;margin:0;padding:16px}}
svg{{width:100%;max-width:{W}px;height:auto}} .grid{{stroke:var(--grid);stroke-width:1}} .zero{{stroke:var(--ink2)}}
.tick{{fill:var(--ink2);font-size:11px}} .band{{fill:var(--band);opacity:.6}} .med{{fill:none;stroke:var(--exp);stroke-width:2;stroke-dasharray:5 4}}
.p10{{fill:none;stroke:var(--exp);stroke-width:1.5}} .act{{fill:none;stroke:var(--act);stroke-width:2}} .pt{{fill:var(--act);stroke:var(--surface);stroke-width:2}}
.lab{{font-size:12px;fill:var(--ink2)}} .key span{{display:inline-block;width:14px;height:3px;vertical-align:middle;margin:0 6px 0 14px}}
</style></head><body><h3 style="margin:0 0 4px">L2 live vs expected (cumulative R per trade)</h3>
<div class="key" style="color:var(--ink2);font-size:12px"><span style="background:var(--act)"></span>live L2 trades
<span style="background:var(--exp)"></span>expected median (dashed)<span style="background:var(--band);height:10px"></span>10th-90th percentile
&nbsp;&middot;&nbsp;quit line = the band's lower edge after {MIN_LIVE} trades</div>
<svg viewBox="0 0 {W} {H}" role="img" aria-label="L2 cumulative R versus Monte Carlo bands">{grid}
<polygon points="{band}" class="band"/><polyline points="{p10}" class="p10"/><polyline points="{med}" class="med"/>
<line x1="{X(MIN_LIVE):.1f}" x2="{X(MIN_LIVE):.1f}" y1="{T}" y2="{H - B}" stroke="var(--ink2)" stroke-dasharray="2 3"/>
<text x="{X(MIN_LIVE) + 4:.1f}" y="{T + 12}" class="lab">quit rule starts</text>
<polyline points="{act}" class="act"/>{pts}{xt}
<text x="{(L + W - Rm) / 2}" y="{H - 6}" class="tick" text-anchor="middle">live trade number</text></svg>
<p style="color:var(--ink2);font-size:12px">Bands: {SIMS:,} Monte Carlo paths resampled from the backtest trades. Hover a point for its values.</p>
</body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--no-mt5", action="store_true")
    a = ap.parse_args()
    if a.rebuild or not os.path.exists(CACHE):
        rebuild()
    exp = load_expected()
    rs = [r for _, r in exp]
    years = {d[:4] for d, _ in exp}
    sessions = {"2023": 228, "2024": 229, "2025": 218, "2026": 106}
    tpy = len(rs) / sum(sessions[y] for y in years) * 250
    print(f"expected: {len(rs)} backtest trades, avg {st.mean(rs):+.3f}R, win {100 * sum(r > 0 for r in rs) / len(rs):.0f}%, "
          f"about {tpy:.0f} trades a year")
    for y in sorted(years):
        yr = [r for d, r in exp if d.startswith(y)]
        print(f"   {y}: {len(yr)} trades avg {st.mean(yr):+.3f}R")
    n_max = 200
    bands, dds, rets, ruin1, ruin2 = monte_carlo(rs, n_max, tpy)
    dds.sort()
    rets.sort()
    q = lambda xs, p: xs[int(p * (len(xs) - 1))]
    print(f"\nMonte Carlo, one year ({tpy:.0f} trades), {SIMS:,} paths at ${RISK_USD:.0f} a trade:")
    print(f"   return   median {q(rets, .5):+.1f}R (${q(rets, .5) * RISK_USD:+,.0f})   10th pct {q(rets, .1):+.1f}R   "
          f"90th pct {q(rets, .9):+.1f}R   P(losing year) {100 * sum(r < 0 for r in rets) / SIMS:.0f}%")
    print(f"   max drawdown  median {q(dds, .5):.1f}R (${q(dds, .5) * RISK_USD:,.0f})   90th pct {q(dds, .9):.1f}R   "
          f"95th pct {q(dds, .95):.1f}R (${q(dds, .95) * RISK_USD:,.0f})")
    print(f"   return / drawdown (medians) {q(rets, .5) / q(dds, .5):.2f}   (Davey wants >= 2)")
    print(f"   P(hitting FTMO's -10% = -{FTMO_LIMIT_R:.1f}R from the start)  within 1 year {100 * ruin1:.1f}%   within 2 years {100 * ruin2:.1f}%")
    print("   quit line (10th percentile of cumulative R):  " +
          "  ".join(f"{n}: {bands[n - 1][0]:+.1f}R" for n in (20, 30, 50, 100)))
    live = []
    if not a.no_mt5:
        lt = live_trades()
        cum, eq = [], 0.0
        for t, r, c in lt:
            eq += r
            cum.append(eq)
            print(f"   live {t}  {r:+.2f}R  cum {eq:+.2f}R  {c}")
        live = cum
        n = len(live)
        if n == 0:
            print("\nlive: no closed L2 trades yet")
        else:
            b = bands[n - 1]
            status = ("BELOW THE QUIT LINE -> stop and review" if n >= MIN_LIVE and live[-1] < b[0]
                      else f"quit rule not active until {MIN_LIVE} trades" if n < MIN_LIVE else "inside expectations")
            print(f"\nlive: {n} trades, cumulative {live[-1]:+.2f}R  (expected median {b[1]:+.1f}R, "
                  f"10th pct {b[0]:+.1f}R, 90th pct {b[2]:+.1f}R) -> {status}")
    with open(CHART, "w", encoding="utf-8") as f:
        f.write(chart(bands, live, max(60, min(n_max, len(live) + 20))))
    print(f"chart: {CHART}")


if __name__ == "__main__":
    main()
