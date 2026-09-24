"""Does the GEX regime carry information beyond time of day? Reads the
calibration/cal_*.csv files written by run_calibration.py. Free.

  python analyze_gex_calibration.py --dir calibration

1. Volatility: bar range / (mean range at that minute-of-window across all
   sessions), so the open's natural volatility does not masquerade as a
   short-gamma effect. Compared by regime, pooled and per session.
2. Trigger follow-through: bars with |stack_score| >= threshold (the
   standalone trigger rule in run_backfill.py), forward return over the
   next N bars in the trigger's direction, by regime. Theory: short gamma
   -> continuation, long gamma -> mean reversion.
3. Distance to the zero-gamma level: range ratio by |close - flip| bucket.
Small samples: counts are printed next to every number -- read them.
"""
import argparse
import glob
import os
import statistics as st

THRESH = 3
HORIZONS = (5, 15)


def load(path):
    import csv
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        if not r.get("gex_regime"):
            continue
        out.append(dict(
            session=os.path.basename(path)[4:14], i=r["bar_start_utc"][11:16],   # HH:MM UTC
            close=float(r["close"]), rng=float(r["high"]) - float(r["low"]),
            delta=int(r["delta"]), score=int(r["stack_score"]),
            regime=r["gex_regime"], gex=float(r["gex_total"]),
            flip=float(r["gex_zero_gamma"]) if r["gex_zero_gamma"] else None))
    return out


def fmt(xs):
    return f"{st.mean(xs):+7.2f} (n={len(xs)})" if xs else "     -  (n=0)"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="calibration")
    args = ap.parse_args()
    files = sorted(glob.glob(os.path.join(args.dir, "cal_*.csv")))
    sessions = {os.path.basename(f)[4:14]: load(f) for f in files}
    bars = [b for bs in sessions.values() for b in bs]
    if not bars:
        print("no calibration CSVs found")
        return
    print(f"{len(sessions)} sessions, {len(bars)} bars "
          f"({sum(b['regime'] == 'short' for b in bars)} short gamma, "
          f"{sum(b['regime'] == 'long' for b in bars)} long)")

    # ------------------------------------------------ 1. time-of-day adjusted range
    by_min: dict[str, list[float]] = {}
    for b in bars:
        by_min.setdefault(b["i"], []).append(b["rng"])
    tod = {i: st.mean(v) for i, v in by_min.items()}
    for b in bars:
        b["rr"] = b["rng"] / tod[b["i"]] if tod[b["i"]] else 1.0

    print("\n1) bar range / time-of-day mean  (1.00 = normal for that minute)")
    for reg in ("short", "long"):
        xs = [b["rr"] for b in bars if b["regime"] == reg]
        print(f"   {reg:<6} {st.mean(xs):.2f}  (n={len(xs)})" if xs else f"   {reg:<6} -")
    print("   per session (short / long, n):")
    agree = total = 0
    for s, bs in sessions.items():
        sh = [b["rr"] for b in bs if b["regime"] == "short"]
        lo = [b["rr"] for b in bs if b["regime"] == "long"]
        a = f"{st.mean(sh):.2f}" if sh else "  - "
        c = f"{st.mean(lo):.2f}" if lo else "  - "
        gex = st.mean(b["gex"] for b in bs) / 1e6
        print(f"     {s}  {a} / {c}   ({len(sh)}/{len(lo)})   mean GEX ${gex:+,.0f}M")
        if sh and lo:
            total += 1
            agree += st.mean(sh) > st.mean(lo)
    print(f"   sessions with both regimes where short > long: {agree}/{total}")
    print("   session-level: mean range ratio vs mean GEX (all bars of a session in one regime")
    print("   still count here -- this is the cross-session comparison)")
    pairs = sorted((st.mean(b["gex"] for b in bs), st.mean(b["rr"] for b in bs), s)
                   for s, bs in sessions.items())
    for g, rr, s in pairs:
        print(f"     {s}  GEX ${g / 1e6:+8,.0f}M   range ratio {rr:.2f}")
    if len(pairs) >= 3:
        gs, rs = [p[0] for p in pairs], [p[1] for p in pairs]
        mg, mr = st.mean(gs), st.mean(rs)
        cov = sum((g - mg) * (r - mr) for g, r in zip(gs, rs))
        den = (sum((g - mg) ** 2 for g in gs) * sum((r - mr) ** 2 for r in rs)) ** 0.5
        print(f"   correlation(session GEX, range ratio) = {cov / den:+.2f}  (n={len(pairs)} sessions)")

    # ------------------------------------------------ 2. trigger follow-through
    print(f"\n2) |stack_score| >= {THRESH} triggers: forward points in trigger direction")
    for h in HORIZONS:
        print(f"   next {h} bars:")
        for reg in ("short", "long"):
            fw = []
            for s, bs in sessions.items():
                for k, b in enumerate(bs):
                    if abs(b["score"]) >= THRESH and b["regime"] == reg and k + h < len(bs):
                        d = 1 if b["score"] > 0 else -1
                        fw.append(d * (bs[k + h]["close"] - b["close"]))
            hit = f"{100 * sum(x > 0 for x in fw) / len(fw):.0f}% positive" if fw else ""
            print(f"     {reg:<6} {fmt(fw)}  {hit}")

    # delta sign as a simpler signal (every bar)
    print("\n   bar delta sign -> next 5 bars, in delta direction (all bars):")
    for reg in ("short", "long"):
        fw = []
        for bs in sessions.values():
            for k, b in enumerate(bs):
                if b["regime"] == reg and b["delta"] != 0 and k + 5 < len(bs):
                    d = 1 if b["delta"] > 0 else -1
                    fw.append(d * (bs[k + 5]["close"] - b["close"]))
        print(f"     {reg:<6} {fmt(fw)}")

    # ------------------------------------------------ 3. distance to flip
    print("\n3) range ratio by |close - zero gamma| (points)")
    edges = [0, 50, 150, 300, 10_000]
    for lo, hi in zip(edges, edges[1:]):
        xs = [b["rr"] for b in bars if b["flip"] is not None
              and lo <= abs(b["close"] - b["flip"]) < hi]
        print(f"   {lo:>4}-{hi:<5} " + (f"{st.mean(xs):.2f}  (n={len(xs)})" if xs else "-"))


if __name__ == "__main__":
    main()
