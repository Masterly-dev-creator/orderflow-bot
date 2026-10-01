"""Drysdale's VWAP Wave on EXHAUSTION-CANDLE anchored VWAPs (his Flux Charts toolkit:
"volume exhaustion candlesticks", pivot length 50, volume threshold 125%), on the
S&P 500 (MES) and the Nasdaq-100 (MNQ).

PRE-REGISTERED (2026-10-01, before any result; one rule set, no tuning after):
  exhaustion  a 5-min candle (Globex session, from 17:00 CT) whose high is the
              highest high of the previous 50 candles (buy-side) or whose low is
              the lowest low (sell-side), with volume >= 1.25 x the average volume
              of those 50 candles. Usable only once the candle has CLOSED.
  AVWAP       anchored at the most recent exhaustion candle's open, typical price
              x volume, +/- 1 volume-weighted SD bands; re-anchored at each new
              exhaustion candle; before the first one, the Globex session VWAP
  setups      his four core setups exactly as research_vwap_wave.py (S1
              continuation, S2 fade extremes, S3 return to value, S4 VWAP bounce),
              with the AVWAP and its bands in place of the session VWAP
  rest        identical to research_vwap_wave.py: entries on candles closing
              09:00-11:00 CT, 3 trades a day, flat 14:55, 1 tick + $0.75/side
  PASS        per market: all four setups combined >= 30 trades, avg R > 0,
              session-bootstrap CI lower bound > 0, positive in >= 3 of 4 years

  py research_vwap_wave_exhaustion.py
"""
import math

import research_nso as R
import research_vwap_wave as W
from orderflow.core import NS
from research_adam_profiles import Y25_main_period

MIN = 60 * NS


def exhaustion_avwap(eth):
    """Per 1-min bar (vwap, sd): anchored at the latest CLOSED exhaustion 5-min candle."""
    t0 = eth[0][0]
    c5, cur = [], None
    for j, b in enumerate(eth):
        k = (b[0] - t0) // (5 * MIN)
        if cur is None or cur[0] != k:
            cur = [k, j, b[2], b[3], b[5], j]
            c5.append(cur)
        else:
            cur[2], cur[3], cur[4], cur[5] = max(cur[2], b[2]), min(cur[3], b[3]), cur[4] + b[5], j
    anchor_at = {}                      # 1-min index where the anchor becomes usable -> anchor start index
    for q in range(50, len(c5)):
        prev = c5[q - 50:q]
        hi, lo, vol = c5[q][2], c5[q][3], c5[q][4]
        avg = sum(x[4] for x in prev) / 50
        if vol >= 1.25 * avg and (hi >= max(x[2] for x in prev) or lo <= min(x[3] for x in prev)):
            usable = c5[q][5] + 1       # first 1-min bar after the candle closed
            if usable < len(eth):
                anchor_at[usable] = c5[q][1]
    out, start = [], 0
    pv = pv2 = vv = 0.0
    for j, (ts, o, h, l, c, v) in enumerate(eth):
        if j in anchor_at:              # re-anchor: recompute from the exhaustion candle's open
            start = anchor_at[j]
            pv = pv2 = vv = 0.0
            for i in range(start, j):
                tp = (eth[i][2] + eth[i][3] + eth[i][4]) / 3
                w = max(eth[i][5], 1e-9)
                pv, pv2, vv = pv + tp * w, pv2 + tp * tp * w, vv + w
        tp = (h + l + c) / 3
        w = max(v, 1e-9)
        pv, pv2, vv = pv + tp * w, pv2 + tp * tp * w, vv + w
        m = pv / vv
        out.append((m, math.sqrt(max(pv2 / vv - m * m, 0.0))))
    return out


def main() -> None:
    W.vwap_bands = exhaustion_avwap               # same setups, anchored VWAP instead of session VWAP
    for mkt in ("MES", "MNQ"):
        by = {s: {} for s in ("S1", "S2", "S3", "S4", "ALL")}
        for y in ("2023", "2024", "2025", "2026"):
            nq, nq_i = W.load(mkt, y)
            if y == "2025":
                Y25_main_period()
            R.use_period(y)
            for d, prev, _ in R.sessions():
                tr = W.day_trades(d, prev, nq, nq_i, W.SPEC[mkt])
                for s in by:
                    by[s][d.isoformat()] = [r for n, r in tr if s == "ALL" or n == s]
        print(f"\n{mkt} ({'S&P 500' if mkt == 'MES' else 'Nasdaq-100'}): exhaustion-pivot AVWAP, his four setups, net of costs")
        for s, lab in (("S1", "S1 continuation"), ("S2", "S2 fade extreme"), ("S3", "S3 return value"),
                       ("S4", "S4 VWAP bounce"), ("ALL", "all four (PASS test)")):
            W.verdict(lab, by[s])


if __name__ == "__main__":
    main()
