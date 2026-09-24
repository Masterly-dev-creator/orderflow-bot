"""Screen candidate sessions by GEX regime using options data only, before
paying for MBO. For each (session, options day = previous trading day):
builds a GexModel from the options day's definitions + statistics and
evaluates total GEX at the settlement forward at 08:30 CT of the session.

  python screen_gex_days.py --cost     # free cost estimate only
  python screen_gex_days.py            # BILLED ~$0.10-0.30 per uncached options day

Overnight moves are unknown here (no futures data), so this is a screen:
the real per-bar regime comes from run_backfill.py.
"""
import argparse
from datetime import date, datetime, time, timedelta

from orderflow.options import OPTION_PARENT_GROUPS

CANDIDATES = [   # (session, options day)
    ("2025-10-13", "2025-10-10"), ("2025-10-14", "2025-10-13"), ("2025-10-15", "2025-10-14"),
    ("2025-10-16", "2025-10-15"), ("2025-10-17", "2025-10-16"),
    ("2025-11-04", "2025-11-03"), ("2025-11-05", "2025-11-04"), ("2025-11-06", "2025-11-05"),
    ("2025-11-07", "2025-11-06"),
    ("2025-11-13", "2025-11-12"), ("2025-11-14", "2025-11-13"),
    ("2025-11-17", "2025-11-14"), ("2025-11-18", "2025-11-17"), ("2025-11-19", "2025-11-18"),
    ("2025-11-20", "2025-11-19"), ("2025-11-21", "2025-11-20"),
]


def cost() -> None:
    import os

    import databento as db
    c = db.Historical()
    opt = mbo = 0.0
    for sess, od in CANDIDATES:
        end = (date.fromisoformat(od) + timedelta(days=1)).isoformat()
        o = sum(c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                    symbols=syms, start=od, end=end)
                for label, syms in OPTION_PARENT_GROUPS.items()
                for s in ("definition", "statistics")
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{od}.dbn"))
        m = c.metadata.get_cost(dataset="GLBX.MDP3", schema="mbo", symbols=["MNQZ5"],
                                start=f"{sess}T14:30", end=f"{sess}T16:30")
        opt += o
        mbo += m
        print(f"{sess}  options {od} ${o:.3f}   mbo ${m:.3f}")
    print(f"screen (options, uncached) ${opt:.2f};  MBO if ALL sessions pulled ${mbo:.2f}")


def screen() -> None:
    from orderflow.adapters import options_backfill
    from orderflow.core import CT
    from orderflow.gex import GexModel
    from orderflow.options import OptionsEngine
    print(f"{'session':<12}{'opt day':<12}{'F (NQZ5)':>10}{'GEX $M':>10}{'<=7d $M':>10}"
          f"{'flip':>9}{'F-flip':>8}  regime")
    for sess, od in CANDIDATES:
        eng = OptionsEngine()
        options_backfill(eng, od, schemas=("definition", "statistics"))
        now = int(datetime.combine(date.fromisoformat(sess), time(8, 30), tzinfo=CT).timestamp() * 1e9)
        try:
            m = GexModel(eng, now, ref_future="NQZ5")
        except (ValueError, KeyError) as e:
            print(f"{sess:<12}{od:<12} model failed: {e}")
            continue
        g = m.gex(now_ns=now).sum()
        g7 = m.gex(now_ns=now, max_dte=7).sum()
        zg = m.zero_gamma(now_ns=now)
        print(f"{sess:<12}{od:<12}{m.ref_forward:>10.2f}{g / 1e6:>+10.0f}{g7 / 1e6:>+10.0f}"
              f"{(zg or 0):>9.0f}{(m.ref_forward - zg) if zg else 0:>+8.0f}  "
              f"{'SHORT' if g < 0 else 'long'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    a = ap.parse_args()
    cost() if a.cost else screen()
