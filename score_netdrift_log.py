"""Score hand-recorded Net Drift readings (e.g. from a QuantData trial) against
what NQ did next -- the same rule as research_netdrift_sep2026.py:
  signal = sign(net drift) at the recorded time ("which side is in control")
  hit    = NQ (MT5 US100.cash, free) moved that way over the next 60 minutes

Log file: calibration/netdrift_log.csv (created with a header if missing),
one row per reading, recorded at FIXED times (e.g. 09:00, 10:00, 11:00,
12:00, 13:00 CT) -- not only when it looks interesting:

  date,time_ct,drift_musd,underlying,note
  2026-09-29,09:00,-3.2,QQQ,
  2026-09-29,10:00,+1.5,QQQ,

drift_musd = net call premium minus net put premium in $ millions
(+ = calls in control). The MT5 terminal must be open.

  py score_netdrift_log.py
"""
import csv
import os
import random
import statistics as st
from datetime import date, datetime

LOG = "calibration/netdrift_log.csv"
MT5_PATH = r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe"


def main() -> None:
    if not os.path.exists(LOG):
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "w", newline="") as f:
            csv.writer(f).writerow(["date", "time_ct", "drift_musd", "underlying", "note"])
        print(f"created {LOG} -- add one row per reading, then run this again")
        return
    rows = list(csv.DictReader(open(LOG, newline="")))
    if not rows:
        print(f"{LOG} has no readings yet")
        return

    import MetaTrader5 as mt5  # noqa: N813
    from orderflow.mt5_feed import MT5Bars
    from orderflow.core import CT, NS
    if not mt5.initialize(path=MT5_PATH):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    feed = MT5Bars(mt5, "US100.cash")
    by_day, pending, cache = {}, 0, {}
    print(f"{'date':<11} {'time':<6} {'drift $M':>9} {'NQ next 60m':>12}  result")
    for r in rows:
        try:
            d = date.fromisoformat(r["date"].strip())
            hm = r["time_ct"].strip()
            drift = float(r["drift_musd"])
        except (ValueError, KeyError):
            print(f"  skipped bad row: {r}")
            continue
        if drift == 0:
            continue
        bars = cache.setdefault(d, {datetime.fromtimestamp(b[0] / NS, CT).strftime("%H:%M"): b
                                    for b in feed.m1(d, "08:30", "16:00")})
        h, m = map(int, hm.split(":"))
        start = f"{h:02d}:{m - 1:02d}" if m else f"{h - 1:02d}:59"         # bar closing at hm
        end = f"{h + 1:02d}:{m - 1:02d}" if m else f"{h:02d}:59"           # bar closing 60 min later
        if start not in bars or end not in bars:
            print(f"{d}  {hm:<6} {drift:>+9.1f} {'':>12}  pending (no price yet)")
            pending += 1
            continue
        move = (bars[end][4] - bars[start][4]) * (1 if drift > 0 else -1)
        by_day.setdefault(d, []).append(move)
        print(f"{d}  {hm:<6} {drift:>+9.1f} {move:>+11.1f}p  {'HIT' if move > 0 else 'miss'}")
    mt5.shutdown()

    allm = [x for v in by_day.values() for x in v]
    if not allm:
        print("nothing scored yet")
        return
    hits = [1.0 if x > 0 else 0.0 for x in allm]
    random.seed(7)
    keys = list(by_day)
    boots = sorted(st.mean([1.0 if x > 0 else 0.0 for k in random.choices(keys, k=len(keys)) for x in by_day[k]])
                   for _ in range(4000)) if len(keys) > 1 else [st.mean(hits)] * 4000
    print(f"\n{len(allm)} readings on {len(keys)} days ({pending} pending): hit rate {100 * st.mean(hits):.0f}%  "
          f"95% CI [{100 * boots[100]:.0f}, {100 * boots[-101]:.0f}]  avg move {st.mean(allm):+.1f} pts in the drift's direction")
    if len(allm) < 50:
        print("too few readings to judge yet (aim for 50+)")
    else:
        print("VERDICT:", "worth a deeper look" if boots[100] > 0.5 else "no edge - drop it")


if __name__ == "__main__":
    main()
