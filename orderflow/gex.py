"""Gamma exposure (GEX) for NQ/MNQ options, built on OptionsEngine state.

INPUTS (all from the option subscriptions already ingested):
  * OI per contract           -- OpenInterest.oi (yesterday's cleared OI)
  * option prices             -- OpenInterest.settlement (newest ref date)
  * forward per future        -- put-call parity on those same settlements,
                                 so IV and forward are mutually consistent
                                 and no futures feed is needed to build
  * live futures price        -- passed in by the caller (e.g. MNQ bar close)

METHOD:
  Black-76 (options on futures). NQ quarterly options are American-style;
  for the OTM options used to back out IV the early-exercise premium is
  negligible, so European Black-76 is used throughout.
  IV per (future, expiry, strike) comes from the OTM side (call K >= F,
  put K < F) and is shared by the call and put at that strike; strikes
  whose OTM price is below `min_price` (noisy tick-level quotes) get IV
  interpolated linearly in strike within the expiry, flat beyond the ends.
  IV is fixed at build time; gamma is recomputed at any scenario price
  (sticky-strike), which is what profile() / flip use.

GEX CONVENTION (an ASSUMPTION, not data -- the usual "naive" dealer model):
  dealers are LONG calls and SHORT puts, so call GEX is +, put GEX is -.
      GEX$ per 1% move = gamma * OI * multiplier * F^2 * 0.01
  i.e. the dollar change in dealer delta for a 1% move in the future.
  Uses real multipliers (20 NQ, 2 MNQ), so NQ and MNQ add in dollars.

PRICE LEVELS: options on different futures (NQZ5, NQH6, ...) are mapped to
the reference future's price space via the parity basis, so a strike on
NQH6 appears at K - (F_H6 - F_ref). Scenario prices move every future by
the same number of points.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from orderflow.core import NS
from orderflow.options import OptionsEngine, ct_date, full_future, nq_future

YEAR_NS = 365 * 86_400 * NS
MIN_T_YEARS = 5 / (365 * 24 * 60)        # floor: 5 minutes to expiry


# ---------------------------------------------------------------- Black-76

def _norm_cdf(x: np.ndarray) -> np.ndarray:
    """Abramowitz-Stegun 7.1.26 via erf (|error| < 1.5e-7). No scipy needed."""
    z = np.abs(x) / np.sqrt(2.0)
    t = 1.0 / (1.0 + 0.3275911 * z)
    poly = t * (0.254829592 + t * (-0.284496736 + t * (1.421413741
                + t * (-1.453152027 + t * 1.061405429))))
    erf = 1.0 - poly * np.exp(-z * z)
    return 0.5 * (1.0 + np.sign(x) * erf)


def _norm_pdf(x: np.ndarray) -> np.ndarray:
    return np.exp(-0.5 * x * x) / np.sqrt(2.0 * np.pi)


def black76(F, K, T, sigma, r, is_call):
    F, K, T, sigma = map(np.asarray, (F, K, T, sigma))
    sd = sigma * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    df = np.exp(-r * T)
    call = df * (F * _norm_cdf(d1) - K * _norm_cdf(d2))
    put = df * (K * _norm_cdf(-d2) - F * _norm_cdf(-d1))
    return np.where(is_call, call, put)


def black76_gamma(F, K, T, sigma, r):
    """d2V/dF2 per 1 unit of the future (same for calls and puts)."""
    F, K, T, sigma = map(np.asarray, (F, K, T, sigma))
    sd = sigma * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * sd * sd) / sd
    return np.exp(-r * T) * _norm_pdf(d1) / (F * sd)


def implied_vol(price, F, K, T, r, is_call, lo=0.005, hi=5.0, iters=80):
    """Vectorized bisection. NaN where the price is outside the no-arbitrage
    bounds (below discounted intrinsic or above the sigma=hi price)."""
    price, F, K, T = map(lambda a: np.asarray(a, dtype=float), (price, F, K, T))
    is_call = np.asarray(is_call, dtype=bool)
    lo_a = np.full(price.shape, lo)
    hi_a = np.full(price.shape, hi)
    p_lo = black76(F, K, T, lo_a, r, is_call)
    p_hi = black76(F, K, T, hi_a, r, is_call)
    ok = (price > p_lo) & (price < p_hi)
    for _ in range(iters):
        mid = 0.5 * (lo_a + hi_a)
        above = black76(F, K, T, mid, r, is_call) > price
        hi_a = np.where(above, mid, hi_a)
        lo_a = np.where(above, lo_a, mid)
    return np.where(ok, 0.5 * (lo_a + hi_a), np.nan)


# ---------------------------------------------------------------- model

@dataclass
class ExpiryForward:
    future: str
    expiry: date
    forward: float
    atm_strike: float
    strikes_used: int


class GexModel:
    """Frozen snapshot of IV / OI per contract. Build once per session (after
    the settlements + OI arrive), then query at live prices. Queries take an
    optional `now_ns`: time to expiry is recomputed from it (contracts that
    have expired by then drop out), which matters for 0DTE intraday."""

    def __init__(self, engine: OptionsEngine, as_of_ns: int, r: float = 0.04,
                 min_price: float = 0.25, ref_future: str | None = None) -> None:
        self.as_of_ns = as_of_ns
        self.r = r
        reg, oi = engine.registry, engine.oi

        rows = []           # every unexpired contract with a settlement
        with engine.lock:   # the live options thread mutates these dicts
            self.oi_version = oi.version
            for iid, px in oi.settlement.items():
                c = reg.contracts.get(iid)
                # CME publishes 0.0 settles on some strikes (both C and P):
                # not a price -- treat as missing
                if c is None or px <= 0:
                    continue
                T = (c.expiration - as_of_ns) / YEAR_NS
                if T <= 0:
                    continue
                rows.append((iid, c.future, c.expiry_date, c.strike, c.cp == "C",
                             max(T, MIN_T_YEARS), px, oi.oi.get(iid, 0), c.multiplier,
                             c.expiration))
            self.settlement_dates = sorted(set(oi.settlement_date.values()))
            self.oi_dates = sorted(set(oi.ref_date.values()))
        if not rows:
            raise ValueError("no unexpired contracts with settlement prices")
        (self.iid, self.future, self.expiry, self.strike, self.is_call,
         self.T, self.price, self.oi, self.mult, self.exp_ns) = (np.array(col) for col in zip(*rows))

        self.expiry_forwards = self._parity_forwards()
        self.forwards: dict[str, float] = {}
        for fut in {ef.future for ef in self.expiry_forwards}:
            self.forwards[fut] = float(np.median(
                [ef.forward for ef in self.expiry_forwards if ef.future == fut]))
        # keep only contracts whose future has a forward
        keep = np.array([f in self.forwards for f in self.future])
        for name in ("iid", "future", "expiry", "strike", "is_call", "T", "price", "oi",
                     "mult", "exp_ns"):
            setattr(self, name, getattr(self, name)[keep])

        if ref_future is None:      # future of the nearest expiry = front month
            ref_future = str(self.future[np.argmin(self.T)])
        self.ref_future = ref_future
        self.basis = np.array([self.forwards[f] - self.forwards[ref_future]
                               for f in self.future])
        self.level = self.strike - self.basis          # strike in ref-future terms
        self.F0 = np.array([self.forwards[f] for f in self.future])
        self.iv = self._implied_vols(min_price)
        # only these contribute; queries compute on this subset (~1/3 of rows)
        self._active = np.flatnonzero(~np.isnan(self.iv) & (self.oi > 0))

    # -- build steps ----------------------------------------------------

    def _parity_forwards(self) -> list[ExpiryForward]:
        """Per (future, expiry): F_k = K + e^{rT}(C - P) for every strike
        with both settles, then the mean F_k of the 3 strikes nearest the
        MEDIAN F_k. Robust to bad pairs -- ranking by smallest |C - P|
        instead let one bogus pair (e.g. C = P = 0.0 on a far strike, seen
        on real 2025-11-13 data) set the forward thousands of points off."""
        out = []
        groups: dict[tuple, dict[float, dict[bool, tuple[float, float]]]] = {}
        for fut, exp, k, call, T, px in zip(self.future, self.expiry, self.strike,
                                            self.is_call, self.T, self.price):
            groups.setdefault((fut, exp), {}).setdefault(k, {})[bool(call)] = (px, T)
        for (fut, exp), by_k in groups.items():
            fk = [(k, k + np.exp(self.r * v[True][1]) * (v[True][0] - v[False][0]))
                  for k, v in by_k.items() if True in v and False in v]
            if not fk:
                continue
            med = float(np.median([f for _, f in fk]))
            near = sorted(fk, key=lambda kf: abs(kf[0] - med))[:3]
            fwd = float(np.mean([f for _, f in near]))
            out.append(ExpiryForward(str(fut), exp, fwd, near[0][0], len(near)))
        return out

    def _implied_vols(self, min_price: float) -> np.ndarray:
        otm = np.where(self.is_call, self.strike >= self.F0, self.strike < self.F0)
        raw = implied_vol(self.price, self.F0, self.strike, self.T, self.r, self.is_call)
        raw = np.where(otm & (self.price >= min_price), raw, np.nan)
        iv = np.full(self.strike.shape, np.nan)
        keys = list(zip(self.future, self.expiry))
        for key in set(keys):
            idx = np.array([i for i, k in enumerate(keys) if k == key])
            good = idx[~np.isnan(raw[idx])]
            if len(good) == 0:
                continue
            # one IV per strike (from the OTM side), then interpolate the rest
            ks, order = np.unique(self.strike[good], return_index=True)
            iv[idx] = np.interp(self.strike[idx], ks, raw[good][order])
        self.raw_iv = raw
        return iv

    # -- queries --------------------------------------------------------

    @property
    def ref_forward(self) -> float:
        return self.forwards[self.ref_future]

    def to_ref(self, price: float, future: str) -> float:
        """A price quoted in `future` (e.g. 'NQH6' or 'MNQZ5') expressed in
        reference-future terms, via the settlement parity basis."""
        f = nq_future(future)
        if f not in self.forwards:
            raise KeyError(f"no forward for {future}; model has {sorted(self.forwards)}")
        return price - (self.forwards[f] - self.ref_forward)

    def _select(self, now_ns: int | None, max_dte: int | None):
        """Active contract indices and their time to expiry at `now_ns`."""
        a = self._active
        if max_dte is not None:
            a = a[self._dte_mask(max_dte, now_ns)[a]]
        if now_ns is None:
            return a, self.T[a]
        T = (self.exp_ns[a] - now_ns) / YEAR_NS
        live = T > 0
        return a[live], np.maximum(T[live], MIN_T_YEARS)

    def _gex_at(self, a, Ta, F, call_sign, put_sign):
        g = black76_gamma(F, self.strike[a], Ta, self.iv[a], self.r)
        sign = np.where(self.is_call[a], call_sign, put_sign)
        return sign * g * self.oi[a] * self.mult[a] * F * F * 0.01

    def gex(self, ref_price: float | None = None, now_ns: int | None = None,
            call_sign: float = 1.0, put_sign: float = -1.0,
            max_dte: int | None = None) -> np.ndarray:
        """Per-contract GEX ($ per 1% move), full-length array (0 for
        inactive rows), with the reference future at `ref_price` (default:
        its settlement-implied forward) and time to expiry at `now_ns`
        (default: the build time)."""
        shift = 0.0 if ref_price is None else ref_price - self.ref_forward
        a, Ta = self._select(now_ns, max_dte)
        out = np.zeros(self.strike.shape)
        out[a] = self._gex_at(a, Ta, self.F0[a] + shift, call_sign, put_sign)
        return out

    def by_level(self, ref_price: float | None = None, bucket: float = 0.0,
                 max_dte: int | None = None,
                 now_ns: int | None = None) -> dict[float, tuple[float, float]]:
        """{level: (call_gex, put_gex)} in ref-future price terms. `bucket`
        > 0 rounds levels to that many points (e.g. 25/50 for 10-pt weeklies)."""
        a, _ = self._select(now_ns, max_dte)
        g = self.gex(ref_price, now_ns, max_dte=max_dte)
        lv = np.round(self.level / bucket) * bucket if bucket else self.level
        out: dict[float, list[float]] = {}
        for L, c, v in zip(lv[a], self.is_call[a], g[a]):
            cell = out.setdefault(float(L), [0.0, 0.0])
            cell[0 if c else 1] += float(v)
        return {k: (v[0], v[1]) for k, v in sorted(out.items())}

    def profile(self, lo: float, hi: float, step: float, max_dte: int | None = None,
                now_ns: int | None = None) -> list[tuple[float, float]]:
        """Total GEX at each reference price in [lo, hi] (vectorized)."""
        prices = np.arange(lo, hi + step / 2, step)
        a, Ta = self._select(now_ns, max_dte)
        if len(a) == 0:
            return [(float(p), 0.0) for p in prices]
        F = self.F0[a][None, :] + (prices - self.ref_forward)[:, None]
        tot = self._gex_at(a, Ta[None, :], F, 1.0, -1.0).sum(axis=1)
        return list(zip(prices.tolist(), tot.tolist()))

    def zero_gamma(self, around: float | None = None, width_pct: float = 0.08,
                   step: float = 5.0, max_dte: int | None = None,
                   now_ns: int | None = None) -> float | None:
        """Price where total GEX changes sign, nearest to `around`
        (linear interpolation on a `step` grid). None if no crossing."""
        c = around if around is not None else self.ref_forward
        prof = self.profile(c * (1 - width_pct), c * (1 + width_pct), step, max_dte, now_ns)
        crossings = []
        for (p0, g0), (p1, g1) in zip(prof, prof[1:]):
            if g0 != 0 and g1 != 0 and (g0 < 0) != (g1 < 0):
                crossings.append(p0 + (p1 - p0) * (0 - g0) / (g1 - g0))
        return min(crossings, key=lambda p: abs(p - c)) if crossings else None

    def walls(self, ref_price: float | None = None, bucket: float = 0.0,
              max_dte: int | None = None,
              now_ns: int | None = None) -> tuple[float | None, float | None]:
        """(call wall, put wall): levels with the largest call GEX and the
        largest-magnitude put GEX."""
        lv = self.by_level(ref_price, bucket, max_dte, now_ns)
        if not lv:
            return None, None
        call = max(lv, key=lambda k: lv[k][0])
        put = min(lv, key=lambda k: lv[k][1])
        return call, put

    def atm_iv(self, now_ns: int | None = None, min_hours: float = 12.0,
               future: str | None = None) -> tuple[float, date] | None:
        """(ATM implied vol, expiry) of the NEAREST expiry on `future`
        (default: the reference future) with at least `min_hours` left --
        with daily weeklies this is the overnight-style vol. ATM = the strike
        nearest the forward; IV averaged over its call and put."""
        fut = full_future(future) if future else self.ref_future
        now = self.as_of_ns if now_ns is None else now_ns
        left = (self.exp_ns - now) / (3600 * NS)
        sel = (self.future == fut) & (left >= min_hours) & ~np.isnan(self.iv)
        if not sel.any():
            return None
        e0 = self.exp_ns[sel].min()
        s2 = sel & (self.exp_ns == e0)
        k = self.strike[s2][np.argmin(np.abs(self.strike[s2] - self.forwards[fut]))]
        return float(np.mean(self.iv[s2 & (self.strike == k)])), self.expiry[s2][0]

    def expected_move(self, price: float, now_ns: int | None = None, hours: float = 24.0,
                      min_hours: float = 12.0) -> float | None:
        """1-sigma move over `hours` implied by atm_iv (price x IV x sqrt(t))."""
        a = self.atm_iv(now_ns, min_hours)
        return None if a is None else price * a[0] * (hours / (365 * 24)) ** 0.5

    def _dte_mask(self, max_dte: int | None, now_ns: int | None = None) -> np.ndarray:
        if max_dte is None:
            return np.ones(self.strike.shape, dtype=bool)
        today = ct_date(self.as_of_ns if now_ns is None else now_ns)
        return np.array([(e - today).days <= max_dte for e in self.expiry])


# ---------------------------------------------------------------- per-bar context

@dataclass(slots=True)
class GexContext:
    ts: int                        # unix ns of the bar / price
    price: float                   # traded future's price
    ref_price: float               # same price in the model's reference future
    total_gex: float               # $ per 1%, all expiries, at ref_price
    near_gex: float                # $ per 1%, expiries <= near_dte days
    zero_gamma: float | None       # ref-future terms (refreshed, not per bar)
    call_wall: float | None
    put_wall: float | None
    settlement_date: date | None   # newest settlement the model was built on
    oi_date: date | None           # newest OI reference date
    atm_iv: float | None = None    # nearest-expiry ATM IV (>= 12h left)
    atm_iv_expiry: date | None = None
    expected_move_24h: float | None = None   # 1-sigma, price units

    @property
    def regime(self) -> str:
        """'long' gamma (dealers dampen moves) / 'short' (dealers amplify)."""
        return "long" if self.total_gex >= 0 else "short"

    @property
    def dist_to_flip(self) -> float | None:
        return None if self.zero_gamma is None else self.ref_price - self.zero_gamma


class GexTracker:
    """Keeps a GexModel current against a live OptionsEngine and turns each
    futures price into a GexContext.

      * (re)builds when new OI / settlements have arrived AND the batch has
        been quiet for `settle_quiet_s` (CME sends OI in one burst at
        ~23:09 CT and ~08:52 CT, settlements ~15:05 CT)
      * total/near GEX at the current price: every update (cheap)
      * zero gamma + walls: every `refresh_s`, since with fixed IVs they only
        move through time decay
    `future` is the traded contract, e.g. 'MNQZ5' (mapped to NQZ5)."""

    def __init__(self, engine: OptionsEngine, future: str, r: float = 0.04,
                 bucket: float = 50.0, near_dte: int = 7, refresh_s: float = 900,
                 settle_quiet_s: float = 30, min_price: float = 0.25,
                 step: float = 5.0) -> None:
        """Defaults are NQ-scaled (index points). Other products need their
        own: see TRACKER_PARAMS (e.g. euro FX: prices ~0.01, 0.005 strikes)."""
        self.engine = engine
        self.min_price, self.step = min_price, step
        self.future = future
        self.r, self.bucket, self.near_dte = r, bucket, near_dte
        self.refresh_ns = int(refresh_s * NS)
        self.quiet_ns = int(settle_quiet_s * NS)
        self.model: GexModel | None = None
        self.builds = 0
        self._tried_version = -1
        self._levels_ts: int | None = None
        self._levels: tuple = (None, None, None)

    def _maybe_build(self, ts: int) -> None:
        oi = self.engine.oi
        version = oi.version
        if version == self._tried_version:
            return
        if oi.last_update_ns and ts - oi.last_update_ns < self.quiet_ns:
            return                                  # burst still arriving
        self._tried_version = version               # one attempt per data version
        try:
            m = GexModel(self.engine, ts, r=self.r, min_price=self.min_price,
                         ref_future=nq_future(self.future))
            m.to_ref(0.0, self.future)              # traded future must be priced
        except (ValueError, KeyError):
            return                                  # not enough data yet
        self.model, self._levels_ts = m, None
        self.builds += 1

    def update(self, ts: int, price: float) -> GexContext | None:
        self._maybe_build(ts)
        m = self.model
        if m is None:
            return None
        ref = m.to_ref(price, self.future)
        if self._levels_ts is None or ts - self._levels_ts >= self.refresh_ns:
            zg = m.zero_gamma(around=ref, step=self.step, now_ns=ts)
            # at the CURRENT price: per-strike gamma depends on where F is
            cw, pw = m.walls(ref, bucket=self.bucket, now_ns=ts)
            iv = m.atm_iv(ts)
            self._levels, self._levels_ts = (zg, cw, pw, iv), ts
        zg, cw, pw, iv = self._levels
        return GexContext(
            ts, price, ref,
            float(m.gex(ref, ts).sum()),
            float(m.gex(ref, ts, max_dte=self.near_dte).sum()),
            zg, cw, pw,
            m.settlement_dates[-1] if m.settlement_dates else None,
            m.oi_dates[-1] if m.oi_dates else None,
            iv[0] if iv else None, iv[1] if iv else None,
            price * iv[0] * (1 / 365) ** 0.5 if iv else None,
        )


# Per-product tracker settings: option price floor for IV, zero-gamma grid
# step and wall bucket, all in that product's price units.
TRACKER_PARAMS: dict[str, dict] = {
    "MNQ": dict(min_price=0.25, step=5.0, bucket=50.0),       # index points
    "M6E": dict(min_price=0.0002, step=0.0005, bucket=0.005),  # USD per EUR
}
