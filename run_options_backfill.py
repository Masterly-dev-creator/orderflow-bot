"""Replay one day of NQ/MNQ options (definitions + statistics + tbbo) through
OptionsEngine and print flow + open interest by strike.

  python run_options_backfill.py --day 2025-11-21

BILLED (~$0.36/day, all four parent groups) unless the .dbn files are
already in --cache (same names as diag_nq_*.py; cached days are free).
All quantities are NQ-equivalent contracts (MNQ = 0.1).
"""
import argparse
from datetime import datetime, time

import numpy as np

from orderflow.adapters import options_backfill
from orderflow.core import CT
from orderflow.gex import GexModel
from orderflow.options import OptionsEngine


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", required=True, help="UTC day, e.g. 2025-11-21")
    ap.add_argument("--cache", default=".", help="directory for .dbn cache")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--rate", type=float, default=0.04, help="discount rate for Black-76")
    ap.add_argument("--bucket", type=float, default=50, help="GEX level bucket, points")
    args = ap.parse_args()

    eng = OptionsEngine()
    n = options_backfill(eng, args.day, cache_dir=args.cache)
    f = eng.flow
    print(f"{n:,} records; {len(eng.registry.contracts):,} options, "
          f"{len(eng.registry.spreads):,} spreads defined")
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

        print_gex(eng, td, args)


def print_gex(eng: OptionsEngine, td, args) -> None:
    # snapshot at the session close (16:00 CT): today's settlements, OI as of
    # the previous day -- i.e. what the NEXT session starts from
    as_of = int(datetime.combine(td, time(16, 0), tzinfo=CT).timestamp() * 1_000_000_000)
    try:
        m = GexModel(eng, as_of, r=args.rate)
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
        print(f"  {ef.future:<6}{str(ef.expiry):<12}F={ef.forward:>10.2f}  ATM IV {atm_iv:6.1%}"
              f"  contracts w/ OI {n_oi:>5}")
    g = m.gex()
    print(f"reference future {m.ref_future} F={m.ref_forward:.2f}")
    for label, dte in (("all expiries", None), ("<= 7 DTE", 7)):
        mask = m._dte_mask(dte)
        zg = m.zero_gamma(max_dte=dte)
        cw, pw = m.walls(bucket=args.bucket, max_dte=dte)
        print(f"  {label:<13} total ${g[mask].sum() / 1e6:>9,.1f}M/1%  "
              f"(calls ${g[mask & m.is_call].sum() / 1e6:,.1f}M, puts ${g[mask & ~m.is_call].sum() / 1e6:,.1f}M)  "
              f"zero gamma {f'{zg:,.0f}' if zg else '-'}  call wall {cw}  put wall {pw}")
    lv = m.by_level(bucket=args.bucket)
    print(f"top {args.top} levels by |GEX| ({args.bucket:g}-pt buckets, {m.ref_future} terms):")
    for L, (c, p) in sorted(lv.items(), key=lambda kv: -abs(kv[1][0] + kv[1][1]))[:args.top]:
        print(f"  {L:>8.0f}  net ${(c + p) / 1e6:>8.1f}M   calls ${c / 1e6:>7.1f}M   puts ${p / 1e6:>7.1f}M")


if __name__ == "__main__":
    main()
