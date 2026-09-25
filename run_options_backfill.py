"""Replay one day of CME options through OptionsEngine and print flow, open
interest and GEX / implied vol.

  python run_options_backfill.py --day 2025-11-21                 # NQ/MNQ
  python run_options_backfill.py --day 2025-11-20 --product eur   # euro FX (6E)

NQ: BILLED ~$0.36/day (definition + statistics + tbbo, four parent groups);
flow quantities are NQ-equivalent contracts (MNQ = 0.1).
EUR: ~$0.012/day (definition + statistics only -- GEX / implied vol, no flow).
Cached days (.dbn in --cache) are free.
"""
import argparse
from datetime import date, datetime, time

import numpy as np

from orderflow.adapters import options_backfill
from orderflow.core import CT
from orderflow.gex import TRACKER_PARAMS, GexModel
from orderflow.options import EUR_OPTION_PARENT_GROUPS, OPTION_PARENT_GROUPS, OptionsEngine

PRODUCTS = {
    "nq": dict(groups=OPTION_PARENT_GROUPS, schemas=("definition", "statistics", "tbbo"),
               params=TRACKER_PARAMS["MNQ"], px=".2f", k=".0f"),
    "eur": dict(groups=EUR_OPTION_PARENT_GROUPS, schemas=("definition", "statistics"),
                params=TRACKER_PARAMS["M6E"], px=".5f", k=".4f"),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", required=True, help="UTC day, e.g. 2025-11-21")
    ap.add_argument("--product", choices=sorted(PRODUCTS), default="nq")
    ap.add_argument("--cache", default=".", help="directory for .dbn cache")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--rate", type=float, default=0.04, help="discount rate for Black-76")
    ap.add_argument("--bucket", type=float, help="GEX level bucket (default per product)")
    args = ap.parse_args()
    spec = PRODUCTS[args.product]

    eng = OptionsEngine()
    n = options_backfill(eng, args.day, groups=spec["groups"], cache_dir=args.cache,
                         schemas=spec["schemas"])
    print(f"{n:,} records; {len(eng.registry.contracts):,} options, "
          f"{len(eng.registry.spreads):,} spreads defined")

    if args.product == "eur":
        print_gex(eng, date.fromisoformat(args.day), args, spec)
        return

    f = eng.flow
    print(f"unattributed: unknown {f.unknown_volume:,} contracts, "
          f"non-option spread legs {f.non_option_leg_volume:,}")

    # strikes hold the LAST session in the replay (totals reset at 17:00 CT)
    td = f.trade_date(f.session_id * 1_000_000_000) if f.session_id else None
    print(f"\nflow, session for trade date {td} -- top {args.top} by volume:")
    print(f"  {'future':<7}{'expiry':<12}{'strike':>8} cp {'volume':>9}{'net':>9}"
          f"{'leg_vol':>9}{'leg_net':>9}{'premium $':>14}")
    for (fut, exp, k, cp), s in sorted(f.strikes.items(), key=lambda kv: -kv[1].volume)[:args.top]:
        print(f"  {fut:<7}{str(exp):<12}{k:>8.0f} {cp:<2}{s.volume:>9.1f}{s.net:>+9.1f}"
              f"{s.leg_volume:>9.1f}{s.leg_net:>+9.1f}{s.premium_usd:>14,.0f}")

    if td:
        oi = eng.oi.by_strike(td)
        refs = sorted({str(d) for d in eng.oi.ref_date.values()})
        print(f"\nopen interest (ref date {', '.join(refs)}), unexpired, top {args.top}:")
        for (fut, exp, k, cp), q in sorted(oi.items(), key=lambda kv: -kv[1])[:args.top]:
            print(f"  {fut:<7}{str(exp):<12}{k:>8.0f} {cp:<2}{q:>9.1f}")

        print_gex(eng, td, args, spec)


def print_gex(eng: OptionsEngine, td, args, spec) -> None:
    # snapshot at the session close (16:00 CT): today's settlements, OI as of
    # the previous day -- i.e. what the NEXT session starts from
    p, px, kf = spec["params"], spec["px"], spec["k"]
    bucket = args.bucket or p["bucket"]
    as_of = int(datetime.combine(td, time(16, 0), tzinfo=CT).timestamp() * 1_000_000_000)
    try:
        m = GexModel(eng, as_of, r=args.rate, min_price=p["min_price"])
    except ValueError as e:
        print(f"\nGEX: {e}")
        return
    sref = sorted({str(d) for d in eng.oi.settlement_date.values()})
    print(f"\nGEX as of {td} 16:00 CT (settlements {', '.join(sref)}; dealer long calls / short puts)")
    print("parity forwards / ATM IV per expiry:")
    for ef in sorted(m.expiry_forwards, key=lambda e: (e.expiry, e.future)):
        sel = (m.expiry == ef.expiry) & (m.future == ef.future)
        k_atm = m.strike[sel][np.argmin(np.abs(m.strike[sel] - ef.forward))]
        atm_iv = np.nanmean(m.iv[sel & (m.strike == k_atm)])
        n_oi = int((m.oi[sel] > 0).sum())
        print(f"  {ef.future:<6}{str(ef.expiry):<12}F={ef.forward:>10{px}}  ATM IV {atm_iv:6.1%}"
              f"  contracts w/ OI {n_oi:>5}")
    iv = m.atm_iv()
    if iv:
        mv = m.expected_move(m.ref_forward)
        print(f"nearest-expiry ATM IV {iv[0]:.2%} (expiry {iv[1]}): 1-sigma 24h move "
              f"{mv:{px}} ({100 * mv / m.ref_forward:.2f}%)  [calendar time: a weekend inside "
              f"the expiry dilutes it]")
    g = m.gex()
    print(f"reference future {m.ref_future} F={m.ref_forward:{px}}")
    for label, dte in (("all expiries", None), ("<= 7 DTE", 7)):
        mask = m._dte_mask(dte)
        zg = m.zero_gamma(step=p["step"], max_dte=dte)
        cw, pw = m.walls(bucket=bucket, max_dte=dte)
        print(f"  {label:<13} total ${g[mask].sum() / 1e6:>9,.1f}M/1%  "
              f"(calls ${g[mask & m.is_call].sum() / 1e6:,.1f}M, puts ${g[mask & ~m.is_call].sum() / 1e6:,.1f}M)  "
              f"zero gamma {format(zg, px) if zg else '-'}  call wall {cw}  put wall {pw}")
    lv = m.by_level(bucket=bucket)
    print(f"top {args.top} levels by |GEX| ({bucket:g} buckets, {m.ref_future} terms):")
    for L, (c, pv) in sorted(lv.items(), key=lambda kv: -abs(kv[1][0] + kv[1][1]))[:args.top]:
        print(f"  {L:>10{kf}}  net ${(c + pv) / 1e6:>8.1f}M   calls ${c / 1e6:>7.1f}M   puts ${pv / 1e6:>7.1f}M")


if __name__ == "__main__":
    main()
