"""Recompute the GEX columns of a run_backfill.py CSV from its bar closes --
free (no MBO download), using cached options .dbn files.

  python regex_csv.py --csv mnq_gex.csv --options-day 2025-11-21 [--symbol MNQZ5]

Then prints how bar range / delta behave in long vs short gamma regimes.
"""
import argparse
import csv
from datetime import datetime

from orderflow.adapters import options_backfill
from orderflow.core import NS
from orderflow.gex import GexTracker
from orderflow.options import OptionsEngine

GEX_COLS = ["gex_total", "gex_near", "gex_regime", "gex_zero_gamma",
            "gex_call_wall", "gex_put_wall"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--options-day", required=True)
    ap.add_argument("--symbol", default="MNQZ5")
    ap.add_argument("--bar-seconds", type=int, default=60)
    ap.add_argument("--options-cache", default=".")
    args = ap.parse_args()

    with open(args.csv, newline="") as f:
        rows = list(csv.DictReader(f))
    eng = OptionsEngine()
    options_backfill(eng, args.options_day, cache_dir=args.options_cache,
                     schemas=("definition", "statistics"))
    tr = GexTracker(eng, args.symbol)
    for r in rows:
        ts = int(datetime.fromisoformat(r["bar_start_utc"]).timestamp() * NS) + args.bar_seconds * NS
        c = tr.update(ts, float(r["close"]))
        vals = [None] * 6 if c is None else [c.total_gex, c.near_gex, c.regime,
                                              c.zero_gamma, c.call_wall, c.put_wall]
        r.update(zip(GEX_COLS, vals))
    fields = list(rows[0].keys())
    with open(args.csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"rewrote {len(rows)} rows of {args.csv} ({tr.builds} model build)")

    print(f"\n{'regime':<8}{'bars':>6}{'avg range':>11}{'avg |delta|':>13}{'avg vol':>10}")
    for reg in ("short", "long"):
        rs = [r for r in rows if r["gex_regime"] == reg]
        if rs:
            rng = sum(float(r["high"]) - float(r["low"]) for r in rs) / len(rs)
            dl = sum(abs(int(r["delta"])) for r in rs) / len(rs)
            vol = sum(int(r["volume"]) for r in rs) / len(rs)
            print(f"{reg:<8}{len(rs):>6}{rng:>11.2f}{dl:>13.0f}{vol:>10.0f}")
    flips = [(a, b) for a, b in zip(rows, rows[1:]) if a["gex_regime"] != b["gex_regime"]]
    for a, b in flips:
        print(f"regime change at {b['bar_start_utc']}: {a['gex_regime']} -> {b['gex_regime']}, "
              f"close {b['close']}, zero gamma {float(b['gex_zero_gamma']):.0f}")
    walls = sorted({(r["gex_call_wall"], r["gex_put_wall"]) for r in rows})
    print("call/put walls seen:", walls)


if __name__ == "__main__":
    main()
