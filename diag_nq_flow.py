"""
Phase 2b diagnostic #3: where does NQ / MNQ option volume and open interest sit?

BILLED pull, ~$0.30 total per metadata.get_cost for 2025-11-21:
  tbbo       ~$0.080  (38k trades, each with the BBO just before it)
  statistics ~$0.221  (3M records; we keep only open interest + settlement)
Raw data is cached to .dbn files, so re-running this script is free.

Needs the defs_*.csv files written by diag_nq_definitions.py (same START).

Goals (all to be confirmed from output, nothing assumed):
  - Share of volume: quarterly vs weekly/EOM, NQ vs MNQ
  - Volume by expiry / days-to-expiry and by product
  - Strike concentration on the busiest expiries
  - Does Databento's trade 'side' agree with a price-vs-BBO classification?
  - Open interest by expiry and the top OI strikes (GEX inputs)
"""
import os

import databento as db
import pandas as pd

DATASET = "GLBX.MDP3"
START = "2025-11-21"
END = "2025-11-22"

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

OPEN_INTEREST = int(db.StatType.OPEN_INTEREST)
SETTLEMENT_PRICE = int(db.StatType.SETTLEMENT_PRICE)

client = db.Historical()  # reads DATABENTO_API_KEY from environment


def fetch(label, symbols, schema):
    """Return a DataFrame, downloading only if the .dbn cache is missing."""
    path = f"{schema}_{label.replace('.', '_')}_{START}.dbn"
    if not os.path.exists(path):
        req = dict(dataset=DATASET, schema=schema, stype_in="parent",
                   symbols=symbols, start=START, end=END)
        print(f"  {label} {schema}: estimated cost ${client.metadata.get_cost(**req):.4f}")
        client.timeseries.get_range(**req, path=path)
    else:
        print(f"  {label} {schema}: cached ({path})")
    return db.DBNStore.from_file(path).to_df()


def load_defs(label):
    df = pd.read_csv(f"defs_{label.replace('.', '_')}_{START}.csv")
    df = df[df["instrument_class"].astype(str).isin(["C", "P"])].copy()
    df["exp_date"] = pd.to_datetime(df["expiration"]).dt.date
    df["product"] = df["raw_symbol"].astype(str).str.split(" ").str[0].str[:-2]
    df["mult"] = df["unit_of_measure_qty"].astype(float)
    return df[["instrument_id", "raw_symbol", "instrument_class", "strike_price",
               "exp_date", "product", "underlying", "mult"]]


# ---------------------------------------------------------------- load
print("loading data")
defs, trades, stats = [], [], []
for label, symbols in PARENTS.items():
    d = load_defs(label)
    d["group"] = label
    defs.append(d)
    t = fetch(label, symbols, "tbbo").reset_index()
    t["group"] = label
    trades.append(t)
    s = fetch(label, symbols, "statistics").reset_index()
    s["group"] = label
    stats.append(s)

defs = pd.concat(defs, ignore_index=True).drop_duplicates("instrument_id")
trades = pd.concat(trades, ignore_index=True)
stats = pd.concat(stats, ignore_index=True)

trade_date = pd.Timestamp(START).date()
n_raw = len(trades)
trades = trades.merge(defs.drop(columns="group"), on="instrument_id", how="left")
unmatched = trades["exp_date"].isna()
print(f"\ntrades: {n_raw:,}  (not in outright defs, e.g. spreads: {unmatched.sum():,})")
spread_trades = trades[unmatched]
trades = trades[~unmatched].copy()
trades["dte"] = trades["exp_date"].map(lambda e: (e - trade_date).days)
trades["premium_usd"] = trades["price"] * trades["size"] * trades["mult"]

# ---------------------------------------------------------------- volume share
print(f"\n{'=' * 70}\nVOLUME SHARE (outright trades)\n{'=' * 70}")
tot = trades["size"].sum()
g = trades.groupby("group").agg(trades=("size", "count"), contracts=("size", "sum"),
                                premium_usd=("premium_usd", "sum"))
g["pct_contracts"] = 100 * g["contracts"] / tot
print(g.round(1).to_string())
if len(spread_trades):
    print(f"\nspread/strategy trades (excluded above): {len(spread_trades):,} "
          f"records, {spread_trades['size'].sum():,} contracts")

# ---------------------------------------------------------------- by expiry
print(f"\n{'=' * 70}\nVOLUME BY EXPIRY\n{'=' * 70}")
e = (trades.groupby(["exp_date", "product", "group"])
     .agg(dte=("dte", "first"), trades=("size", "count"), contracts=("size", "sum"),
          premium_usd=("premium_usd", "sum"))
     .reset_index().sort_values(["exp_date", "group"]))
e["pct"] = 100 * e["contracts"] / tot
print(e.round(1).to_string(index=False))

print("\ncontracts by DTE bucket:")
buckets = pd.cut(trades["dte"], [-1, 0, 1, 5, 10, 35, 100, 10_000],
                 labels=["0 (today)", "1", "2-5", "6-10", "11-35", "36-100", "100+"])
b = trades.groupby(buckets, observed=False)["size"].sum()
print((pd.DataFrame({"contracts": b, "pct": (100 * b / tot).round(1)})).to_string())

# ---------------------------------------------------------------- strikes
print(f"\n{'=' * 70}\nSTRIKE CONCENTRATION (top 3 expiries by NQ-equivalent volume)\n{'=' * 70}")
trades["nq_eq"] = trades["size"] * trades["mult"] / 20.0  # MNQ = 1/10 NQ
top_exp = trades.groupby("exp_date")["nq_eq"].sum().nlargest(3).index
for exp in top_exp:
    x = trades[trades["exp_date"] == exp]
    w = x["strike_price"].repeat(x["size"].astype(int))
    q = w.quantile([0.05, 0.25, 0.5, 0.75, 0.95])
    print(f"\n{exp} ({', '.join(sorted(x['product'].unique()))}), "
          f"{x['size'].sum():,} contracts, underlying {', '.join(sorted(x['underlying'].astype(str).unique()))}")
    print("  volume-weighted strike quantiles  5/25/50/75/95%: "
          + " / ".join(f"{v:,.0f}" for v in q))
    k = (x.groupby(["strike_price", "instrument_class"])["size"].sum()
         .unstack(fill_value=0))
    k["total"] = k.sum(axis=1)
    print("  top 10 strikes by contracts:")
    print(k.nlargest(10, "total").to_string().replace("\n", "\n    "))

# ---------------------------------------------------------------- aggressor side
print(f"\n{'=' * 70}\nAGGRESSOR SIDE: Databento 'side' vs price-vs-BBO\n{'=' * 70}")
mid = (trades["bid_px_00"] + trades["ask_px_00"]) / 2
bbo_ok = (trades["bid_px_00"] > 0) & (trades["ask_px_00"] > trades["bid_px_00"])
cls = pd.Series("inside", index=trades.index)
cls[bbo_ok & (trades["price"] >= trades["ask_px_00"])] = "at/above ask"
cls[bbo_ok & (trades["price"] <= trades["bid_px_00"])] = "at/below bid"
cls[bbo_ok & (cls == "inside") & (trades["price"] > mid)] = "inside, above mid"
cls[bbo_ok & (cls == "inside") & (trades["price"] < mid)] = "inside, below mid"
cls[bbo_ok & (cls == "inside") & (trades["price"] == mid)] = "at mid"
cls[~bbo_ok] = "no valid BBO"
print("(Databento: side B = buyer aggressed, A = seller aggressed, N = none)\n")
print(pd.crosstab(cls, trades["side"].astype(str), values=trades["size"],
                  aggfunc="sum", margins=True).fillna(0).astype(int).to_string())

# ---------------------------------------------------------------- open interest
print(f"\n{'=' * 70}\nOPEN INTEREST (statistics schema)\n{'=' * 70}")
print("stat_type counts (all records):")
print(stats["stat_type"].astype(int).value_counts().head(15).to_string())

oi = stats[stats["stat_type"].astype(int) == OPEN_INTEREST]
oi = (oi.sort_values("ts_recv").drop_duplicates("instrument_id", keep="last")
      [["instrument_id", "quantity", "ts_ref"]].rename(columns={"quantity": "oi"}))
oi = oi.merge(defs, on="instrument_id", how="inner")
oi = oi[oi["exp_date"] >= trade_date]
print(f"\ninstruments with OI (unexpired outrights): {len(oi):,}")
if len(oi):
    print("OI reference dates (ts_ref):",
          ", ".join(sorted(pd.to_datetime(oi["ts_ref"]).dt.date.astype(str).unique())[:5]))

    oe = (oi.groupby(["exp_date", "product", "group"])
          .agg(calls=("oi", lambda s: s[oi.loc[s.index, "instrument_class"] == "C"].sum()),
               puts=("oi", lambda s: s[oi.loc[s.index, "instrument_class"] == "P"].sum()),
               total=("oi", "sum"))
          .reset_index().sort_values(["exp_date", "group"]))
    print("\nOI by expiry:")
    print(oe.to_string(index=False))

    print("\ntop 15 strikes by OI (NQ-equivalent, all expiries):")
    oi["oi_nq_eq"] = oi["oi"] * oi["mult"] / 20.0
    # group by underlying root (NQ/MNQ -> same future) so e.g. Dec-19 NQ (on Z5)
    # and QN3 (on H6) are not merged
    oi["und_root"] = oi["underlying"].astype(str).str.replace("^MNQ", "NQ", regex=True)
    top = (oi.groupby(["exp_date", "und_root", "strike_price", "instrument_class"])
           .agg(oi=("oi", "sum"), oi_nq_eq=("oi_nq_eq", "sum"),
                products=("product", lambda s: ",".join(sorted(set(s)))))
           .nlargest(15, "oi_nq_eq"))
    print(top.to_string())

settle = stats[stats["stat_type"].astype(int) == SETTLEMENT_PRICE]
print(f"\nsettlement-price records: {len(settle):,} "
      f"(instruments: {settle['instrument_id'].nunique():,})")

print("\nDone.")
