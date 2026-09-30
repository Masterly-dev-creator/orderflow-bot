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
