"""Calibrate RiskModel's open ATR scale per instrument from ohlcv-1m.

Per session: pre-open ATR = mean range of the 14 one-minute bars before the
RTH open; open ATR = mean range of the first 14 bars from the open. The
median of open/pre-open over all sessions is the scale applied to pre-open
bars still in the ATR window once RTH has started (orderflow/risk.py).

  python calibrate_open_scale.py --cost   # free estimate
  python calibrate_open_scale.py          # BILLED once (cached), see --cost

Front month via Databento continuous symbols (<ROOT>.v.0, volume-ranked),
so each day uses the contract that was actually trading.
"""
import argparse
import csv
import os
import statistics as st
from datetime import date, datetime, time, timedelta

from orderflow.core import CT

START, END = date(2025, 9, 15), date(2025, 12, 10)
N = 14
# instrument -> candidate RTH open times (CT) to measure
OPENS = {"MNQ": ["08:30"], "MES": ["08:30"], "MGC": ["07:20", "08:30"], "M6E": ["07:20", "08:30"]}


def days():
    d = START
    while d <= END:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def windows(open_hm: str):
    for d in days():
        o = datetime.combine(d, time.fromisoformat(open_hm), tzinfo=CT)
        yield d, o - timedelta(minutes=N), o, o + timedelta(minutes=N)


def main() -> None:
    import bisect

    import databento as db
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    args = ap.parse_args()
    client = db.Historical()
    os.makedirs("calibration", exist_ok=True)
    for root, opens in OPENS.items():
        # one request per instrument for the whole period (cached)
        req = dict(dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous",
                   symbols=[f"{root}.v.0"], start=START.isoformat(),
                   end=(END + timedelta(days=1)).isoformat())
        if args.cost:
            print(f"{root}: ${client.metadata.get_cost(**req):.4f}")
            continue
        path = f"calibration/ohlcv1m_{root}.v.0_{START}_{END}.dbn"
        if not os.path.exists(path):
            client.timeseries.get_range(**req, path=path)
        recs = sorted(((r.ts_event, (r.high - r.low) / 1e9) for r in db.DBNStore.from_file(path)))
        ts = [t for t, _ in recs]
        for open_hm in opens:
            ratios = []
            rows = []
            for d, a, o, b in windows(open_hm):
                a_ns, o_ns, b_ns = (int(x.timestamp() * 1e9) for x in (a, o, b))
                i, j, k = (bisect.bisect_left(ts, x) for x in (a_ns, o_ns, b_ns))
                pre = [rg for _, rg in recs[i:j]]
                post = [rg for _, rg in recs[j:k]]
                # need most minutes present on both sides (holidays / thin days skipped)
                if len(pre) < N - 2 or len(post) < N - 2 or st.mean(pre) <= 0:
                    continue
                r = st.mean(post) / st.mean(pre)
                ratios.append(r)
                rows.append((d.isoformat(), st.mean(pre), st.mean(post), r))
            with open(f"calibration/open_scale_{root}_{open_hm.replace(':', '')}.csv", "w",
                      newline="") as f:
                w = csv.writer(f)
                w.writerow(["date", "pre_open_atr", "open_atr", "ratio"])
                w.writerows(rows)
            q = st.quantiles(ratios, n=4)
            print(f"{root} open {open_hm} CT: {len(ratios)} sessions  median ratio {st.median(ratios):.2f}"
                  f"  IQR [{q[0]:.2f}, {q[2]:.2f}]  min {min(ratios):.2f}  max {max(ratios):.2f}")


if __name__ == "__main__":
    main()
