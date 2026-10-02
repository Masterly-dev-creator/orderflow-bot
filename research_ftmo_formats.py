"""L2 + BTM against the two FTMO evaluation formats (rules as pasted 2026-09-30),
Monte Carlo over REAL historical days (research_pass_odds.history: each day
carries that day's BTM result and L2 trades). Sizes are % of the account, so
the results hold for $10k, $25k, ... alike. Drawdown-scaled sizing.

  1-step : +10% target; daily loss 3%; total loss 10%; best-day rule: at the
           pass, no single day may exceed 50% of the total profit (else keep trading)
  2-step : Phase 1 +10% then Verification +5% (fresh start); daily 5%; total 10%;
           >= 4 trading days in each phase

  py research_ftmo_formats.py
"""
import random

import research_pass_odds as P

PX = 30600


def run(hist, btm_pct, l2_pct, days, fmt, haircut=0.0, sims=20000):
    """btm_pct: BTM notional as % of the account; l2_pct: L2 risk per trade as % of the account."""
    mb = sum(b for b, _ in hist) / len(hist) * haircut
    ml = sum(r for _, r in hist) / len(hist) * haircut
    random.seed(5)
    passed = breached = 0
    for _ in range(sims):
        phases = [(10.0, 3.0, 0)] if fmt == "1step" else [(10.0, 5.0, 4), (5.0, 5.0, 4)]
        ph, eq, best, n_days, day_i, done = 0, 0.0, 0.0, 0, 0, None
        while day_i < days and done is None:
            target, daily, min_days = phases[ph]
            b, r = random.choice(hist)
            k = max(0.25, min(1.0, (eq + 10.0) / 10.0))
            day = k * ((b - mb) * btm_pct + (r - ml) * l2_pct)        # % of the account
            day_i += 1
            n_days += 1
            if day <= -daily:
                done = "breach"
                break
            eq += day
            best = max(best, day)
            if eq <= -10.0:
                done = "breach"
                break
            ok_best = fmt != "1step" or best <= 0.5 * eq
            if eq >= target and n_days >= min_days and ok_best:
                ph += 1
                if ph == len(phases):
                    done = "pass"
                else:
                    eq, best, n_days = 0.0, 0.0, 0
        passed += done == "pass"
        breached += done == "breach"
    return 100 * passed / sims, 100 * breached / sims


def main() -> None:
    hist = P.history()
    print("pass% / breach% (the rest are still running); sizes as % of the account\n")
    print(f"{'BTM notional':>12} {'L2 risk':>8} | {'format':<7} | {'1 month':>15} {'3 months':>15} | {'3m, half edge':>15}")
    for btm_pct, l2_pct, lab in ((100 * 0.8 * PX / 25000, 1.4, "0.8 lot/$350 on 25k"),
                                 (100 * 1.6 * PX / 25000, 2.0, "1.6 lot/$500 on 25k"),
                                 (100 * 2.4 * PX / 25000, 2.8, "2.4 lot/$700 on 25k")):
        for fmt in ("1step", "2step"):
            a = run(hist, btm_pct, l2_pct, 21, fmt)
            b = run(hist, btm_pct, l2_pct, 63, fmt)
            c = run(hist, btm_pct, l2_pct, 63, fmt, 0.5)
            print(f"{btm_pct:>11.0f}% {l2_pct:>7.1f}% | {fmt:<7} | {a[0]:>6.1f}% / {a[1]:>4.1f}% {b[0]:>6.1f}% / {b[1]:>4.1f}% | "
                  f"{c[0]:>6.1f}% / {c[1]:>4.1f}%   ({lab})")


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------- sizing-rule comparison (added 2026-10-01)
# PRE-REGISTERED before running. Same days, same formats, same full size; only the size factor differs:
#   dd    : current rule -- factor = distance to the -10% floor / 10%, clamped to [0.25, 1]
#   ramp  : For Traders' blog -- 0.5 until the phase is +3% up, then 1.0; 0.5 for the day after any
#           losing day; back to 0.5 once within 2% of the phase target
#   both  : min(dd, ramp)
#   fixed : 1.0 always
def run_rule(hist, btm_pct, l2_pct, days, fmt, rule, haircut=0.0, sims=20000):
    mb = sum(b for b, _ in hist) / len(hist) * haircut
    ml = sum(r for _, r in hist) / len(hist) * haircut
    random.seed(5)
    passed = breached = 0
    for _ in range(sims):
        phases = [(10.0, 3.0, 0)] if fmt == "1step" else [(10.0, 5.0, 4), (5.0, 5.0, 4)]
        ph, eq, best, n_days, lost_yday, done = 0, 0.0, 0.0, 0, False, None
        for _d in range(days):
            target, daily, min_days = phases[ph]
            f_dd = max(0.25, min(1.0, (eq + 10.0) / 10.0))
            f_ramp = 0.5 if (eq < 3.0 or lost_yday or eq >= target - 2.0) else 1.0
            k = {"dd": f_dd, "ramp": f_ramp, "both": min(f_dd, f_ramp), "fixed": 1.0}[rule]
            b, r = random.choice(hist)
            day = k * ((b - mb) * btm_pct + (r - ml) * l2_pct)
            n_days += 1
            lost_yday = day < 0
            if day <= -daily:
                done = "breach"
                break
            eq += day
            best = max(best, day)
            if eq <= -10.0:
                done = "breach"
                break
            if eq >= target and n_days >= min_days and (fmt != "1step" or best <= 0.5 * eq):
                ph += 1
                if ph == len(phases):
                    done = "pass"
                    break
                eq, best, n_days = 0.0, 0.0, 0
        passed += done == "pass"
        breached += done == "breach"
    return 100 * passed / sims, 100 * breached / sims


def compare_rules():
    hist = P.history()
    print("2-STEP, pass% / breach% ; 'half' = both edges cut in half\n")
    print(f"{'full size (per 25k)':<22} {'rule':<6} | {'1 month':>13} | {'3 months':>13} | {'6 months':>13} | {'3m half edge':>13}")
    for btm_pct, l2_pct, lab in ((100 * 1.6 * PX / 25000, 2.0, "1.6 lot / $500"),
                                 (100 * 2.4 * PX / 25000, 2.8, "2.4 lot / $700")):
        for rule in ("fixed", "dd", "ramp", "both"):
            a = run_rule(hist, btm_pct, l2_pct, 21, "2step", rule)
            b = run_rule(hist, btm_pct, l2_pct, 63, "2step", rule)
            c = run_rule(hist, btm_pct, l2_pct, 126, "2step", rule)
            h = run_rule(hist, btm_pct, l2_pct, 63, "2step", rule, 0.5)
            print(f"{lab:<22} {rule:<6} | {a[0]:5.1f} / {a[1]:4.1f} | {b[0]:5.1f} / {b[1]:4.1f} | {c[0]:5.1f} / {c[1]:4.1f} | "
                  f"{h[0]:5.1f} / {h[1]:4.1f}")


if __name__ == "__main__" and "--rules" in __import__("sys").argv:
    compare_rules()


# ---------------------------------------------------------------- cost per funded account (added 2026-10-02)
# PRE-REGISTERED before running. FTMO 2-step, $25k, fee assumed $270 (about EUR 250), no time limit.
#   challenge: run until pass or breach (cap 500 trading days); a breach = buy a new challenge
#   funded   : the same sizing rule for 252 trading days; every 21 days, if the account is up,
#              80% of the profit is paid out and the balance resets; a breach ends it
#   compared : our bots (backtest edge, and edges halved) at several sizes, and "max aggression"
#              with ZERO edge (both strategies' mean removed) as in the video's argument
FEE, SPLIT, ACC = 270.0, 0.80, 25000.0


def to_end(hist, btm_pct, l2_pct, rule, haircut, rnd, cap=500):
    mb = sum(b for b, _ in hist) / len(hist) * haircut
    ml = sum(r for _, r in hist) / len(hist) * haircut
    phases = [(10.0, 5.0, 4), (5.0, 5.0, 4)]
    ph, eq, n = 0, 0.0, 0
    for day_i in range(1, cap + 1):
        target, daily, min_days = phases[ph]
        k = 1.0 if rule == "fixed" else max(0.25, min(1.0, (eq + 10.0) / 10.0))
        b, r = rnd.choice(hist)
        day = k * ((b - mb) * btm_pct + (r - ml) * l2_pct)
        n += 1
        if day <= -daily:
            return "breach", day_i
        eq += day
        if eq <= -10.0:
            return "breach", day_i
        if eq >= target and n >= min_days:
            ph += 1
            if ph == 2:
                return "pass", day_i
            eq, n = 0.0, 0
    return "open", cap


def funded_year(hist, btm_pct, l2_pct, rule, haircut, rnd):
    mb = sum(b for b, _ in hist) / len(hist) * haircut
    ml = sum(r for _, r in hist) / len(hist) * haircut
    eq, paid = 0.0, 0.0
    for d in range(1, 253):
        k = 1.0 if rule == "fixed" else max(0.25, min(1.0, (eq + 10.0) / 10.0))
        b, r = rnd.choice(hist)
        day = k * ((b - mb) * btm_pct + (r - ml) * l2_pct)
        if day <= -5.0:
            return paid
        eq += day
        if eq <= -10.0:
            return paid
        if d % 21 == 0 and eq > 0:
            paid += SPLIT * eq / 100 * ACC
            eq = 0.0
    return paid


def cost_per_funded():
    hist = P.history()
    rnd = random.Random(9)
    print("FTMO 2-step $25k, fee $270, rebuy after a breach; funded year paid 80% monthly\n")
    print(f"{'set-up':<44} {'pass/try':>8} {'fees/funded':>11} {'days to fund':>12} {'funded yr payout':>16} {'net yr 1':>9}")
    cases = [("bots 0.4 lot / $175 (current), dd", 0.4, 175, "dd", 0.0),
             ("bots 1.6 lot / $500, dd", 1.6, 500, "dd", 0.0),
             ("bots 1.6 lot / $500, dd, HALF edge", 1.6, 500, "dd", 0.5),
             ("bots 2.4 lot / $700, fixed", 2.4, 700, "fixed", 0.0),
             ("bots 4.0 lot / $1100, fixed (aggressive)", 4.0, 1100, "fixed", 0.0),
             ("bots 4.0 lot / $1100, fixed, HALF edge", 4.0, 1100, "fixed", 0.5),
             ("ZERO edge, 4.0 lot / $1100, fixed", 4.0, 1100, "fixed", 1.0),
             ("ZERO edge, 8.0 lot / $2200, fixed (max)", 8.0, 2200, "fixed", 1.0)]
    for lab, lots, risk, rule, hc in cases:
        btm_pct, l2_pct = 100 * lots * PX / ACC, 100 * risk / ACC
        tries, days, funded, n_sims = 0, 0, 0, 3000
        for _ in range(n_sims):
            while True:
                tries += 1
                res, d = to_end(hist, btm_pct, l2_pct, rule, hc, rnd)
                days += d
                if res == "pass":
                    funded += 1
                    break
                if res == "open":
                    break
        p = funded / tries
        pay = sum(funded_year(hist, btm_pct, l2_pct, rule, hc, rnd) for _ in range(3000)) / 3000
        fees = FEE / p if p else float("inf")
        print(f"{lab:<44} {100 * p:7.1f}% {fees:>10,.0f}$ {days / max(1, funded):>11.0f}d {pay:>15,.0f}$ {pay - fees:>8,.0f}$")


if __name__ == "__main__" and "--cost" in __import__("sys").argv:
    cost_per_funded()
