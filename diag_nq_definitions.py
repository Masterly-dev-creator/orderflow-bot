"""
Phase 2b diagnostic #2: inspect the real NQ / MNQ option chain definitions.

BILLED pull, but tiny: ~$0.0054 total per the metadata.get_cost check in
diag_nq_options.py (NQ.OPT $0.0037 + MNQ.OPT $0.0017, definition schema, 1 day).
Weekly/EOM families add ~$0.052 (NQ $0.0366 + MNQ $0.0157); each pull prints
its metadata.get_cost estimate before downloading.

Goals (all to be confirmed from output, nothing assumed):
  - Are the 'UD:' instruments spreads/strategies, and how do we filter them out?
  - Which expiration dates exist? Only quarterlies, or weeklies too?
  - Real strike spacing per expiration
  - Contract multiplier fields (for NQ vs MNQ comparison)
"""
import databento as db
import pandas as pd

DATASET = "GLBX.MDP3"
START = "2025-11-21"
END = "2025-11-22"

# Weekly / end-of-month families, confirmed to resolve via symbology.resolve
# (free) for START. Q1A..Q5D = NQ Mon-Thu weeklies (week 1-5, day A-D),
# QN1..QN5 = NQ Friday weeklies, QNE = NQ EOM. D*/MQ*/MQE are the MNQ equivalents.
NQ_WEEKLY = ([f"Q{w}{d}.OPT" for d in "ABCD" for w in range(1, 6)]
             + [f"QN{w}.OPT" for w in range(1, 6)] + ["QNE.OPT"])
MNQ_WEEKLY = ([f"D{w}{d}.OPT" for d in "ABCD" for w in range(1, 6)]
              + [f"MQ{w}.OPT" for w in range(1, 6)] + ["MQE.OPT"])

# label -> list of parent symbols pulled in one request
PARENTS = {
    "NQ.OPT": ["NQ.OPT"],
    "MNQ.OPT": ["MNQ.OPT"],
    "NQ_WEEKLY": NQ_WEEKLY,
    "MNQ_WEEKLY": MNQ_WEEKLY,
}

client = db.Historical()  # reads DATABENTO_API_KEY from environment


def print_counts(df, col, top=20):
    if col in df.columns:
        print(f"\n{col} counts:")
        print(df[col].astype(str).value_counts().head(top).to_string())
    else:
        print(f"\n{col}: (column not present)")


for parent, symbols in PARENTS.items():
    print(f"\n{'=' * 70}\n{parent}\n{'=' * 70}")

    req = dict(dataset=DATASET, schema="definition", stype_in="parent",
               symbols=symbols, start=START, end=END)
    print(f"estimated cost: ${client.metadata.get_cost(**req):.4f}")

    data = client.timeseries.get_range(**req)
    df = data.to_df()
    print("raw records:", len(df))
    print("columns:", list(df.columns))

    # A day can contain several definition records per instrument; keep the latest
    df = df.drop_duplicates(subset="instrument_id", keep="last")
    print("unique instruments:", len(df))

    csv_name = f"defs_{parent.replace('.', '_')}_{START}.csv"
    df.to_csv(csv_name)
    print("saved:", csv_name)

    for col in ("instrument_class", "user_defined_instrument",
                "security_type", "asset", "underlying"):
        print_counts(df, col)

    cls = df["instrument_class"].astype(str)
    outr = df[cls.isin(["C", "P"])].copy()
    print(f"\noutright options (instrument_class C or P): {len(outr)}")
    if outr.empty:
        print("  WARNING: filter matched nothing -- check instrument_class counts above")
        continue

    print("\nsample outright raw_symbols:")
    print(outr["raw_symbol"].head(10).to_string())

    print("\ncontract-size / tick fields on outrights (unique values):")
    for col in ("unit_of_measure_qty", "contract_multiplier",
                "min_price_increment", "display_factor"):
        if col in outr.columns:
            vals = outr[col].astype(str).unique()[:5]
            print(f"  {col}: {list(vals)}")

    outr["exp_date"] = pd.to_datetime(outr["expiration"]).dt.date
    # product root, e.g. "Q3A" from "Q3AX5 C21000" (strip the 2-char month/year code)
    outr["product"] = outr["raw_symbol"].astype(str).str.split(" ").str[0].str[:-2]
    print("\nper expiration:")
    print(f"  {'expiry':<12}{'day':<5}{'product':<9}{'calls':>6}{'puts':>6}{'min_k':>10}"
          f"{'max_k':>10}{'spacing':>9}  underlying")
    for (exp, prod), g in sorted(outr.groupby(["exp_date", "product"])):
        g_cls = g["instrument_class"].astype(str)
        n_c = (g_cls == "C").sum()
        n_p = (g_cls == "P").sum()
        ks = sorted(g["strike_price"].unique())
        diffs = pd.Series(ks).diff().dropna()
        spacing = diffs.mode().iloc[0] if not diffs.empty else float("nan")
        und = ",".join(sorted(g["underlying"].astype(str).unique()))[:40]
        print(f"  {str(exp):<12}{exp.strftime('%a'):<5}{prod:<9}{n_c:>6}{n_p:>6}{ks[0]:>10.0f}"
              f"{ks[-1]:>10.0f}{spacing:>9.2f}  {und}")

print("\nDone.")