"""How fast could L2 + BTM pass an FTMO $25k challenge (+10%) without
breaching -5% daily / -10% total? Monte Carlo over REAL historical days
(MNQ 2023-2026): each simulated day draws one historical day and takes BOTH
that day's BTM result and that day's L2 trades (keeps their correlation).

  py research_pass_odds.py
"""
import csv
import random
from collections import defaultdict

import research_beat_the_market as B
import research_nso as R
from orderflow import btm
from research_adam_profiles import Y25_main_period, load_year

ACC, TARGET, DAILY, TOTAL = 25000.0, 2500.0, 1250.0, 2500.0


def history():
    days = []
    for y in ("2023", "2024", "2025", "2026"):
        nq, nq_i = load_year(y)
        if y == "2025":
            Y25_main_period()
        R.use_period(y)
        ts = {d for d, _, _ in R.sessions()}
        seen = {e[0] for e in days}
        for d in R.trading_days():
            x = B.rth_day(nq, nq_i, d)
            if x and d not in seen:
                days.append((d, d in ts) + x)
    days.sort()
    btm_ret = {}
    for k, (d, tr, o, c, v) in enumerate(days):
        if k < 15 or not tr:
            continue
        sig = btm.sigma([btm.moves(e[2], e[3]) for e in days[k - 14:k]])
        if sig:
            btm_ret[d.isoformat()] = btm.day_result(o, days[k - 1][3][-1], c, v, sig, 1.95 / 2)[0]   # CFD spread
    l2 = defaultdict(float)
    for r in csv.DictReader(open("calibration/l2_expected_trades.csv")):
        l2[r["date"]] += float(r["r"])
    return [(btm_ret[k], l2.get(k, 0.0)) for k in sorted(btm_ret)]


def sim(hist, btm_notional, l2_risk, n_days, sims=20000):
    random.seed(11)
    passed = breached = 0
    for _ in range(sims):
        eq = 0.0
        for _ in range(n_days):
            b, r = random.choice(hist)
            day = b * btm_notional + r * l2_risk
            if day <= -DAILY:
                breached += 1
                break
            eq += day
            if eq <= -TOTAL:
                breached += 1
                break
            if eq >= TARGET:
                passed += 1
                break
    return passed / sims, breached / sims


def main() -> None:
    hist = history()
    px = 30600
    print(f"{len(hist)} historical days; BTM size in lots of US100.cash ($1/pt/lot at ~{px}), L2 in $ risk per trade\n")
    print(f"{'BTM lots':>8} {'L2 $/trade':>10} | {'pass in 1 month':>16} {'breach 1m':>9} | {'pass in 3 months':>16} {'breach 3m':>9}")
    for lots, risk in ((0.4, 175), (0.8, 175), (0.8, 350), (1.6, 350), (1.6, 500), (2.4, 700)):
        p1, b1 = sim(hist, lots * px, risk, 21)
        p3, b3 = sim(hist, lots * px, risk, 63)
        print(f"{lots:>8.1f} {risk:>10.0f} | {100 * p1:>15.1f}% {100 * b1:>8.1f}% | {100 * p3:>15.1f}% {100 * b3:>8.1f}%")


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------- sizing rules (added 2026-09-30)
def sim_rule(hist, btm_notional, l2_risk, n_days, rule, haircut=0.0, sims=20000):
    """rule 'fixed': constant size; 'dd': size x (distance to the -10% floor / 10%),
    i.e. shrinks in drawdown, back to full at breakeven, never above full.
    haircut: remove this fraction of each strategy's average edge (pessimism)."""
    mb = st_mean([b for b, _ in hist]) * haircut
    ml = st_mean([r for _, r in hist]) * haircut
    random.seed(11)
    passed = breached = 0
    for _ in range(sims):
        eq = 0.0
        for _ in range(n_days):
            b, r = random.choice(hist)
            k = 1.0 if rule == "fixed" else max(0.25, min(1.0, (eq + TOTAL) / TOTAL))
            day = k * ((b - mb) * btm_notional + (r - ml) * l2_risk)
            if day <= -DAILY:
                breached += 1
                break
            eq += day
            if eq <= -TOTAL:
                breached += 1
                break
            if eq >= TARGET:
                passed += 1
                break
    return passed / sims, breached / sims


def st_mean(xs):
    return sum(xs) / len(xs)


def sizing_report(hist):
    px = 30600
    print("\nsizing rules (pass% / breach%), 3 months and 12 months:")
    print(f"{'BTM lots':>8} {'L2 $':>6} {'rule':>6} {'edge':>9} | {'3m pass':>8} {'3m brch':>8} | {'12m pass':>8} {'12m brch':>8}")
    for lots, risk in ((0.8, 350), (1.2, 500), (1.6, 500)):
        for hc, lab in ((0.0, "backtest"), (0.5, "half")):
            for rule in ("fixed", "dd"):
                p3, b3 = sim_rule(hist, lots * px, risk, 63, rule, hc)
                p12, b12 = sim_rule(hist, lots * px, risk, 252, rule, hc)
                print(f"{lots:>8.1f} {risk:>6.0f} {rule:>6} {lab:>9} | {100 * p3:>7.1f}% {100 * b3:>7.1f}% | "
                      f"{100 * p12:>7.1f}% {100 * b12:>7.1f}%")


if __name__ == "__main__" and "--sizing" in __import__("sys").argv:
    sizing_report(history())
