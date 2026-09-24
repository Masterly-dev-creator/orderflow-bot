"""
Phase 2b diagnostic #1: confirm the parent symbol for NQ / MNQ options on GLBX.MDP3.

Uses ONLY free metadata endpoints (symbology.resolve, metadata.get_cost).
Downloads NO billed data.

The candidate symbols below are GUESSES being tested, not assumptions.
ES.OPT is included as a control because it is the documented example.
"""
import databento as db

DATASET = "GLBX.MDP3"
DATE_START = "2025-11-21"   # known-good day from Phase 2a
DATE_END = "2025-11-22"
CANDIDATES = ["ES.OPT", "NQ.OPT", "MNQ.OPT"]   # ES.OPT = control

client = db.Historical()  # reads DATABENTO_API_KEY from environment


def check_resolve(sym):
    print(f"\n=== symbology.resolve: {sym} ===")
    try:
        resp = client.symbology.resolve(
            dataset=DATASET,
            symbols=[sym],
            stype_in="parent",
            stype_out="instrument_id",
            start_date=DATE_START,
            end_date=DATE_END,
        )
    except Exception as e:
        print("  ERROR:", repr(e))
        return

    # Print the raw structure rather than assuming its shape
    print("  top-level keys:", list(resp.keys()))
    print("  not_found:", resp.get("not_found"))
    print("  partial:  ", resp.get("partial"))
    print("  message:  ", resp.get("message"))

    result = resp.get("result", {}) or {}
    total = sum(len(v) for v in result.values() if isinstance(v, list))
    print(f"  result keys: {len(result)}   total mapping entries: {total}")
    for i, (k, v) in enumerate(result.items()):
        if i >= 5:
            print("    ...")
            break
        sample = v[:3] if isinstance(v, list) else v
        print(f"    {k!r}: {sample}")


def check_cost(sym):
    print(f"--- metadata.get_cost: {sym} ---")
    for schema in ("definition", "statistics"):
        try:
            cost = client.metadata.get_cost(
                dataset=DATASET,
                symbols=[sym],
                stype_in="parent",
                schema=schema,
                start=DATE_START,
                end=DATE_END,
            )
            print(f"  {schema:<11} 1 day: ${cost:.4f}")
        except Exception as e:
            print(f"  {schema:<11} ERROR: {e!r}")


if __name__ == "__main__":
    for sym in CANDIDATES:
        check_resolve(sym)
        check_cost(sym)
    print("\nDone. No billed data was downloaded.")