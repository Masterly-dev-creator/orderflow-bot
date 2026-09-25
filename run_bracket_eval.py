"""Replay every calibration session through run_backfill.py with paper
brackets (tick-level SL/TP), then aggregate the trades. Uses the cached MBO /
options files from run_calibration.py, so it is free apart from ~$0.0002 of
ohlcv-1m per session for the ATR seed.

  python run_bracket_eval.py              # replay missing sessions, then aggregate
  python run_bracket_eval.py --aggregate  # aggregate only
Extra args after -- are passed to run_backfill.py (e.g. -- --stop-atr 2).
"""
import argparse
import csv
import glob
import os
import random
import statistics as st
import subprocess
import sys

from run_calibration import CONTRACT, OUT_DIR, SESSIONS, WINDOW


def aggregate(prefix: str) -> None:
    trades = {}
    for f in sorted(glob.glob(os.path.join(OUT_DIR, f"{prefix}_*_trades.csv"))):
        with open(f, newline="") as fh:
            trades[os.path.basename(f)[len(prefix) + 1:len(prefix) + 11]] = list(csv.DictReader(fh))
    allt = [t for ts in trades.values() for t in ts]
    if not allt:
        print("no trades found")
        return

    def line(ts, label):
        if not ts:
            return f"{label:<14} -"
        r = [float(t["r_multiple"]) for t in ts]
        pnl = sum(float(t["pnl_usd"]) for t in ts)
        ex = {k: sum(t["reason"] == k for t in ts) for k in ("target", "stop", "flatten")}
        return (f"{label:<14} {len(ts):>4} trades  win {100 * sum(x > 0 for x in r) / len(r):3.0f}%  "
                f"avg {st.mean(r):+.3f}R  net ${pnl:>+9,.0f}  "
                f"TP/SL/flat {ex['target']}/{ex['stop']}/{ex['flatten']}")

    print(f"\n{len(trades)} sessions")
    print(line(allt, "ALL"))
    print(line([t for t in allt if "short gamma" in t["tag"]], "short gamma"))
    print(line([t for t in allt if "long gamma" in t["tag"]], "long gamma"))
    print(line([t for t in allt if int(t["direction"]) > 0], "longs"))
    print(line([t for t in allt if int(t["direction"]) < 0], "shorts"))
    random.seed(3)
    keys = [k for k, v in trades.items() if v]
    boots = []
    for _ in range(5000):
        smp = [float(t["r_multiple"]) for k in random.choices(keys, k=len(keys)) for t in trades[k]]
        boots.append(st.mean(smp))
    boots.sort()
    print(f"avg R session-bootstrap 95% CI [{boots[125]:+.3f}, {boots[-126]:+.3f}]")
    print("per session:")
    for k, ts in trades.items():
        print("  " + line(ts, k))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--aggregate", action="store_true")
    ap.add_argument("--prefix", default="bt", help="output name prefix (use a new one per parameter set)")
    args, extra = ap.parse_known_args()
    extra = [a for a in extra if a != "--"]
    if not args.aggregate:
        for day, opt_day in SESSIONS:
            out = os.path.join(OUT_DIR, f"{args.prefix}_{day}.csv")
            if os.path.exists(out.replace(".csv", "_trades.csv")):
                continue
            print(f"{day}: replaying", flush=True)
            with open(out.replace(".csv", ".log"), "w") as f:
                r = subprocess.run([sys.executable, "run_backfill.py", "--symbol", "MNQ", "--contract", CONTRACT,
                                    "--start", f"{day}T{WINDOW[0]}", "--end", f"{day}T{WINDOW[1]}",
                                    "--options-day", opt_day, "--out", out] + extra,
                                   stdout=f, stderr=subprocess.STDOUT)
            if r.returncode != 0:
                print(f"{day}: FAILED, see log")
    aggregate(args.prefix)


if __name__ == "__main__":
    main()
