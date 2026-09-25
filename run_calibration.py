"""Batch run_backfill.py over calibration sessions (MNQ 08:30-10:30 CT, GEX
from the previous trading day's options), one CSV + log per session, then
run the analysis. Cached sessions/options days are never billed again.

  python run_calibration.py            # download what is missing, then analyze
  python run_calibration.py --analyze  # analysis only (free)

BILLED for uncached sessions: 2025-11/12 metadata.get_cost for the 10 sessions
below = $14.44 total (MBO $12.66, options definition+statistics $1.78).
"""
import argparse
import os
import subprocess
import sys

# (session day, options day = previous trading day). Skips Thanksgiving
# 11-27 and the 11-28 half day. MNQZ5 is front month through the 12-11 roll.
SESSIONS = [
    ("2025-11-24", "2025-11-21"),
    ("2025-11-25", "2025-11-24"), ("2025-11-26", "2025-11-25"),
    ("2025-12-01", "2025-11-28"), ("2025-12-02", "2025-12-01"),
    ("2025-12-03", "2025-12-02"), ("2025-12-04", "2025-12-03"),
    ("2025-12-05", "2025-12-04"), ("2025-12-08", "2025-12-05"),
    ("2025-12-09", "2025-12-08"), ("2025-12-10", "2025-12-09"),
    # round 2: short gamma / at the flip per screen_gex_days.py ($13.04 MBO)
    ("2025-10-13", "2025-10-10"), ("2025-10-15", "2025-10-14"),
    ("2025-11-07", "2025-11-06"), ("2025-11-14", "2025-11-13"),
    ("2025-11-18", "2025-11-17"), ("2025-11-19", "2025-11-18"),
    ("2025-11-20", "2025-11-19"), ("2025-11-21", "2025-11-20"),
]
WINDOW = ("14:30", "16:30")      # UTC = 08:30-10:30 CT (CST)
CONTRACT = "MNQZ5"               # front month for every session above
OUT_DIR = "calibration"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--analyze", action="store_true", help="skip downloads, analyze CSVs")
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)

    if not args.analyze:
        for day, opt_day in SESSIONS:
            out = os.path.join(OUT_DIR, f"cal_{day}.csv")
            if os.path.exists(out):
                print(f"{day}: done ({out})")
                continue
            log = os.path.join(OUT_DIR, f"cal_{day}.log")
            print(f"{day}: replaying (options {opt_day}) -> {out}", flush=True)
            with open(log, "w") as f:
                r = subprocess.run(
                    [sys.executable, "run_backfill.py", "--symbol", "MNQ", "--contract", CONTRACT,
                     "--start", f"{day}T{WINDOW[0]}", "--end", f"{day}T{WINDOW[1]}",
                     "--options-day", opt_day, "--out", out],
                    stdout=f, stderr=subprocess.STDOUT)
            if r.returncode != 0:
                print(f"{day}: FAILED (exit {r.returncode}), see {log}")
                if os.path.exists(out):
                    os.remove(out)

    subprocess.run([sys.executable, "analyze_gex_calibration.py", "--dir", OUT_DIR])


if __name__ == "__main__":
    main()
