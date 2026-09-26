"""NeverStoppedOut framework: three strategies, specs APPROVED by the user
before any Apr-Sep 2026 data was loaded (see the conversation record).

COMMON
  sessions  weekdays 2026-04-13..09-24 (untouched), excluding 05-25, 06-19,
            07-03 and the roll weeks 06-08..06-12, 09-07..09-11
  data      MNQ.v.0 + MES.v.0 ohlcv-1m (front month), MNQ.v.0 ohlcv-1d,
            NQ options (previous trading day) for GEX regime
  execution trade MNQ; $300 risk (floor, cap 10), 1 tick slippage,
            $0.75/side, flat 14:55 CT, one position at a time
  zones     prior-day RTH high/low, prior-week RTH high/low, daily EMA100 /
            EMA200, each +/- 0.10 x daily ATR(14)
  trend     15-min structure: 3-bar swing highs/lows; UP if the latest
            break of structure is a close above the last swing high, DOWN
            if below the last swing low
  PASS      per strategy: >= 30 trades, avg R > 0, session-bootstrap 95% CI
            lower bound > 0, AND avg R > 0 in both halves (Apr-Jun, Jul-Sep)
S1 VWAP-band reversal (Reading B): VWAP from 08:30 CT, +/-2 SD; active
   09:00-14:30 when the 2 SD half-width >= 1 x ATR(14, 1-min). A close
   outside = exhaustion (extreme tracked); a later close back inside; then a
   retest bar that touches the band and closes back inside -> fade toward
   VWAP at the next open. Extreme must sit in a key zone; cancel if price
   closes beyond the extreme or 15 bars pass after re-entry. SL extreme +/- 2
   ticks, TP = VWAP, skip if TP < 1R; max 3/day.
   diagnostics: + short-gamma veto; + RSI(14, SMA, 5-min) 65/35 trend-day
   rule (no shorts >= 65, no longs <= 35); by regime.
S2 ORB three-mode (08:30-08:44 range, mode fixed at 08:45, one trade/day):
   INVERSE if width > 1.5 x its 20-day median: fade the first touch of an
   edge, SL 0.25 x width beyond it, TP range mid, skip if < 1R.
   PREDICTIVE if 15-min trend and VWAP side agree: first touch of the edge
   opposite the trend, SL 0.25 x width beyond it, TP 2R.
   STANDARD otherwise (needs a trend): close beyond the range in the trend
   direction, then a retest of the edge that holds -> enter; SL range mid,
   TP 2R. Entries 08:45-11:00. diagnostic: MES broke its range too.
S3 ES/NQ SMT divergence: levels = prior Asia (17:00-02:00 CT), London
   (02:00-07:30), prior NY RTH highs/lows per index; 08:30-11:30 CT, 3-min
   bars: one index sweeps its level while the other has not; the leader's
   3-min close back through its level -> MNQ entry at the next open, only
   with the 15-min trend; SL 2 ticks beyond NQ's invalidation extreme, TP
   2R; max 2/day. diagnostic: + short-gamma veto.

  python research_nso.py --cost
  python research_nso.py
"""
import argparse
import bisect
import os
import random
import statistics as st
from datetime import date, datetime, time, timedelta, timezone

from orderflow.config import INSTRUMENTS
from orderflow.core import CT, NS
from orderflow.filters import short_gamma_fade_veto
from orderflow.risk import RiskPlan
from orderflow.trade import BracketManager

CFG = INSTRUMENTS["MNQ"]
TICK = CFG.tick_size
MIN = 60 * NS


def _weeks(y, m, d):
    return {date(y, m, d) + timedelta(days=k) for k in range(5)}


# Test periods. "2026" = the original approved test. "2024" = the CONFIRMATION
# (untouched by every earlier test): S1/S2 primaries unchanged, no GEX data
# (their primaries do not use it), holidays + half days + roll weeks excluded.
PERIODS = {
    "2026": dict(
        A=date(2026, 4, 13), B=date(2026, 9, 24), warm=date(2026, 3, 2),
        holidays={date(2026, 4, 3), date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7)},
        excl=_weeks(2026, 6, 8) | _weeks(2026, 9, 7),
        m1=("2026-03-02", "2026-09-25"), d1=("2025-01-01", "2026-09-25"), gex=True,
        fut=lambda d: "MNQM6" if d < date(2026, 6, 8) else "MNQU6" if d < date(2026, 9, 7) else "MNQZ6"),
    "2024": dict(
        A=date(2024, 1, 2), B=date(2024, 12, 31), warm=date(2023, 12, 1),
        holidays={date(2024, 1, 1), date(2024, 1, 15), date(2024, 2, 19), date(2024, 3, 29), date(2024, 5, 27),
                  date(2024, 6, 19), date(2024, 7, 3), date(2024, 7, 4), date(2024, 9, 2), date(2024, 11, 28),
                  date(2024, 11, 29), date(2024, 12, 24), date(2024, 12, 25)},
        excl=_weeks(2024, 3, 11) | _weeks(2024, 6, 10) | _weeks(2024, 9, 9) | _weeks(2024, 12, 9),
        m1=("2023-12-01", "2025-01-01"), d1=("2023-01-01", "2025-01-01"), gex=False, fut=lambda d: None),
    # FINAL confirmation of the two best 2024 exploratory leads (pre-registered
    # before any 2023 data was loaded): L1 = inverse ORB with the VWAP 2 SD band
    # reached at the extreme (s2_his, variant "inverse_band"); L2 = his exact
    # band rule (s1_his_band). Same pass bar. If both fail, the search closes.
    "2023": dict(
        A=date(2023, 1, 3), B=date(2023, 12, 29), warm=date(2022, 12, 1),
        holidays={date(2023, 1, 2), date(2023, 1, 16), date(2023, 2, 20), date(2023, 4, 7), date(2023, 5, 29),
                  date(2023, 6, 19), date(2023, 7, 3), date(2023, 7, 4), date(2023, 9, 4), date(2023, 11, 23),
                  date(2023, 11, 24), date(2023, 12, 25)},
        excl=_weeks(2023, 3, 6) | _weeks(2023, 6, 12) | _weeks(2023, 9, 11) | _weeks(2023, 12, 11),
        m1=("2022-12-01", "2024-01-01"), d1=("2022-01-01", "2024-01-01"), gex=False, leads=True,
        fut=lambda d: None),
}
P = PERIODS["2026"]
A, B, HOLIDAYS, EXCL = P["A"], P["B"], P["holidays"], P["excl"]
M1 = "calibration/ohlcv1m_{s}.v.0_" + "_".join(P["m1"]) + ".dbn"
D1 = "calibration/ohlcv1d_MNQ.v.0_" + "_".join(P["d1"]) + ".dbn"


def use_period(name: str) -> None:
    global P, A, B, HOLIDAYS, EXCL, M1, D1
    P = PERIODS[name]
    A, B, HOLIDAYS, EXCL = P["A"], P["B"], P["holidays"], P["excl"]
    M1 = "calibration/ohlcv1m_{s}.v.0_" + "_".join(P["m1"]) + ".dbn"
    D1 = "calibration/ohlcv1d_MNQ.v.0_" + "_".join(P["d1"]) + ".dbn"


# ---------------------------------------------------------------- calendar / data
def trading_days(a=None, b=None):
    d, b = a or P["warm"], b or B
    while d <= b:
        if d.weekday() < 5 and d not in HOLIDAYS:
            yield d
        d += timedelta(days=1)


def sessions():
    days = list(trading_days())
    for i, d in enumerate(days):
        if A <= d <= B and d not in EXCL:
            yield d, days[i - 1], P["fut"](d)


def ct(d, hm):
    return int(datetime.combine(d, time.fromisoformat(hm), tzinfo=CT).timestamp()) * NS


def fetch(path, **req):
    import databento as db
    from orderflow.adapters import fetch_to_cache
    if not os.path.exists(path):
        fetch_to_cache(db.Historical(), path, dataset="GLBX.MDP3", stype_in="continuous", **req)
    return db.DBNStore.from_file(path)


def load_1m(sym):
    recs = sorted({(r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9, r.volume)
                   for r in fetch(M1.format(s=sym), schema="ohlcv-1m", symbols=[f"{sym}.v.0"],
                                  start=P["m1"][0], end=P["m1"][1])})
    return recs, [r[0] for r in recs]


def load_1d():
    return sorted((r.ts_event, r.open / 1e9, r.high / 1e9, r.low / 1e9, r.close / 1e9)
                  for r in fetch(D1, schema="ohlcv-1d", symbols=["MNQ.v.0"],
                                 start=P["d1"][0], end=P["d1"][1]))


def window(recs, idx, a_ns, b_ns):
    return recs[bisect.bisect_left(idx, a_ns):bisect.bisect_left(idx, b_ns)]


def resample(recs, minutes):
    step, out = minutes * MIN, {}
    for ts, o, h, l, c, v in recs:
        k = ts - ts % step
        b = out.get(k)
        if b is None:
            out[k] = [o, h, l, c, v]
        else:
            b[1], b[2], b[3], b[4] = max(b[1], h), min(b[2], l), c, b[4] + v
    return sorted((k, *v) for k, v in out.items())


# ---------------------------------------------------------------- indicators
def ema(xs, n):
    k, e, out = 2 / (n + 1), None, []
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def structure_trend(bars15, minutes: int = 15):
    """[(close_time_ns, trend)] after each completed bar (default 15-min).
    3-bar swing high at i: high[i] > high[i-1] and > high[i+1] (known at bar
    i+1's close); UP after a close above the last swing high, DOWN after a
    close below the last swing low."""
    out, trend, sh, sl = [], 0, None, None
    for i in range(len(bars15)):
        ts, o, h, l, c = bars15[i][:5]
        if i >= 2:
            p = bars15[i - 1]
            if p[2] > bars15[i - 2][2] and p[2] > h:
                sh = p[2]
            if p[3] < bars15[i - 2][3] and p[3] < l:
                sl = p[3]
        if sh is not None and c > sh:
            trend, sh = 1, None
        elif sl is not None and c < sl:
            trend, sl = -1, None
        out.append((ts + minutes * MIN, trend))
    return out


def rsi_sma(closes, n=14):
    out = []
    for i in range(len(closes)):
        if i < n:
            out.append(None)
            continue
        ch = [closes[j] - closes[j - 1] for j in range(i - n + 1, i + 1)]
        g, l = sum(max(x, 0) for x in ch) / n, sum(max(-x, 0) for x in ch) / n
        out.append(100.0 if l == 0 else 100 - 100 / (1 + g / l))
    return out


def asof(series, ts):
    """Last value whose time <= ts from a sorted [(time, value)] list."""
    i = bisect.bisect_right(series, (ts, float("inf"))) - 1
    return series[i][1] if i >= 0 else None


# ---------------------------------------------------------------- per-session context
class Ctx:
    def __init__(self, d, prev, nq, nq_i, es, es_i, daily, trend15, rsi5, gex_regime, or_median):
        self.d, self.prev = d, prev
        self.nq, self.nq_i, self.es, self.es_i = nq, nq_i, es, es_i
        self.trend15, self.rsi5, self.regime = trend15, rsi5, gex_regime
        self.or_median = or_median
        # daily: EMA100/200 + ATR14 from daily bars strictly before today
        ds = [x for x in daily if datetime.fromtimestamp(x[0] / NS, timezone.utc).date() < d]
        closes = [x[4] for x in ds]                      # daily bars: (ts, o, h, l, c)
        e100, e200 = ema(closes, 100)[-1], ema(closes, 200)[-1]
        trs = [max(ds[i][2], ds[i - 1][4]) - min(ds[i][3], ds[i - 1][4]) for i in range(1, len(ds))]
        self.datr = st.mean(trs[-14:])
        rth_prev = window(nq, nq_i, ct(prev, "08:30"), ct(prev, "15:00"))
        wk0 = d - timedelta(days=d.weekday() + 7)
        wk = [r for dd in (wk0 + timedelta(days=k) for k in range(5))
              for r in window(nq, nq_i, ct(dd, "08:30"), ct(dd, "15:00"))]
        self.levels = [e100, e200]
        for seg in (rth_prev, wk):
            if seg:
                self.levels += [max(r[2] for r in seg), min(r[3] for r in seg)]
        self.zone = 0.10 * self.datr

    def in_zone(self, px):
        return any(abs(px - L) <= self.zone for L in self.levels)


def sized(entry, stop, target, cfg=CFG):
    sp = round(abs(entry - stop) / cfg.tick_size) * cfg.tick_size
    if sp <= 0:
        return None
    n = min(int(300 // (sp * cfg.point_value)), 10)
    if n <= 0:
        return None
    d = 1 if target > entry else -1
    tp = round(abs(target - entry) / cfg.tick_size) * cfg.tick_size
    return RiskPlan(d, entry, entry - d * sp, entry + d * tp, sp, tp, n, n * sp * cfg.point_value, 0.0, 1.0)


LIMIT = None                  # --limit N: first N sessions only (sanity checks)

# Exploratory signal filter: when set, run_bars drops any signal for which
# SIG_FILTER(close_ts, dirn) is False. None for every pre-registered run.
SIG_FILTER = None


def run_bars(bars, signal_fn, max_trades, cfg=CFG):
    """Generic bar loop: signal_fn(i, bar, state) -> (dirn, stop, target, tag) or None,
    evaluated at bar close; fill at the next bar open; flat at 14:55. `target`
    is a price, or ("R", k) = k x the risk measured from the ACTUAL fill.
    `cfg` = the instrument traded (MNQ by default; MES for the SMT lagger)."""
    m = BracketManager(cfg, 1, 0.75)
    pending, n, state = None, 0, {}
    for i, b in enumerate(bars):
        ts, o, h, l, c, v = b
        if pending is not None:
            dirn, stop, tgt, tag = pending
            entry = o + dirn * cfg.tick_size
            if isinstance(tgt, tuple):
                tgt = entry + dirn * tgt[1] * abs(entry - stop)
            plan = sized(entry, stop, tgt, cfg)
            if plan is not None and (tgt - entry) * dirn > 0 and (entry - stop) * dirn > 0:
                m.fill_now(dirn, plan, o, ts, tag)
                n += 1
            pending = None
        m.on_bar(o, h, l, ts)
        if datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M") >= "14:55":
            m.flatten(o, ts)
            break
        if m.flat and n < max_trades:
            s = signal_fn(i, b, state)
            if s and (SIG_FILTER is None or SIG_FILTER(ts + MIN, s[0])):
                pending = s
    if m.position is not None:
        m.flatten(bars[-1][4], bars[-1][0])
    return m.closed


# ---------------------------------------------------------------- S1 VWAP-band reversal
def s1(cx: Ctx, variant: str):
    bars = window(cx.nq, cx.nq_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    pv = vv = p2 = 0.0
    rng = []
    vw_series = []
    for b in bars:
        tp = (b[2] + b[3] + b[4]) / 3
        pv, vv, p2 = pv + tp * b[5], vv + b[5], p2 + tp * tp * b[5]
        vw = pv / vv if vv else b[4]
        sd = max(0.0, p2 / vv - vw * vw) ** 0.5 if vv else 0.0
        rng.append(b[2] - b[3])
        vw_series.append((vw, sd, st.mean(rng[-14:])))

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        vw, sd, atr = vw_series[i]
        up, dn = vw + 2 * sd, vw - 2 * sd
        if not ("09:00" <= hm <= "14:30"):
            return None
        for side in (-1, 1):                     # -1 = short setup at the upper band
            band = up if side < 0 else dn
            k = s.get(side)
            beyond = c > band if side < 0 else c < band
            if k is None:
                if beyond and sd >= 0.5 * atr:   # 2 SD half-width = 2*sd >= 1 x ATR
                    s[side] = {"ext": h if side < 0 else l, "phase": "out", "since": 0}
                continue
            if side < 0:
                if c > k["ext"]:
                    s[side] = {"ext": h, "phase": "out", "since": 0} if beyond else None
                    continue
                k["ext"] = max(k["ext"], h)
            else:
                if c < k["ext"]:
                    s[side] = {"ext": l, "phase": "out", "since": 0} if beyond else None
                    continue
                k["ext"] = min(k["ext"], l)
            if k["phase"] == "out" and not beyond:
                k["phase"], k["since"] = "in", 0
                continue
            if k["phase"] == "in":
                k["since"] += 1
                if k["since"] > 15:
                    s[side] = None
                    continue
                touch = h >= band - TICK if side < 0 else l <= band + TICK
                if touch and not beyond:
                    s[side] = None
                    if not cx.in_zone(k["ext"]):
                        continue
                    dirn = side
                    reg = cx.regime(ts + MIN)
                    if variant == "veto" and short_gamma_fade_veto(dirn, c, vw, reg):
                        continue
                    if variant == "rsi":
                        r = asof(cx.rsi5, ts + MIN)
                        if r is not None and ((dirn < 0 and r >= 65) or (dirn > 0 and r <= 35)):
                            continue
                    stop = k["ext"] + 2 * TICK if dirn < 0 else k["ext"] - 2 * TICK
                    risk = abs(c - stop)
                    if abs(vw - c) < risk:
                        continue
                    return dirn, stop, vw, f"s1|{reg or '?'}"   # "|regime" suffix: see summary()
        return None
    return run_bars(bars, sig, 3)


# ---------------------------------------------------------------- S2 ORB three-mode
def s2(cx: Ctx, variant: str):
    bars = window(cx.nq, cx.nq_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    orb = [b for b in bars if b[0] < ct(cx.d, "08:45")]
    if len(orb) < 10:
        return []
    hi, lo = max(b[2] for b in orb), min(b[3] for b in orb)
    w, mid = hi - lo, (hi + lo) / 2
    pv = sum((b[2] + b[3] + b[4]) / 3 * b[5] for b in orb)
    vv = sum(b[5] for b in orb)
    vwap = pv / vv if vv else orb[-1][4]
    tr = asof(cx.trend15, ct(cx.d, "08:45")) or 0
    last = orb[-1][4]
    if cx.or_median and w > 1.5 * cx.or_median:
        mode = "inverse"
    elif tr and (last - vwap) * tr > 0:
        mode = "predictive"
    elif tr:
        mode = "standard"
    else:
        return []
    es_orb = window(cx.es, cx.es_i, ct(cx.d, "08:30"), ct(cx.d, "08:45"))
    es_hi, es_lo = (max(b[2] for b in es_orb), min(b[3] for b in es_orb)) if es_orb else (None, None)

    def es_broke(ts, dirn):
        seg = window(cx.es, cx.es_i, ct(cx.d, "08:45"), ts + MIN)
        return bool(seg) and es_hi is not None and (
            any(b[4] > es_hi for b in seg) if dirn > 0 else any(b[4] < es_lo for b in seg))

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if not ("08:45" <= hm < "11:00") or s.get("done"):
            return None
        tag = f"{mode}|{cx.regime(ts + MIN) or '?'}"
        if mode == "inverse":
            if h >= hi - 2 * TICK:
                s["done"] = True
                stop = hi + 0.25 * w
                return (-1, stop, mid, tag) if abs(c - mid) >= abs(stop - c) else None
            if l <= lo + 2 * TICK:
                s["done"] = True
                stop = lo - 0.25 * w
                return (1, stop, mid, tag) if abs(mid - c) >= abs(c - stop) else None
            return None
        if mode == "predictive":
            if tr > 0 and l <= lo + 2 * TICK:
                s["done"] = True
                return 1, lo - 0.25 * w, ("R", 2.0), tag
            if tr < 0 and h >= hi - 2 * TICK:
                s["done"] = True
                return -1, hi + 0.25 * w, ("R", 2.0), tag
            return None
        # standard: break in trend direction, then a retest that holds
        edge = hi if tr > 0 else lo
        if not s.get("armed"):
            if (c > hi and tr > 0) or (c < lo and tr < 0):
                s["armed"] = True
            return None
        if (tr > 0 and c < lo) or (tr < 0 and c > hi):
            s["done"] = True
            return None
        retest = (l <= edge + 2 * TICK and c > edge) if tr > 0 else (h >= edge - 2 * TICK and c < edge)
        if retest:
            s["done"] = True
            if variant == "es_confirm" and not es_broke(ts, tr):
                return None
            return tr, mid, ("R", 2.0), tag
        return None
    return run_bars(bars, sig, 1)


# ---------------------------------------------------------------- S3 SMT divergence
def s3(cx: Ctx, variant: str):
    d, p = cx.d, cx.prev

    def lv(recs, idx):
        segs = {"asia": window(recs, idx, ct(p, "17:00"), ct(d, "02:00")),
                "london": window(recs, idx, ct(d, "02:00"), ct(d, "07:30")),
                "ny": window(recs, idx, ct(p, "08:30"), ct(p, "15:00"))}
        return {k: (max(r[2] for r in v), min(r[3] for r in v)) for k, v in segs.items() if v}
    Lnq, Les = lv(cx.nq, cx.nq_i), lv(cx.es, cx.es_i)
    keys = [k for k in Lnq if k in Les]
    nq3 = resample(window(cx.nq, cx.nq_i, ct(d, "08:30"), ct(d, "15:00")), 3)
    es3 = {b[0]: b for b in resample(window(cx.es, cx.es_i, ct(d, "08:30"), ct(d, "15:00")), 3)}
    one = window(cx.nq, cx.nq_i, ct(d, "08:30"), ct(d, "15:00"))
    # evaluate SMT on 3-min closes, trade on the 1-min loop (fill at next 1-min open)
    signals = {}
    st_ = {}                                       # (level, side) -> sweep state
    nq_ext = {"hi": -1e18, "lo": 1e18}
    es_ext = {"hi": -1e18, "lo": 1e18}
    for b in nq3:
        ts = b[0]
        e = es3.get(ts)
        if e is None:
            continue
        nq_ext["hi"], nq_ext["lo"] = max(nq_ext["hi"], b[2]), min(nq_ext["lo"], b[3])
        es_ext["hi"], es_ext["lo"] = max(es_ext["hi"], e[2]), min(es_ext["lo"], e[3])
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if not ("08:30" <= hm < "11:30"):
            continue
        close_ts = ts + 3 * MIN
        tr = asof(cx.trend15, close_ts) or 0
        for k in keys:
            for side in (-1, 1):                   # -1 bearish at highs, +1 bullish at lows
                j = 0 if side < 0 else 1
                ln, le = Lnq[k][j], Les[k][j]
                nq_swept = nq_ext["hi"] > ln if side < 0 else nq_ext["lo"] < ln
                es_swept = es_ext["hi"] > le if side < 0 else es_ext["lo"] < le
                if nq_swept == es_swept:
                    continue                       # both or neither: no divergence
                leader_nq = nq_swept
                lead_close, lead_lvl = (b[4], ln) if leader_nq else (e[4], le)
                back = lead_close < lead_lvl if side < 0 else lead_close > lead_lvl
                if not back or (k, side) in st_:
                    continue
                st_[(k, side)] = True
                if tr != side:
                    continue                       # only with the 15-min trend
                if leader_nq:
                    stop = nq_ext["hi"] + 2 * TICK if side < 0 else nq_ext["lo"] - 2 * TICK
                else:
                    stop = ln + 2 * TICK if side < 0 else ln - 2 * TICK
                signals.setdefault(close_ts, (side, stop, k))

    def sig(i, bar, s):
        close_ts = bar[0] + MIN
        if close_ts not in signals:
            return None
        side, stop, k = signals[close_ts]
        c = bar[4]
        if (stop - c) * side >= 0:
            return None                            # stop on the wrong side already
        reg = cx.regime(close_ts)
        if variant == "veto":
            # VWAP of the session so far, 1-min
            seg = [x for x in one if x[0] < close_ts]
            vv = sum(x[5] for x in seg)
            vw = sum((x[2] + x[3] + x[4]) / 3 * x[5] for x in seg) / vv if vv else c
            if short_gamma_fade_veto(side, c, vw, reg):
                return None
        return side, stop, ("R", 2.0), f"{k}|{reg or '?'}"
    return run_bars(one, sig, 2)


# ---------------------------------------------------------------- EXPLORATORY (2024 only, labeled)
# Added after the 2026 test from the speaker's own descriptions; they do NOT
# decide any verdict. The pre-registered s1()/s2() above are left untouched.

def _vwap_series(bars):
    pv = vv = p2 = 0.0
    rng, out = [], []
    for b in bars:
        tp = (b[2] + b[3] + b[4]) / 3
        pv, vv, p2 = pv + tp * b[5], vv + b[5], p2 + tp * tp * b[5]
        vw = pv / vv if vv else b[4]
        sd = max(0.0, p2 / vv - vw * vw) ** 0.5 if vv else 0.0
        rng.append(b[2] - b[3])
        out.append((vw, sd, st.mean(rng[-14:])))
    return out


HIS_MULTS = (1.28, 2.01, 2.51, 3.09)   # his "VWAP Stdev Bands v2 Mod" inputs (Ep. 6 at 0:50)


def _globex_vwap(cx: "Ctx", bars):
    """His anchoring: VWAP and stdev accumulated from the 17:00 CT Globex open
    (previous calendar day), reported for each RTH bar in `bars` as
    (vwap, sd, atr14). Mirrors how his TradingView bands reset each session."""
    pre = window(cx.nq, cx.nq_i, ct(cx.prev, "17:00"), bars[0][0]) if bars else []
    pv = vv = p2 = 0.0
    for b in pre:
        tp = (b[2] + b[3] + b[4]) / 3
        pv, vv, p2 = pv + tp * b[5], vv + b[5], p2 + tp * tp * b[5]
    rng = [b[2] - b[3] for b in pre[-14:]]
    out = []
    for b in bars:
        tp = (b[2] + b[3] + b[4]) / 3
        pv, vv, p2 = pv + tp * b[5], vv + b[5], p2 + tp * tp * b[5]
        vw = pv / vv if vv else b[4]
        sd = max(0.0, p2 / vv - vw * vw) ** 0.5 if vv else 0.0
        rng.append(b[2] - b[3])
        out.append((vw, sd, st.mean(rng[-14:])))
    return out, pre


def s1_es_lead(cx: "Ctx", variant: str = ""):
    """S1 band-reversal setup detected on MES (same state machine as s1, ES
    bands); when it triggers, fade MNQ at the next open even if NQ has not
    reached its own band. NQ context: its 15-bar extreme inside a key zone;
    SL 2 ticks beyond that extreme, TP = NQ VWAP, skip if < 1R; max 3/day."""
    es = window(cx.es, cx.es_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    nq = window(cx.nq, cx.nq_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    evw, nvw = _vwap_series(es), _vwap_series(nq)
    es_sig, s = {}, {}
    for i, (ts, o, h, l, c, v) in enumerate(es):
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        vw, sd, atr = evw[i]
        if not ("09:00" <= hm <= "14:30"):
            continue
        for side in (-1, 1):
            band = vw + 2 * sd if side < 0 else vw - 2 * sd
            k = s.get(side)
            beyond = c > band if side < 0 else c < band
            if k is None:
                if beyond and sd >= 0.5 * atr:
                    s[side] = {"ext": h if side < 0 else l, "phase": "out", "since": 0}
                continue
            if (side < 0 and c > k["ext"]) or (side > 0 and c < k["ext"]):
                s[side] = {"ext": h if side < 0 else l, "phase": "out", "since": 0} if beyond else None
                continue
            k["ext"] = max(k["ext"], h) if side < 0 else min(k["ext"], l)
            if k["phase"] == "out" and not beyond:
                k["phase"], k["since"] = "in", 0
                continue
            if k["phase"] == "in":
                k["since"] += 1
                if k["since"] > 15:
                    s[side] = None
                    continue
                touch = h >= band - TICK if side < 0 else l <= band + TICK
                if touch and not beyond:
                    s[side] = None
                    es_sig[ts] = side

    def sig(i, b, st_):
        side = es_sig.get(b[0])
        if side is None:
            return None
        seg = nq[max(0, i - 14):i + 1]
        ext = max(x[2] for x in seg) if side < 0 else min(x[3] for x in seg)
        if not cx.in_zone(ext):
            return None
        c, vw = b[4], nvw[i][0]
        stop = ext + 2 * TICK if side < 0 else ext - 2 * TICK
        if (stop - c) * side >= 0 or abs(vw - c) < abs(c - stop) or (vw - c) * side <= 0:
            return None
        return side, stop, vw, f"es_lead|{cx.regime(b[0] + MIN) or '?'}"
    return run_bars(nq, sig, 3)


def s2_his(cx: "Ctx", variant: str):
    """The speaker's own ORB regime + inverse rules. TRENDING if daily and
    4-hour structure agree (both up / both down), else RANGING. INVERSE if
    ranging OR the 08:30-08:44 range is wider than the 20-day median 1-hour
    RTH candle: after price trades beyond an edge, a 5-min close back inside
    -> fade toward the OPPOSITE edge; SL 2 ticks beyond the excursion
    extreme; skip if < 1R. variant "smt": only if ES did NOT also exceed its
    own range edge during NQ's excursion. Trending days: the tested S2
    predictive / standard logic with the daily+4h direction. 08:45-11:30,
    one trade per day."""
    bars = window(cx.nq, cx.nq_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    orb = [b for b in bars if b[0] < ct(cx.d, "08:45")]
    if len(orb) < 10:
        return []
    hi, lo = max(b[2] for b in orb), min(b[3] for b in orb)
    w, mid = hi - lo, (hi + lo) / 2
    dtr, htr = asof(cx.daily_tr, ct(cx.d, "08:30")) or 0, asof(cx.h4_tr, ct(cx.d, "08:30")) or 0
    tr = dtr if dtr == htr and dtr != 0 else 0
    inverse = tr == 0 or (cx.h1_median is not None and w > cx.h1_median)
    es_orb = window(cx.es, cx.es_i, ct(cx.d, "08:30"), ct(cx.d, "08:45"))
    es_hi, es_lo = (max(b[2] for b in es_orb), min(b[3] for b in es_orb)) if es_orb else (None, None)
    vws = _vwap_series(bars)
    gvws = _globex_vwap(cx, bars)[0] if variant == "inverse_band_faithful" else None
    pv = sum((b[2] + b[3] + b[4]) / 3 * b[5] for b in orb)
    vv = sum(b[5] for b in orb)
    vwap845 = pv / vv if vv else orb[-1][4]

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if not ("08:45" <= hm < "11:30") or s.get("done"):
            return None
        close_ts = ts + MIN
        reg = cx.regime(close_ts) or "?"
        if inverse:
            for side, edge in ((-1, hi), (1, lo)):          # -1: excursion above hi -> short
                k = s.setdefault(side, {"ext": None, "t0": None})
                if side < 0 and h > edge:
                    k["ext"] = h if k["ext"] is None else max(k["ext"], h)
                    k["t0"] = k["t0"] or ts
                elif side > 0 and l < edge:
                    k["ext"] = l if k["ext"] is None else min(k["ext"], l)
                    k["t0"] = k["t0"] or ts
                if k["ext"] is None or close_ts % (5 * MIN):
                    continue
                c5 = c                                       # close of the 5-min bar ending now
                back = c5 < edge if side < 0 else c5 > edge
                if not back:
                    continue
                s["done"] = True
                if variant == "inverse_band_faithful":     # his bands: Globex VWAP, 2nd band 2.01 SD
                    vw, sd, _ = gvws[i]
                    mult = HIS_MULTS[1]
                else:
                    vw, sd, _ = vws[i]
                    mult = 2.0
                band_hit = k["ext"] >= vw + mult * sd if side < 0 else k["ext"] <= vw - mult * sd
                if variant.startswith("inverse_band") and not band_hit:
                    return None
                if variant == "smt":
                    seg = window(cx.es, cx.es_i, k["t0"], close_ts)
                    es_broke = bool(seg) and es_hi is not None and (
                        max(x[2] for x in seg) > es_hi if side < 0 else min(x[3] for x in seg) < es_lo)
                    if es_broke:
                        return None
                stop = k["ext"] + 2 * TICK if side < 0 else k["ext"] - 2 * TICK
                target = lo if side < 0 else hi
                if abs(target - c) < abs(c - stop):
                    return None
                band = "band" if band_hit else "noband"
                return side, stop, target, f"inverse:{band}|{reg}"
            return None
        if variant.startswith("inverse_band"):
            return None                                # L1: inverse-mode trades only
        # trending day: tested S2 predictive / standard logic, daily+4h direction
        if (orb[-1][4] - vwap845) * tr > 0:
            if tr > 0 and l <= lo + 2 * TICK:
                s["done"] = True
                return 1, lo - 0.25 * w, ("R", 2.0), f"predictive|{reg}"
            if tr < 0 and h >= hi - 2 * TICK:
                s["done"] = True
                return -1, hi + 0.25 * w, ("R", 2.0), f"predictive|{reg}"
            return None
        edge = hi if tr > 0 else lo
        if not s.get("armed"):
            if (c > hi and tr > 0) or (c < lo and tr < 0):
                s["armed"] = True
            return None
        if (tr > 0 and c < lo) or (tr < 0 and c > hi):
            s["done"] = True
            return None
        if (l <= edge + 2 * TICK and c > edge) if tr > 0 else (h >= edge - 2 * TICK and c < edge):
            s["done"] = True
            return tr, mid, ("R", 2.0), f"standard|{reg}"
        return None
    return run_bars(bars, sig, 1)


# ---------------------------------------------------------------- EXPLORATORY from his videos / notes
# Sources: Trading Framework Ep. 5 (divergences), Ep. 6 (VWAP bands), the ORB
# video, the RSI/Stochastics stream clip, and his written chart guide.

def rsi_wilder(closes, n=14):
    """Standard (TradingView default) RSI: Wilder / RMA smoothing."""
    out, ag, al = [], None, None
    for i in range(len(closes)):
        if i == 0:
            out.append(None)
            continue
        ch = closes[i] - closes[i - 1]
        g, l = max(ch, 0.0), max(-ch, 0.0)
        if i <= n:
            ag, al = (ag or 0) + g / n, (al or 0) + l / n
            out.append(None if i < n else (100.0 if al == 0 else 100 - 100 / (1 + ag / al)))
            continue
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out


def his_filter(cx, kind):
    """His rules as a signal filter (kind: 'stoch', 'rsi15'):
      stoch: never long when the 9-min Stochastic RSI (3,3,14,14) %K is
             overbought (> 80), never short when oversold (< 20); and only
             short when the 3- AND 5-min %K are overbought (>= 80), only long
             when both are oversold (<= 20).
      rsi15: no shorts while 15-min RSI(14) >= 65, no longs while <= 35."""
    def f(ts, dirn):
        if kind == "stoch":
            k9, k5, k3 = (asof(cx.srsi[m], ts) for m in (9, 5, 3))
            if None in (k9, k5, k3):
                return False
            if (dirn > 0 and k9 > 80) or (dirn < 0 and k9 < 20):
                return False
            return (k5 >= 80 and k3 >= 80) if dirn < 0 else (k5 <= 20 and k3 <= 20)
        r = asof(cx.rsi15, ts)
        return r is None or not ((dirn < 0 and r >= 65) or (dirn > 0 and r <= 35))
    return f


def with_filter(fn, kind):
    """Run a pre-registered strategy unchanged, dropping signals his filter rejects."""
    def g(cx, variant):
        global SIG_FILTER
        SIG_FILTER = his_filter(cx, kind)
        try:
            return fn(cx, "primary")
        finally:
            SIG_FILTER = None
    return g


def s1_his_band(cx: "Ctx", variant: str = ""):
    """His exact band entry (Ep. 6 + written guide): bands at 1/2/3 SD. After
    the NY open, the side's bands must be 'destroyed': price has reached the
    3rd band and spent >= 10 one-minute closes between the 1st and 3rd band.
    Then a 1-min close back inside the 1st band, then a retest of the 1st band
    (touch, close back inside) -> fade toward VWAP at the next open. SL = the
    1st band + 1 x ATR(14, 1-min) beyond it; TP = VWAP; skip if < 1R; the
    extreme must sit in a key zone; 09:00-14:30; max 3/day.
    variant "faithful": HIS settings -- VWAP anchored at the 17:00 CT Globex
    open, bands 1.28 / 2.51 SD as his 1st / 3rd band (HIS_MULTS), and the
    overnight session counts toward 'destroying' them (Ep. 6)."""
    bars = window(cx.nq, cx.nq_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    if variant == "faithful":
        vws, pre = _globex_vwap(cx, bars)
        m1, m3 = HIS_MULTS[0], HIS_MULTS[2]
    else:
        vws, pre = _vwap_series(bars), []
        m1, m3 = 1.0, 3.0

    def update(k, side, vw, sd, h, l, c):
        """Band-state bookkeeping for one bar; returns (1st band, inside?)."""
        if side < 0:
            b1, b3 = vw + m1 * sd, vw + m3 * sd
            k["hit3"] |= h >= b3 and sd > 0
            if b1 <= c <= b3:
                k["dance"] += 1
            k["ext"] = h if k["ext"] is None else max(k["ext"], h)
            return b1, c < b1
        b1, b3 = vw - m1 * sd, vw - m3 * sd
        k["hit3"] |= l <= b3 and sd > 0
        if b3 <= c <= b1:
            k["dance"] += 1
        k["ext"] = l if k["ext"] is None else min(k["ext"], l)
        return b1, c > b1

    init = {}
    if pre:                                    # faithful: overnight bars build the state
        pv = vv = p2 = 0.0
        for side in (-1, 1):
            init[side] = {"hit3": False, "dance": 0, "ext": None, "back": False}
        for pb in pre:
            tp = (pb[2] + pb[3] + pb[4]) / 3
            pv, vv, p2 = pv + tp * pb[5], vv + pb[5], p2 + tp * tp * pb[5]
            vw_ = pv / vv if vv else pb[4]
            sd_ = max(0.0, p2 / vv - vw_ * vw_) ** 0.5 if vv else 0.0
            for side in (-1, 1):
                update(init[side], side, vw_, sd_, pb[2], pb[3], pb[4])

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        vw, sd, atr = vws[i]
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if not s and init:
            s.update({side: dict(v_) for side, v_ in init.items()})
        for side in (-1, 1):                               # -1: upper bands -> short
            k = s.setdefault(side, {"hit3": False, "dance": 0, "ext": None, "back": False})
            b1, inside = update(k, side, vw, sd, h, l, c)
            if not ("09:00" <= hm <= "14:30") or not (k["hit3"] and k["dance"] >= 10):
                continue
            if not k["back"]:
                k["back"] = inside
                continue
            touch = h >= b1 - TICK if side < 0 else l <= b1 + TICK
            if touch and inside:
                s[side] = {"hit3": False, "dance": 0, "ext": None, "back": False}
                if not cx.in_zone(k["ext"]):
                    continue
                stop = b1 + atr if side < 0 else b1 - atr
                if (stop - c) * side >= 0 or abs(vw - c) < abs(c - stop):
                    continue
                return side, stop, vw, f"his_band|{cx.regime(ts + MIN) or '?'}"
        return None
    return run_bars(bars, sig, 3)


def s2_es_retest(cx: "Ctx", variant: str = ""):
    """ORB video: on a standard (trend) day, NQ closes beyond its 08:30-08:44
    range in the 15-min trend direction and stays out; when ES retests its
    own range edge and holds (touch within 2 ticks, closes back outside)
    while NQ is still beyond its edge -> enter MNQ at the next open; SL 2
    ticks back inside NQ's edge (back inside invalidates); TP 2R; one/day."""
    bars = window(cx.nq, cx.nq_i, ct(cx.d, "08:30"), ct(cx.d, "15:00"))
    orb = [b for b in bars if b[0] < ct(cx.d, "08:45")]
    es_orb = window(cx.es, cx.es_i, ct(cx.d, "08:30"), ct(cx.d, "08:45"))
    if len(orb) < 10 or len(es_orb) < 10:
        return []
    hi, lo = max(b[2] for b in orb), min(b[3] for b in orb)
    ehi, elo = max(b[2] for b in es_orb), min(b[3] for b in es_orb)
    tr = asof(cx.trend15, ct(cx.d, "08:45")) or 0
    if not tr:
        return []
    es_bar = {b[0]: b for b in window(cx.es, cx.es_i, ct(cx.d, "08:45"), ct(cx.d, "11:00"))}

    def sig(i, b, s):
        ts, o, h, l, c, v = b
        hm = datetime.fromtimestamp(ts / NS, CT).strftime("%H:%M")
        if not ("08:45" <= hm < "11:00") or s.get("done"):
            return None
        nq_out = c > hi if tr > 0 else c < lo
        if not s.get("armed"):
            s["armed"] = nq_out
            return None
        e = es_bar.get(ts)
        if e is None or not nq_out:
            return None
        es_retest = (e[3] <= ehi + 2 * TICK and e[4] > ehi) if tr > 0 else (e[2] >= elo - 2 * TICK and e[4] < elo)
        if es_retest:
            s["done"] = True
            stop = hi - 2 * TICK if tr > 0 else lo + 2 * TICK
            return tr, stop, ("R", 2.0), f"es_retest|{cx.regime(ts + MIN) or '?'}"
        return None
    return run_bars(bars, sig, 1)


def s3_lagger(cx: "Ctx", variant: str = ""):
    """Ep. 5: same SMT detection as s3 (session / prior-NY levels, 3-min,
    08:30-11:30, leader's close back through its level) but (a) trade the
    LAGGING index -- the one that did not take the level -- with the stop 2
    ticks beyond ITS level (the divergence invalidation), and (b) only in the
    direction of the higher-timeframe trend (daily and 4-hour structure
    agree). TP 2R; max 2/day per instrument."""
    d, p = cx.d, cx.prev
    htf = asof(cx.daily_tr, ct(d, "08:30")) or 0
    if htf == 0 or htf != (asof(cx.h4_tr, ct(d, "08:30")) or 0):
        return []

    def lv(recs, idx):
        segs = {"asia": window(recs, idx, ct(p, "17:00"), ct(d, "02:00")),
                "london": window(recs, idx, ct(d, "02:00"), ct(d, "07:30")),
                "ny": window(recs, idx, ct(p, "08:30"), ct(p, "15:00"))}
        return {k: (max(r[2] for r in v), min(r[3] for r in v)) for k, v in segs.items() if v}
    Lnq, Les = lv(cx.nq, cx.nq_i), lv(cx.es, cx.es_i)
    keys = [k for k in Lnq if k in Les]
    nq3 = resample(window(cx.nq, cx.nq_i, ct(d, "08:30"), ct(d, "15:00")), 3)
    es3 = {b[0]: b for b in resample(window(cx.es, cx.es_i, ct(d, "08:30"), ct(d, "15:00")), 3)}
    sig_nq, sig_es, seen = {}, {}, set()
    ext = {"nq_hi": -1e18, "nq_lo": 1e18, "es_hi": -1e18, "es_lo": 1e18}
    for b in nq3:
        e = es3.get(b[0])
        if e is None:
            continue
        ext["nq_hi"], ext["nq_lo"] = max(ext["nq_hi"], b[2]), min(ext["nq_lo"], b[3])
        ext["es_hi"], ext["es_lo"] = max(ext["es_hi"], e[2]), min(ext["es_lo"], e[3])
        if not ("08:30" <= datetime.fromtimestamp(b[0] / NS, CT).strftime("%H:%M") < "11:30"):
            continue
        close_ts = b[0] + 3 * MIN
        for k in keys:
            for side in (-1, 1):
                if side != htf or (k, side) in seen:
                    continue
                j = 0 if side < 0 else 1
                ln, le = Lnq[k][j], Les[k][j]
                nq_sw = ext["nq_hi"] > ln if side < 0 else ext["nq_lo"] < ln
                es_sw = ext["es_hi"] > le if side < 0 else ext["es_lo"] < le
                if nq_sw == es_sw:
                    continue
                lead_c, lead_l = (b[4], ln) if nq_sw else (e[4], le)
                if not (lead_c < lead_l if side < 0 else lead_c > lead_l):
                    continue
                seen.add((k, side))
                if nq_sw:          # NQ led -> trade the lagger, ES, stop at ES's level
                    sig_es[close_ts] = (side, le + 2 * TICK if side < 0 else le - 2 * TICK, k)
                else:              # ES led -> trade NQ, stop at NQ's level
                    sig_nq[close_ts] = (side, ln + 2 * TICK if side < 0 else ln - 2 * TICK, k)

    def make(sigs):
        def sig(i, bar, s):
            x = sigs.get(bar[0] + MIN)
            if x is None:
                return None
            side, stop, k = x
            if (stop - bar[4]) * side >= 0:
                return None
            return side, stop, ("R", 2.0), f"lagger:{k}|{cx.regime(bar[0] + MIN) or '?'}"
        return sig
    one_nq = window(cx.nq, cx.nq_i, ct(d, "08:30"), ct(d, "15:00"))
    one_es = window(cx.es, cx.es_i, ct(d, "08:30"), ct(d, "15:00"))
    return run_bars(one_nq, make(sig_nq), 2) + run_bars(one_es, make(sig_es), 2, cfg=INSTRUMENTS["MES"])


# ---------------------------------------------------------------- reporting
def summary(res, label):
    by = {s: [p.r_multiple for p in ps] for s, ps in res.items() if ps}
    rs = [x for v in by.values() for x in v]
    if not rs:
        return f"  {label:<30}   0 trades", None
    random.seed(37)
    keys = list(by)
    boots = sorted(st.mean([x for k in random.choices(keys, k=len(keys)) for x in by[k]]) for _ in range(4000))
    split = f"{A.year}-07-01"                  # halves: Apr-Jun / Jul-Sep (2026), H1 / H2 (2024)
    h1 = [x for k, v in by.items() if k < split for x in v]
    h2 = [x for k, v in by.items() if k >= split for x in v]
    pnl = sum(p.pnl_usd for ps in res.values() for p in ps)
    m1 = st.mean(h1) if h1 else float("nan")
    m2 = st.mean(h2) if h2 else float("nan")
    txt = (f"  {label:<30}{len(rs):>4} trades {len(keys):>3} sess  win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%"
           f"  avg {st.mean(rs):+.3f}R  CI [{boots[100]:+.2f}, {boots[-101]:+.2f}]"
           f"  halves {m1:+.2f}/{m2:+.2f}  net ${pnl:>+8,.0f}")
    ok = len(rs) >= 30 and st.mean(rs) > 0 and boots[100] > 0 and m1 > 0 and m2 > 0
    return txt, ("INCONCLUSIVE" if len(rs) < 30 else "PASS" if ok else "FAIL")


def cost() -> None:
    import databento as db
    from orderflow.options import OPTION_PARENT_GROUPS
    c = db.Historical()
    op = 0.0
    prevs = sorted({p for _, p, _ in sessions()}) if P["gex"] else []
    for od in prevs:
        end = (od + timedelta(days=1)).isoformat()
        for label, syms in OPTION_PARENT_GROUPS.items():
            for s in ("definition", "statistics"):
                if not os.path.exists(f"{s}_{label.replace('.', '_')}_{od}.dbn"):
                    op += c.metadata.get_cost(dataset="GLBX.MDP3", schema=s, stype_in="parent",
                                              symbols=syms, start=od.isoformat(), end=end)
    bars = 0.0
    for sym in ("MNQ", "MES"):
        if not os.path.exists(M1.format(s=sym)):
            bars += c.metadata.get_cost(dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous",
                                        symbols=[f"{sym}.v.0"], start=P["m1"][0], end=P["m1"][1])
    if not os.path.exists(D1):
        bars += c.metadata.get_cost(dataset="GLBX.MDP3", schema="ohlcv-1d", stype_in="continuous",
                                    symbols=["MNQ.v.0"], start=P["d1"][0], end=P["d1"][1])
    print(f"{len(list(sessions()))} sessions: options ${op:.2f} + bars ${bars:.2f} = ${op + bars:.2f}")


def main() -> None:
    from orderflow.adapters import options_backfill
    from orderflow.gex import GexTracker
    from orderflow.options import OptionsEngine
    nq, nq_i = load_1m("MNQ")
    es, es_i = load_1m("MES")
    daily = load_1d()
    b15 = resample(nq, 15)
    trend15 = structure_trend(b15)
    b5 = resample(nq, 5)
    rsi5 = [(b5[i][0] + 5 * MIN, r) for i, r in enumerate(rsi_sma([b[4] for b in b5])) if r is not None]
    # 20-day median opening-range width and 1-hour RTH candle range (09:00-14:00
    # clock hours), from trading days before each session
    orw, h1r = {}, {}
    for dd in trading_days():
        seg = window(nq, nq_i, ct(dd, "08:30"), ct(dd, "08:45"))
        if len(seg) >= 10:
            orw[dd] = max(b[2] for b in seg) - min(b[3] for b in seg)
        h1 = resample(window(nq, nq_i, ct(dd, "09:00"), ct(dd, "15:00")), 60)
        if h1:
            h1r[dd] = [b[2] - b[3] for b in h1]
    daily_tr = structure_trend([(t, o, h, l, c, 0) for t, o, h, l, c in daily], minutes=1440)
    h4_tr = structure_trend(resample(nq, 240), minutes=240)
    # his oscillators: Stochastic RSI (3,3,14,14) %K on 3/5/9-min; RSI(14) on 15-min
    from research_framework import stoch_rsi
    srsi = {}
    for mins in (3, 5, 9):
        bm = resample(nq, mins)
        k, _ = stoch_rsi([b[4] for b in bm])
        srsi[mins] = [(bm[i][0] + mins * MIN, x) for i, x in enumerate(k) if x is not None]
    rsi15 = [(b15[i][0] + 15 * MIN, r) for i, r in enumerate(rsi_wilder([b[4] for b in b15])) if r is not None]
    if P.get("leads"):   # final confirmation: the two leads (+ his exact-settings versions)
        variants = {"L1": ("primary", "faithful"), "L2": ("primary", "faithful")}
    elif P["gex"]:
        variants = {"S1": ("primary", "veto", "rsi"), "S2": ("primary", "es_confirm"), "S3": ("primary", "veto")}
    else:   # confirmation: primaries unchanged + labeled exploratory variants
        variants = {"S1": ("primary", "es_lead", "his_band", "stoch", "rsi15"),
                    "S2": ("primary", "his", "his_smt", "es_retest", "stoch", "rsi15"),
                    "S3": ("primary", "lagger")}
    fns = {"S1": s1, "S2": s2, "S3": s3}
    special = {("S1", "es_lead"): lambda cx: s1_es_lead(cx),
               ("S1", "his_band"): lambda cx: s1_his_band(cx),
               ("S1", "stoch"): lambda cx: with_filter(s1, "stoch")(cx, ""),
               ("S1", "rsi15"): lambda cx: with_filter(s1, "rsi15")(cx, ""),
               ("S2", "his"): lambda cx: s2_his(cx, ""), ("S2", "his_smt"): lambda cx: s2_his(cx, "smt"),
               ("S2", "es_retest"): lambda cx: s2_es_retest(cx),
               ("S2", "stoch"): lambda cx: with_filter(s2, "stoch")(cx, ""),
               ("S2", "rsi15"): lambda cx: with_filter(s2, "rsi15")(cx, ""),
               ("S3", "lagger"): lambda cx: s3_lagger(cx),
               ("L1", "primary"): lambda cx: s2_his(cx, "inverse_band"),
               ("L2", "primary"): lambda cx: s1_his_band(cx),
               ("L1", "faithful"): lambda cx: s2_his(cx, "inverse_band_faithful"),
               ("L2", "faithful"): lambda cx: s1_his_band(cx, "faithful")}
    out = {(s, v): {} for s, vs in variants.items() for v in vs}
    for d, prev, fut in list(sessions())[:LIMIT]:
        if len(window(nq, nq_i, ct(d, "08:30"), ct(d, "15:00"))) < 300:
            print(f"{d}: skipped (no data)")
            continue
        rth = window(nq, nq_i, ct(d, "08:30"), ct(d, "15:00"))
        regimes = {}
        if P["gex"]:
            eng = OptionsEngine()
            options_backfill(eng, prev.isoformat(), schemas=("definition", "statistics"))
            tr = GexTracker(eng, fut)
            for b in rth:
                c_ = tr.update(b[0] + MIN, b[4])
                regimes[b[0] + MIN] = c_.regime if c_ else None
        prior_w = [orw[x] for x in sorted(orw) if x < d][-20:]
        prior_h = [r for x in sorted(h1r) if x < d for r in h1r[x]][-20 * 6:]
        cx = Ctx(d, prev, nq, nq_i, es, es_i, daily, trend15, rsi5,
                 lambda t, R=regimes: R.get(t), st.median(prior_w) if len(prior_w) >= 10 else None)
        cx.daily_tr, cx.h4_tr = daily_tr, h4_tr
        cx.srsi, cx.rsi15 = srsi, rsi15
        cx.h1_median = st.median(prior_h) if len(prior_h) >= 30 else None
        for s, vs in variants.items():
            for v in vs:
                f = special.get((s, v))
                out[(s, v)][d.isoformat()] = f(cx) if f else fns[s](cx, v)
        print(f"{d}: " + "  ".join(f"{s}/{v} {len(out[(s, v)][d.isoformat()])}" for s, v in out), flush=True)

    print(f"\n{len({k for r in out.values() for k in r})} sessions")
    names = {"S1": "S1 VWAP-band reversal", "S2": "S2 ORB three-mode", "S3": "S3 ES/NQ SMT divergence",
             "L1": "L1 inverse ORB + VWAP band hit (final confirmation)",
             "L2": "L2 his exact band rule (final confirmation)"}
    verdicts = {}
    for s, vs in variants.items():
        print(f"\n{names[s]}")
        for v in vs:
            txt, verdict = summary(out[(s, v)], v + (" (pre-registered)" if v == "primary" else ""))
            print(txt)
            if v == "primary":
                verdicts[s] = verdict
        for reg in ("short", "long"):
            sub = {k: [p for p in ps if p.tag.endswith("|" + reg)] for k, ps in out[(s, "primary")].items()}
            print(summary(sub, f"primary / {reg} gamma")[0])
        if s == "S2":
            for v in [x for x in vs if x in ("primary", "his", "his_smt")]:
                for mode in ("standard", "predictive", "inverse"):
                    sub = {k: [p for p in ps if p.tag.startswith(mode)] for k, ps in out[(s, v)].items()}
                    print(summary(sub, f"{v} / {mode}")[0])
            if (s, "his") in out:
                for band in ("inverse:band", "inverse:noband"):
                    sub = {k: [p for p in ps if p.tag.startswith(band)] for k, ps in out[(s, "his")].items()}
                    print(summary(sub, f"his / {band} (VWAP band at extreme)")[0])
    print(f"\nVERDICTS ({'confirmation' if not P['gex'] else 'pre-registered'} bar, primaries only): "
          + "  ".join(f"{s} {v}" for s, v in verdicts.items()))
    if not P["gex"]:
        print("(every non-primary line is EXPLORATORY: labeled, no verdict; S3 primary failed on 2026 and is "
              "shown for information; any exploratory winner needs its own fresh test, e.g. on 2023)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", action="store_true")
    ap.add_argument("--period", choices=sorted(PERIODS), default="2026")
    ap.add_argument("--limit", type=int, default=None, help="first N sessions only (sanity checks)")
    a = ap.parse_args()
    use_period(a.period)
    LIMIT = a.limit
    cost() if a.cost else main()
