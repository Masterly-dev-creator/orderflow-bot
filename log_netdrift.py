"""Add one Net Drift reading to calibration/netdrift_log.csv (scored later by
score_netdrift_log.py). Date and time are filled in automatically (Chicago
time, snapped to the nearest fixed reading time 09:00-13:00 if within 10
minutes).

  py log_netdrift.py -3.2              # $-3.2M (puts ahead), QQQ, now
  py log_netdrift.py +1.5 --under SPX  # another underlying
  py log_netdrift.py -0.8 --time 10:00 # a reading you noted earlier
  py log_netdrift.py --show            # print today's readings

The value is QuantData's Net Drift: net call premium minus net put premium,
in $ millions (+ = calls in control, - = puts in control).
"""
import argparse
import csv
import os
from datetime import datetime

from orderflow.core import CT

LOG = "calibration/netdrift_log.csv"
MARKS = ["09:00", "10:00", "11:00", "12:00", "13:00"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("value", nargs="?", type=float, help="net drift in $ millions (+ calls, - puts)")
    ap.add_argument("--under", default="QQQ")
    ap.add_argument("--time", default="", help="HH:MM CT (default: now)")
    ap.add_argument("--note", default="")
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    now = datetime.now(CT)
    if not os.path.exists(LOG):
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "w", newline="") as f:
            csv.writer(f).writerow(["date", "time_ct", "drift_musd", "underlying", "note"])
    if a.value is not None:
        hm = a.time or now.strftime("%H:%M")
        mins = int(hm[:2]) * 60 + int(hm[3:])
        near = min(MARKS, key=lambda m: abs(int(m[:2]) * 60 + int(m[3:]) - mins))
        if abs(int(near[:2]) * 60 + int(near[3:]) - mins) <= 10:
            hm = near
        with open(LOG, "a", newline="") as f:
            csv.writer(f).writerow([now.date().isoformat(), hm, f"{a.value:+.2f}", a.under.upper(), a.note])
        print(f"logged {now.date()} {hm} CT  {a.value:+.2f} $M  {a.under.upper()}")
    today = [r for r in csv.DictReader(open(LOG, newline="")) if r["date"] == now.date().isoformat()]
    if a.show or a.value is not None:
        done = {r["time_ct"] for r in today}
        print(f"today: {len(today)} reading(s); still due: " + (", ".join(m for m in MARKS if m not in done) or "none"))


if __name__ == "__main__":
    main()
