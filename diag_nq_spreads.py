"""
Phase 2b diagnostic #4: how should spread / strategy trades count toward flow?

Question: when a spread trades, does CME also print its legs as trades on the
outright options? If yes, decomposing spreads ourselves would double count.

Test: CME cleared volume for REF_DATE (from the statistics schema, published
the next day with ts_ref = REF_DATE) vs
  (a) outright trades only
  (b) outright trades + spread trades decomposed into legs
The hypothesis whose total and per-instrument numbers fit cleared volume wins.

BILLED, cached to .dbn (re-runs are free), ~$0.20 per metadata.get_cost:
  definition for REF_DATE and START (full per-leg records, not deduplicated)
  tbbo for REF_DATE
statistics for START (holds REF_DATE cleared volume) is reused from
diag_nq_flow.py's cache.
"""
import os

import databento as db
import pandas as pd

DATASET = "GLBX.MDP3"
REF_DATE = "2025-11-20"   # day whose trades we compare with cleared volume
START = "2025-11-21"      # statistics for this day carry REF_DATE cleared volume

NQ_WEEKLY = ([f"Q{w}{d}.OPT" for d in "ABCD" for w in range(1, 6)]
             + [f"QN{w}.OPT" for w in range(1, 6)] + ["QNE.OPT"])
MNQ_WEEKLY = ([f"D{w}{d}.OPT" for d in "ABCD" for w in range(1, 6)]
              + [f"MQ{w}.OPT" for w in range(1, 6)] + ["MQE.OPT"])
PARENTS = {
    "NQ.OPT": ["NQ.OPT"],
    "MNQ.OPT": ["MNQ.OPT"],
    "NQ_WEEKLY": NQ_WEEKLY,
    "MNQ_WEEKLY": MNQ_WEEKLY,
}
CLEARED_VOLUME = int(db.StatType.CLEARED_VOLUME)

client = db.Historical()  # reads DATABENTO_API_KEY from environment


def next_day(d):
    return (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")


def fetch(label, symbols, schema, day):
    path = f"{schema}_{label.replace('.', '_')}_{day}.dbn"
    if not os.path.exists(path):
        req = dict(dataset=DATASET, schema=schema, stype_in="parent",
                   symbols=symbols, start=day, end=next_day(day))
        print(f"  {label} {schema} {day}: estimated cost ${client.metadata.get_cost(**req):.4f}")
        client.timeseries.get_range(**req, path=path)
    else:
        print(f"  {label} {schema} {day}: cached")
    df = db.DBNStore.from_file(path).to_df().reset_index()
    df["group"] = label
    return df


print("loading data")
defs_raw, trades, stats = [], [], []
for label, symbols in PARENTS.items():
    for day in (REF_DATE, START):
        defs_raw.append(fetch(label, symbols, "definition", day))
    trades.append(fetch(label, symbols, "tbbo", REF_DATE))
    stats.append(fetch(label, symbols, "statistics", START))
defs_raw = pd.concat(defs_raw, ignore_index=True)
trades = pd.concat(trades, ignore_index=True)
stats = pd.concat(stats, ignore_index=True)

# ---------------------------------------------------------------- instruments
cls = defs_raw["instrument_class"].astype(str)
outr = (defs_raw[cls.isin(["C", "P"])]
        .drop_duplicates("instrument_id", keep="last")
        [["instrument_id", "raw_symbol", "instrument_class", "strike_price",
          "expiration", "underlying", "unit_of_measure_qty"]])
outr_ids = set(outr["instrument_id"])

# one row per (spread, leg); a spread's definition is re-sent, so dedupe on both
legs = defs_raw[~cls.isin(["C", "P"]) & (defs_raw["leg_count"] > 0)].copy()
legs = legs.drop_duplicates(["instrument_id", "leg_index"], keep="last")
legs["leg_ratio"] = (legs["leg_ratio_qty_numerator"]
                     / legs["leg_ratio_qty_denominator"].replace(0, 1))
legs["leg_sign"] = legs["leg_side"].astype(str).map({"B": 1, "A": -1})
legs["leg_is_option"] = legs["leg_instrument_id"].isin(outr_ids)
legs = legs[["instrument_id", "raw_symbol", "leg_count", "leg_index",
             "leg_instrument_id", "leg_raw_symbol", "leg_instrument_class",
             "leg_side", "leg_sign", "leg_ratio", "leg_is_option"]]
legs.to_csv(f"spread_legs_{REF_DATE}_{START}.csv", index=False)
n_spreads = legs["instrument_id"].nunique()
print(f"\nspread instruments with leg data: {n_spreads:,}  (legs: {len(legs):,})")
print("legs per spread:")
print(legs.groupby("instrument_id").size().value_counts().sort_index().to_string())
print("leg instrument_class counts:")
print(legs["leg_instrument_class"].astype(str).value_counts().to_string())
print("leg_side counts:", legs["leg_side"].astype(str).value_counts().to_dict())
print("leg ratios:", sorted(legs["leg_ratio"].unique())[:10])
print("\nsample spreads:")
for sid in legs["instrument_id"].drop_duplicates().head(6):
    g = legs[legs["instrument_id"] == sid]
    print(f"  {g['raw_symbol'].iloc[0]}")
    for _, r in g.iterrows():
        print(f"      leg {r.leg_index}: {r.leg_side} {r.leg_ratio:g} x {r.leg_raw_symbol}"
              f"  ({r.leg_instrument_class})")

# ---------------------------------------------------------------- trades
is_outr = trades["instrument_id"].isin(outr_ids)
spread_tr = trades[~is_outr]
outr_tr = trades[is_outr]
known = spread_tr["instrument_id"].isin(set(legs["instrument_id"]))
print(f"\n{REF_DATE} trades: outright {outr_tr['size'].sum():,} contracts, "
      f"spread {spread_tr['size'].sum():,} contracts "
      f"({(~known).sum():,} spread trades with no leg definition)")
print("outright trade side counts:", outr_tr["side"].astype(str).value_counts().to_dict())

# spread trade -> signed leg quantities on option legs
tside = spread_tr["side"].astype(str).map({"B": 1, "A": -1}).fillna(0)
st = spread_tr.assign(tsign=tside)[["instrument_id", "size", "tsign", "ts_event"]]
exp = st.merge(legs, on="instrument_id", how="inner")
exp["leg_qty"] = exp["size"] * exp["leg_ratio"]
exp["signed_qty"] = exp["leg_qty"] * exp["leg_sign"] * exp["tsign"]
exp_opt = exp[exp["leg_is_option"]]
print(f"decomposed legs: {exp['leg_qty'].sum():,.0f} contracts "
      f"({exp_opt['leg_qty'].sum():,.0f} on option legs, "
      f"{exp.loc[~exp['leg_is_option'], 'leg_qty'].sum():,.0f} on futures/other legs)")

# ---------------------------------------------------------------- cleared volume test
cv = stats[(stats["stat_type"].astype(int) == CLEARED_VOLUME)].copy()
cv["ref"] = pd.to_datetime(cv["ts_ref"]).dt.strftime("%Y-%m-%d")
print(f"\ncleared-volume ts_ref dates: {cv['ref'].value_counts().to_dict()}")
cv = cv[cv["ref"] == REF_DATE].sort_values("ts_recv").drop_duplicates("instrument_id", keep="last")
cv = cv[cv["instrument_id"].isin(outr_ids)].set_index("instrument_id")["quantity"]

a = outr_tr.groupby("instrument_id")["size"].sum()
legq = exp_opt.groupby("leg_instrument_id")["leg_qty"].sum()
ids = cv.index.union(a.index).union(legq.index)
cmp = pd.DataFrame({"cleared": cv, "outright": a, "legs": legq}).reindex(ids).fillna(0)
cmp["a"] = cmp["outright"]
cmp["b"] = cmp["outright"] + cmp["legs"]

print(f"\n{'=' * 70}\nCLEARED VOLUME TEST ({REF_DATE}, option outrights)\n{'=' * 70}")
tot = cmp["cleared"].sum()
print(f"  cleared volume              {tot:>12,.0f}")
for h, name in (("a", "(a) outright trades only"), ("b", "(b) outright + decomposed legs")):
    s = cmp[h].sum()
    act = cmp[(cmp["cleared"] > 0) | (cmp[h] > 0)]
    over = (act[h] > act["cleared"]).sum()
    exact = (act[h] == act["cleared"]).sum()
    print(f"  {name:<28}{s:>12,.0f}  ({100 * s / tot:5.1f}% of cleared)  "
          f"instruments exact={exact:,} over-cleared={over:,} of {len(act):,} active")

# instruments that only traded via spreads: do they have cleared volume?
only_leg = cmp[(cmp["outright"] == 0) & (cmp["legs"] > 0)]
print(f"\ninstruments traded ONLY as spread legs: {len(only_leg):,}; "
      f"of those with cleared volume > 0: {(only_leg['cleared'] > 0).sum():,}")
print("  cleared vs leg qty on those (first 10):")
print(only_leg.head(10)[["cleared", "legs"]].to_string().replace("\n", "\n    "))

gap = cmp["cleared"] - cmp["outright"]
print("\nper-instrument gap (cleared - outright) vs decomposed leg qty:")
m = cmp[(gap != 0) | (cmp["legs"] > 0)]
print(f"  instruments: {len(m):,}; gap == legs exactly: {((gap == cmp['legs'])[m.index]).sum():,}")
print(f"  correlation(gap, legs): {gap[m.index].corr(cmp.loc[m.index, 'legs']):.3f}")

# ---------------------------------------------------------------- signed flow impact
print(f"\n{'=' * 70}\nSIGNED FLOW, {REF_DATE} (buy aggressor +, sell aggressor -)\n{'=' * 70}")
o_sign = outr_tr["side"].astype(str).map({"B": 1, "A": -1}).fillna(0) * outr_tr["size"]
o = pd.DataFrame({"instrument_id": outr_tr["instrument_id"], "q": o_sign})
o = o.merge(outr, on="instrument_id")
lg = exp_opt.rename(columns={"leg_instrument_id": "iid"})[["iid", "signed_qty"]]
lg = lg.merge(outr, left_on="iid", right_on="instrument_id")
for name, df, col in (("outright", o, "q"), ("spread legs", lg, "signed_qty")):
    c = df[df["instrument_class"].astype(str) == "C"][col].sum()
    p = df[df["instrument_class"].astype(str) == "P"][col].sum()
    print(f"  {name:<12} net calls {c:>+10,.0f}   net puts {p:>+10,.0f}")

print("\nDone.")
