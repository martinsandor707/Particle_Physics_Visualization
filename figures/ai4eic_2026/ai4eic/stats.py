"""Statistics of the AI4EIC figures (plan §4): σ68 and its intervals, the bootstraps, the constrained fit, the bins
and the cross-fitted energy-sum calibration.

**One resolution estimator on every slide.** σ68(v) = (q84 − q16)/2 of the finite values, with type-7 quantiles at
exactly 0.16 and 0.84: Tamás's ``v3_classic.sigma68`` (``np.quantile(x, [0.16, 0.84])``). Applied to p̂/p − 1, it is
the σ/E of slide 6's right plot and table. The median response, median(p̂/p) − 1, travels beside it, because σ68 does
not show a bias.

**Gates (CLAUDE.md).** A value is reported from N = 2 and flagged weak below N = 20; an interval, a drawn mark and a
fit need N ≥ 20 (:data:`MIN_N`).

**Intervals.** Every interval is the 95% percentile interval of bootstrap replicates, with the replicates' SD
(ddof = 1) as the standard error:

- de-duplicated single showers, which are independent: calosrv's exact bootstrap of the type-7 quantiles
  (``robust_width.bootstrap_quantiles``), :data:`EXACT_REPLICATES` replicates, seed :data:`SEED`;
- anything that mixes the two showers of a pair (split deposits, split centroids, slide 15's ratios), or a ratio of
  two series measured on the same showers: :func:`cluster_quantiles`, the bootstrap that resamples clusters (pairs,
  or single showers for a paired i.i.d. ratio) with replacement, :data:`CLUSTER_REPLICATES` resamples. Every series
  of one call shares each resample, so a ratio's replicate is the ratio of the series' replicates. Ê_A − E_A =
  −(Ê_B − E_B), so the two showers of a pair are not independent and an i.i.d. bootstrap would be too narrow.
- **pairs that share showers** (every pair statistic: the v3 test pairs are built from a pool of test showers, about
  two pairs per shower, many more for the showers that make the high-overlap pairs): the *two-way* bootstrap
  (``showers=``). Pairs are dyads of showers, and two pairs that share a shower covary, which resampling pairs
  misses. A second set of B replicates resamples the showers instead (the pigeonhole bootstrap: each shower drawn
  with replacement, each pair weighted by the product of its two showers' draws), and :func:`summarise` takes the
  dyadic-robust variance V = max(V_pig − 2·V_pair, V_pair) (Fafchamps & Gubert 2007; Aronow, Samii & Assenova
  2015; the pigeonhole set: Owen 2007), widening the pair bootstrap's percentile interval about the value by
  √(V/V_pair). On simulated pairs with reused showers (README), the pair bootstrap alone gave 0.09–0.47 of the
  true variance wherever a shower's own properties shape its pairs' values, and this estimator 0.84–1.34 in every
  case tried. The η jackknife does the same with shower groups (:func:`jackknife`).

**The fit** (:func:`fit_resolution`). σ/E = a/√E ⊕ b with a², b² ≥ 0, fitted in z = (σ/E)² against u = 1/E, as
calosrv's ``fit_quadrature`` is, at weights se_z = 2κŷ² refitted at the model value, by exact weighted non-negative
least squares: the faces {a, b free}, {a held at 0} and {b held at 0} are solved at the same weights in the same z
space, the feasible face of least weighted SSR wins, and a tie (``NOISE_TIE_RTOL`` of Σwz²) goes to fewer free
terms. That is ``wls_noise``'s rule on the two columns (u, 1), built from calosrv's own ``_solve_face``, ``_iterate``
and ``_finish``, so ν = n − (free terms), the PDG scale factor S and the misfit rule (S > 5) are calosrv's. κ follows
the dashboard's pooled law (:func:`pooled_scale`): κ_k = c/√N_k with c the median of √N·(SE/value) over the fitted
bins, so a bin's own error never weights it.

**The energy-sum calibration** (:class:`Calibration`). Tamás's ``evis`` rule: the median ln p in quantile bins of
ln E, joined by linear interpolation. Two changes, both disclosed: the bin count is min(400, max(20, N/50)) so a
small sample does not fit noise (Tamás: 400 on the 2M training split), and beyond the end bins ln p̂ continues with
slope 1 (a constant response) where ``np.interp`` would clamp. The tables hold no training split, so the calibration
is cross-fitted on the de-duplicated test showers (:func:`cross_fit`): two folds by shower key, each shower
calibrated by the fold it is not in.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterator, Sequence

import numpy as np

from calosrv.stats import resolution_fit as rfit
from calosrv.stats import robust_width
from calosrv.stats.gaussian import t_quantile_975

# ------------------------------------------------------------------------------------------------ constants --

#: Tamás's σ68 quantiles (``v3_classic.sigma68``), exactly.
SIGMA68_PROBS: tuple[float, float] = (0.16, 0.84)
#: The quantiles every resolution call draws: q16, the median, q84.
RESOLUTION_PROBS: tuple[float, float, float] = (0.16, 0.50, 0.84)
#: Containment probability of the position radius R68.
R68_PROB = 0.68

#: The robust floor: intervals, drawn marks and fits.
MIN_N = 20
#: The smallest sample whose value is reported (flagged weak below MIN_N).
MIN_REPORT_N = 2

EXACT_REPLICATES = 2000
CLUSTER_REPLICATES = 1000
SEED = 42
LEVEL = 0.95
#: An interval is withheld when more than this share of its replicates is undefined (calosrv's 2.5% rule).
MAX_UNDEFINED_SHARE = 0.025
#: Appended to a call's seed for its pigeonhole set (the shower draws of the two-way bootstrap).
PIGEONHOLE_SEED_TAG = 99

#: A relative SE below this is tied replicates, not a sampling error: no fit weight (calosrv's ``KAPPA_FLOOR``).
KAPPA_FLOOR = robust_width.KAPPA_FLOOR

#: Momentum bins (GeV/c) of the single-shower figures, [lo, lo + 5) for lo = 5 … 75, p = 80 in the top bin.
P_EDGES = np.arange(5.0, 85.0, 5.0)
#: Slide 12's bins keep 0–5 too.
P_EDGES_FROM_0 = np.arange(0.0, 85.0, 5.0)
#: Bins from here up are the training range's edge: shaded, never fitted, never summarised.
TRAINING_EDGE_GEV = 70.0

#: The calibration's bins: min(CAL_MAX_BINS, max(CAL_MIN_BINS, N // CAL_SHOWERS_PER_BIN)).
CAL_MAX_BINS, CAL_MIN_BINS, CAL_SHOWERS_PER_BIN = 400, 20, 50


# ---------------------------------------------------------------------------------------------- quantiles --

def finite(values) -> np.ndarray:
    a = np.asarray(values, dtype=np.float64).ravel()
    return a[np.isfinite(a)]


def sigma68(values) -> float:
    """(q84 − q16)/2 of the finite values, type-7 (NaN below two values)."""
    x = finite(values)
    if x.size < MIN_REPORT_N:
        return math.nan
    q16, q84 = np.quantile(x, SIGMA68_PROBS)
    return float(q84 - q16) / 2.0


def weighted_quantiles(v_sorted: np.ndarray, weights: np.ndarray, probs: Sequence[float]) -> np.ndarray:
    """Type-7 quantiles of the multiset that repeats ``v_sorted[j]`` ``weights[r, j]`` times, for every row r.

    ``v_sorted`` (m,) ascending and finite; ``weights`` (R, m) non-negative integers. Returns (R, len(probs)), NaN
    where a row's weights sum to 0. Exactly ``np.quantile`` of the expanded row: with M the row's total, the rank
    h = (M − 1)p + 1 (1-based) interpolates between the elements of ranks ⌊h⌋ and min(⌊h⌋ + 1, M), the element of
    rank k being the first j whose cumulative weight reaches k.
    """
    w = np.asarray(weights, dtype=np.int64)
    R, m = w.shape
    out = np.full((R, len(probs)), np.nan)
    if m == 0:
        return out
    cum = np.cumsum(w, axis=1)
    total = cum[:, -1]
    ok = total > 0
    if not ok.any():
        return out
    # One sorted search over all rows: row r's cumulative weights are offset by r·(top + 1), so they stay ordered.
    top = int(total.max())
    offset = (np.arange(R, dtype=np.int64) * (top + 1))[:, None]
    flat = (cum + offset).ravel()
    base = np.arange(R, dtype=np.int64) * m
    for i, p in enumerate(probs):
        # numpy's 'linear' virtual index (M − 1)·p, so the ranks and weight are np.quantile's own.
        g = (total - 1).astype(np.float64) * float(p)
        lo0 = np.floor(g)
        frac = g - lo0
        lo = lo0.astype(np.int64) + 1
        hi = np.minimum(lo + 1, total)
        j_lo = np.searchsorted(flat, lo + offset[:, 0], side="left") - base
        j_hi = np.searchsorted(flat, hi + offset[:, 0], side="left") - base
        j_lo = np.clip(j_lo, 0, m - 1)
        j_hi = np.clip(j_hi, 0, m - 1)
        q = v_sorted[j_lo] + frac * (v_sorted[j_hi] - v_sorted[j_lo])
        out[:, i] = np.where(ok, q, np.nan)
    return out


# ------------------------------------------------------------------------------------------------ estimates --

@dataclass(frozen=True)
class Estimate:
    """One reported number: its value, 95% interval and bootstrap SE (both from N ≥ 20), N and how it was made.

    ``n_clusters`` is set where pairs were resampled (the cluster bootstrap): the number of pairs holding the ``n``
    values. Such an estimate is gated by its pairs, the independent units, not by its showers.
    """

    value: float | None
    lo: float | None = None
    hi: float | None = None
    se: float | None = None
    n: int = 0
    method: str = ""
    n_clusters: int | None = None
    #: Where the pairs share showers: the factor √(V/V_pair) by which the dyadic-robust variance widened the
    #: pair bootstrap's interval (:func:`summarise`), None where it does not apply.
    inflation: float | None = None

    @property
    def n_gate(self) -> int:
        """The count the gates read: the pairs where pairs were resampled, else N."""
        return self.n if self.n_clusters is None else self.n_clusters

    @property
    def weak(self) -> bool:
        return self.n_gate < MIN_N

    @property
    def drawable(self) -> bool:
        """A mark may be drawn: N ≥ 20 and a value."""
        return self.value is not None and not self.weak

    @property
    def kappa(self) -> float | None:
        """The relative SE, SE/value; None without both or when it is below the tie floor."""
        if self.se is None or self.value is None or not self.value > 0:
            return None
        k = self.se / self.value
        return k if k >= KAPPA_FLOOR else None

    def scaled(self, factor: float) -> "Estimate":
        f = float(factor)
        sc = (lambda v: None if v is None else v * f)
        lo, hi = sc(self.lo), sc(self.hi)
        if f < 0 and lo is not None:
            lo, hi = hi, lo
        return Estimate(sc(self.value), lo, hi, None if self.se is None else self.se * abs(f), self.n, self.method,
                        self.n_clusters, self.inflation)

    def as_dict(self) -> dict:
        d = {"value": self.value, "lo": self.lo, "hi": self.hi, "se": self.se, "n": self.n,
             "n_pairs": self.n_clusters, "weak": self.weak, "method": self.method}
        if self.inflation is not None:
            d["dyadic_inflation"] = self.inflation
        return d


def _replicate_sets(replicates, two_way: bool) -> list[np.ndarray]:
    r = np.asarray(replicates, dtype=np.float64).ravel()
    if not two_way:
        return [r]
    if r.size % 2:
        raise ValueError(f"a two-way replicate set has the pair and the pigeonhole halves: {r.size} is odd")
    h = r.size // 2
    return [r[:h], r[h:]]


def summarise(value: float | None, replicates: np.ndarray | None, n: int, method: str,
              n_clusters: int | None = None, *, two_way: bool = False) -> Estimate:
    """An Estimate from a point value and its bootstrap replicates.

    A value from 2, an interval from 20, counted in pairs when ``n_clusters`` is given (the cluster bootstrap), else
    in N. The interval is the 95% percentile interval of the finite replicates; it is withheld when more than
    :data:`MAX_UNDEFINED_SHARE` of them are undefined, since the defined ones would then condition it.

    ``two_way``: the replicates are a two-way set (:func:`cluster_quantiles` or :func:`cluster_means` with
    ``showers``): the first half resamples pairs, the second is the pigeonhole bootstrap over showers. Pairs that share
    a shower covary, and the dyadic-robust variance V = max(V_pig − 2·V_pair, V_pair) counts that covariance (the pair
    bootstrap's V_pair misses it, the pigeonhole's V_pig counts every pair's own variance twice more). The interval is
    the pair bootstrap's percentile interval widened about the value by f = √(V/V_pair), so it keeps its shape; the SE
    is √V and ``inflation`` is f. Where the pair replicates are all equal and the shower ones are not, no factor can
    widen a zero-width interval, and none is given.
    """
    ncl = None if n_clusters is None else int(n_clusters)
    gate = int(n) if ncl is None else ncl
    if value is None or not np.isfinite(value) or gate < MIN_REPORT_N:
        return Estimate(None, n=int(n), method=method, n_clusters=ncl)
    if replicates is None or gate < MIN_N:
        return Estimate(float(value), n=int(n), method=method, n_clusters=ncl)
    kept = []
    for r in _replicate_sets(replicates, two_way):
        ok = np.isfinite(r)
        n_bad = int(r.size - np.count_nonzero(ok))
        bad = n_bad / r.size if r.size else 1.0
        # counted, not compared as a share: 1 − 0.975 is a hair above 0.025 in floating point
        if n_bad > MAX_UNDEFINED_SHARE * r.size + 1e-9 or int(ok.sum()) < 2:
            return Estimate(float(value), n=int(n), method=f"{method}; no interval: {100 * bad:.1f}% of the "
                            "replicates undefined", n_clusters=ncl)
        kept.append(r[ok])
    lo, hi = np.quantile(kept[0], [(1.0 - LEVEL) / 2.0, (1.0 + LEVEL) / 2.0])
    sd = float(kept[0].std(ddof=1))
    if not two_way:
        return Estimate(float(value), float(lo), float(hi), sd, int(n), method, ncl)
    v_pair, v_pig = sd * sd, float(kept[1].var(ddof=1))
    if v_pair > 0:
        v = max(v_pig - 2.0 * v_pair, v_pair)
        f = math.sqrt(v / v_pair)
    elif v_pig > 0:
        # a percentile interval of zero width cannot be widened by a factor: the pair replicates are tied while the
        # shower ones vary, so neither half describes the spread alone
        return Estimate(float(value), n=int(n), method=f"{method}; no interval: the pair replicates are all equal "
                        "while the shower replicates vary", n_clusters=ncl)
    else:
        v, f = 0.0, 1.0
    x = float(value)
    return Estimate(x, x - f * (x - float(lo)), x + f * (float(hi) - x), math.sqrt(v), int(n), method, ncl, f)


@dataclass(frozen=True)
class Resolution:
    """One bin of one series: σ68 of the residual and its median (the bias σ68 does not show)."""

    sigma68: Estimate
    median: Estimate

    @property
    def n(self) -> int:
        return self.sigma68.n

    def as_dict(self) -> dict:
        return {"sigma68": self.sigma68.as_dict(), "median": self.median.as_dict()}


def _seed_text(seed) -> str:
    return str(seed) if isinstance(seed, (int, np.integer)) else "/".join(str(int(s)) for s in seed)


def resolution_iid(residuals, seed=SEED, replicates: int = EXACT_REPLICATES) -> Resolution:
    """σ68 and the median of independent residuals (de-duplicated showers), with calosrv's exact bootstrap."""
    x = finite(residuals)
    n = int(x.size)
    method = f"exact bootstrap of the type-7 quantiles, B = {replicates:,}, seed {_seed_text(seed)}"
    if n < MIN_REPORT_N:
        return Resolution(Estimate(None, n=n, method=method), Estimate(None, n=n, method=method))
    q16, q50, q84 = np.quantile(x, RESOLUTION_PROBS)
    reps = None
    if n >= MIN_N:
        reps = robust_width.bootstrap_quantiles(x, RESOLUTION_PROBS, replicates=replicates, seed=seed)
    s_reps = None if reps is None else (reps[2] - reps[0]) / 2.0
    m_reps = None if reps is None else reps[1]
    return Resolution(summarise((q84 - q16) / 2.0, s_reps, n, method), summarise(q50, m_reps, n, method))


def quantile_iid(values, prob: float, seed=SEED, replicates: int = EXACT_REPLICATES) -> Estimate:
    """One type-7 quantile of independent values with calosrv's exact bootstrap (e.g. R68 of single showers)."""
    x = finite(values)
    n = int(x.size)
    method = f"exact bootstrap of the type-7 quantile, B = {replicates:,}, seed {_seed_text(seed)}"
    if n < MIN_REPORT_N:
        return Estimate(None, n=n, method=method)
    reps = robust_width.bootstrap_quantiles(x, (prob,), replicates=replicates, seed=seed)[0] if n >= MIN_N else None
    return summarise(float(np.quantile(x, prob)), reps, n, method)


# ---------------------------------------------------------------------------------------- cluster bootstrap --

def _cluster_index(cluster) -> tuple[np.ndarray, int]:
    c = np.asarray(cluster)
    _, inv = np.unique(c, return_inverse=True)
    return inv.astype(np.int64).ravel(), int(inv.max()) + 1 if inv.size else 0


def _seed_tuple(seed) -> tuple[int, ...]:
    return (int(seed),) if isinstance(seed, (int, np.integer)) else tuple(int(s) for s in seed)


def pigeonhole_seed(seed) -> tuple[int, ...]:
    """The seed of a call's pigeonhole set: the call's seed with :data:`PIGEONHOLE_SEED_TAG` appended."""
    return _seed_tuple(seed) + (PIGEONHOLE_SEED_TAG,)


def cluster_multiplicities(n_clusters: int, replicates: int, seed, chunk: int) -> Iterator[np.ndarray]:
    """Resamples of ``n_clusters`` clusters with replacement, as multiplicities (chunk, n_clusters) int32."""
    rng = np.random.default_rng(np.random.SeedSequence(seed))
    done = 0
    while done < replicates:
        r = min(chunk, replicates - done)
        draws = rng.integers(0, n_clusters, size=(r, n_clusters))
        flat = (draws + (np.arange(r, dtype=np.int64) * n_clusters)[:, None]).ravel()
        yield np.bincount(flat, minlength=r * n_clusters).reshape(r, n_clusters).astype(np.int32)
        done += r


def _two_way_units(showers, n_rows: int) -> tuple[np.ndarray, int]:
    """Each row's pair's two showers as indices into the distinct showers present: (n_rows, 2), and their count."""
    sh = np.asarray(showers)
    if sh.shape != (n_rows, 2):
        raise ValueError(f"showers must be (n, 2), each row's pair's two showers; got {sh.shape} for {n_rows} rows")
    sid, n_sh = _cluster_index(sh.ravel())
    return sid.reshape(n_rows, 2), n_sh


def _method(n_cl: int, n_rows: int, B: int, seed, two_way: bool) -> str:
    if not two_way:
        return (f"cluster bootstrap over {'pairs' if n_cl < n_rows else 'showers'}, B = {B:,}, "
                f"seed {_seed_text(seed)}")
    return (f"two-way bootstrap, B = {B:,} each: pairs resampled (seed {_seed_text(seed)}) and showers by the "
            f"pigeonhole bootstrap (each pair weighted by its two showers' draws, seed "
            f"{_seed_text(pigeonhole_seed(seed))}); the pair percentile interval widened to the dyadic-robust "
            "variance max(V_pig − 2·V_pair, V_pair), since pairs that share a shower covary")


def pigeonhole_weights(mult: np.ndarray, sid_rows: np.ndarray) -> np.ndarray:
    """Each row's pigeonhole weight per replicate (R, rows): the product of its pair's two showers' multiplicities.

    A pair holding one shower twice depends on that shower alone and takes its multiplicity once: squared, its weight
    would average about 2 where every other pair's averages about 1.
    """
    a, b = sid_rows[:, 0], sid_rows[:, 1]
    w = mult[:, a].copy()
    other = a != b
    w[:, other] *= mult[:, b[other]]
    return w


def _two_way_pass(plan, sid: np.ndarray, n_sh: int, B: int, seed, max_cells: int, fill) -> None:
    """The pigeonhole set: replicate b weights each row by :func:`pigeonhole_weights`."""
    chunk = max(1, min(256, max_cells // max(n_sh, 1)))
    done = 0
    for mult in cluster_multiplicities(n_sh, B, pigeonhole_seed(seed), chunk):
        r = mult.shape[0]
        for item in plan:
            fill(item, pigeonhole_weights(mult, sid[item[2]]), B + done, B + done + r)
        done += r


@dataclass
class ClusterQuantiles:
    """Type-7 quantiles per series and bin, with their cluster-bootstrap replicates.

    ``point`` (S, n_bins, P); ``replicates`` (S, n_bins, P, B), or (…, 2B) for a two-way set (``two_way``: the
    first B resample pairs, the last B are the pigeonhole bootstrap over showers; :func:`summarise` combines them);
    ``n`` (S, n_bins) the finite values; ``n_clusters`` (S, n_bins) the clusters (pairs) holding them. Replicate b
    of every series and bin comes from the same resample, so ratios and summaries across series and bins are paired:
    derive them replicate by replicate, then pass ``two_way`` to :func:`summarise`.
    """

    probs: tuple[float, ...]
    point: np.ndarray
    replicates: np.ndarray
    n: np.ndarray
    n_clusters: np.ndarray
    method: str
    extras: dict = field(default_factory=dict)
    two_way: bool = False
    n_showers: int | None = None

    def prob_index(self, p: float) -> int:
        for i, q in enumerate(self.probs):
            if abs(q - p) < 1e-12:
                return i
        raise KeyError(f"quantile {p} was not drawn (have {self.probs})")

    def quantile(self, s: int, b: int, p: float) -> Estimate:
        i = self.prob_index(p)
        return summarise(self.point[s, b, i], self.replicates[s, b, i], int(self.n[s, b]), self.method,
                         int(self.n_clusters[s, b]), two_way=self.two_way)

    def sigma68_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        """(point (S, n_bins), replicates (S, n_bins, B or 2B)) of σ68 = (q84 − q16)/2."""
        lo, hi = self.prob_index(SIGMA68_PROBS[0]), self.prob_index(SIGMA68_PROBS[1])
        return ((self.point[..., hi] - self.point[..., lo]) / 2.0,
                (self.replicates[..., hi, :] - self.replicates[..., lo, :]) / 2.0)

    def sigma68(self, s: int, b: int) -> Estimate:
        pt, reps = self.sigma68_arrays()
        return summarise(pt[s, b], reps[s, b], int(self.n[s, b]), self.method, int(self.n_clusters[s, b]),
                         two_way=self.two_way)

    def resolution(self, s: int, b: int) -> Resolution:
        return Resolution(self.sigma68(s, b), self.quantile(s, b, 0.5))


def cluster_quantiles(series: Sequence[np.ndarray], cluster: np.ndarray, bins: np.ndarray, n_bins: int,
                      probs: Sequence[float] = RESOLUTION_PROBS, *, replicates: int = CLUSTER_REPLICATES,
                      seed=SEED, max_cells: int = 4_000_000, showers: np.ndarray | None = None) -> ClusterQuantiles:
    """Type-7 quantiles of each series per bin, and their cluster bootstrap.

    ``series``: S arrays aligned with ``cluster`` (n,) and ``bins`` (n,) (−1: in no bin). A non-finite value is left
    out of its series alone. The clusters are resampled with replacement over every cluster present, whatever the
    bin, so the bins' sizes vary between replicates as they would between samples, and a summary across bins can be
    propagated replicate by replicate. With every cluster a single row (``cluster = arange(n)``) this is the ordinary
    paired bootstrap.

    ``showers`` (n, 2): each row's pair's two showers (any ids, e.g. ``Species.dyads``). The pairs then share showers
    and are not independent, so a second set of B replicates is drawn by the pigeonhole bootstrap over the showers
    present (each shower drawn with replacement, each row weighted by the product of its pair's two showers' draws,
    :func:`pigeonhole_weights`) and appended: a two-way set (``two_way``). Its first B replicates are exactly the
    pair-only call's.
    """
    vals = [np.asarray(v, dtype=np.float64).ravel() for v in series]
    bins = np.asarray(bins).astype(np.int64).ravel()
    n_rows = bins.size
    if any(v.size != n_rows for v in vals):
        raise ValueError("every series must be aligned with bins and cluster")
    cid, n_cl = _cluster_index(cluster)
    if cid.size != n_rows:
        raise ValueError("cluster must be aligned with bins")
    two_way = showers is not None
    sid, n_sh = _two_way_units(showers, n_rows) if two_way else (None, None)
    S, P, B = len(vals), len(probs), int(replicates)
    point = np.full((S, n_bins, P), np.nan)
    reps = np.full((S, n_bins, P, 2 * B if two_way else B), np.nan)
    n = np.zeros((S, n_bins), np.int64)
    ncl = np.zeros((S, n_bins), np.int64)
    plan = []
    for s, v in enumerate(vals):
        for b in range(n_bins):
            rows = np.flatnonzero((bins == b) & np.isfinite(v))
            if rows.size == 0:
                continue
            order = np.argsort(v[rows], kind="stable")
            rows = rows[order]
            n[s, b] = rows.size
            ncl[s, b] = np.unique(cid[rows]).size
            point[s, b] = np.quantile(v[rows], probs)
            plan.append((s, b, rows, v[rows]))
    method = _method(n_cl, n_rows, B, seed, two_way)
    out = ClusterQuantiles(tuple(probs), point, reps, n, ncl, method, two_way=two_way, n_showers=n_sh)
    if n_cl == 0 or not plan:
        return out

    def fill(item, w, a, z):
        s, b, _, v_sorted = item
        reps[s, b, :, a:z] = weighted_quantiles(v_sorted, w, probs).T

    chunk = max(1, min(256, max_cells // max(n_cl, 1)))
    done = 0
    for mult in cluster_multiplicities(n_cl, B, seed, chunk):
        r = mult.shape[0]
        for item in plan:
            fill(item, mult[:, cid[item[2]]], done, done + r)
        done += r
    if two_way:
        _two_way_pass(plan, sid, n_sh, B, seed, max_cells, fill)
    return out


def cluster_means(series: Sequence[np.ndarray], cluster: np.ndarray, bins: np.ndarray, n_bins: int, *,
                  replicates: int = CLUSTER_REPLICATES, seed=SEED, max_cells: int = 4_000_000,
                  showers: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Means of each series per bin and their cluster bootstrap: (point (S, n_bins), replicates (S, n_bins, B), n).

    With the same ``seed`` and clusters as :func:`cluster_quantiles`, replicate b is the same resample, so an RMSE
    (the root of a mean of squares) pairs with the quantiles of the same call's series. ``showers`` as there: the
    replicates are then a two-way set of 2B, for :func:`summarise` with ``two_way``.
    """
    vals = [np.asarray(v, dtype=np.float64).ravel() for v in series]
    bins = np.asarray(bins).astype(np.int64).ravel()
    n_rows = bins.size
    if any(v.size != n_rows for v in vals):
        raise ValueError("every series must be aligned with bins and cluster")
    cid, n_cl = _cluster_index(cluster)
    if cid.size != n_rows:
        raise ValueError("cluster must be aligned with bins")
    two_way = showers is not None
    sid, n_sh = _two_way_units(showers, n_rows) if two_way else (None, None)
    S, B = len(vals), int(replicates)
    point = np.full((S, n_bins), np.nan)
    reps = np.full((S, n_bins, 2 * B if two_way else B), np.nan)
    n = np.zeros((S, n_bins), np.int64)
    plan = []
    for s, v in enumerate(vals):
        for b in range(n_bins):
            rows = np.flatnonzero((bins == b) & np.isfinite(v))
            if rows.size == 0:
                continue
            n[s, b] = rows.size
            point[s, b] = float(v[rows].mean())
            plan.append((s, b, rows))
    if n_cl == 0 or not plan:
        return point, reps, n

    def fill(item, w, a, z):
        s, b, rows = item
        w = w.astype(np.float64)
        tot = w.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            reps[s, b, a:z] = np.where(tot > 0, (w @ vals[s][rows]) / tot, np.nan)

    chunk = max(1, min(256, max_cells // max(n_cl, 1)))
    done = 0
    for mult in cluster_multiplicities(n_cl, B, seed, chunk):
        r = mult.shape[0]
        for item in plan:
            fill(item, mult[:, cid[item[2]]], done, done + r)
        done += r
    if two_way:
        _two_way_pass(plan, sid, n_sh, B, seed, max_cells, fill)
    return point, reps, n


def _jk_variance(values: np.ndarray) -> float:
    g = values.size
    return (g - 1) / g * float(((values - values.mean()) ** 2).sum())


def jackknife(full: float | None, leave_one_out, n: int, method: str = "", touch=None) -> Estimate:
    """θ̂ with its delete-one-group jackknife: SE = √((G − 1)/G · Σ(θ₍g₎ − θ̄)²), 95% θ̂ ± t₀.₉₇₅,G−1 · SE.

    ``leave_one_out`` holds θ recomputed with each group of pairs left out in turn (``accum_oracle`` keeps G = 32
    groups); a group holding no pair of the selection gives θ̂ itself and still counts, as the jackknife over a fixed
    partition requires. Every value must be defined: where leaving a group out leaves θ undefined (it held every pair
    that mixes), the groups cannot measure θ's spread, and no interval is given (dropping that group would leave the
    others' values, identical, and a zero width). ``n`` gates as everywhere: a value from 2, an interval from 20.

    ``touch``: θ recomputed with each *shower* group left out (every pair one of whose showers is in it). Pairs that
    share a shower covary; the variance is then the dyadic-robust V = max(V_touch − V_pair, V_pair) (deleting a
    shower group removes each pair's own variance once more than deleting a pair group does, and the covariances of
    the pairs sharing a shower besides), the interval θ̂ ± t₀.₉₇₅,G−1 · √V, and ``inflation`` √(V/V_pair) (None
    where only the shower groups move θ, V_pair = 0 < V).
    """
    loo = np.asarray(leave_one_out, dtype=np.float64).ravel()
    g = int(loo.size)
    if touch is None:
        text = method or (f"delete-one-group jackknife over {g} groups of pairs, Student-t 95% interval "
                          f"(ν = {g - 1})")
    else:
        text = method or (f"delete-one-group jackknife over {g} groups of pairs and {g} groups of showers, "
                          "dyadic-robust variance max(V_showers − V_pairs, V_pairs) since pairs that share a shower "
                          f"covary, Student-t 95% interval (ν = {g - 1})")
    if full is None or not np.isfinite(full) or n < MIN_REPORT_N:
        return Estimate(None, n=int(n), method=text)
    if g < 2 or n < MIN_N:
        return Estimate(float(full), n=int(n), method=text)
    sets = [("pair", loo)]
    if touch is not None:
        t = np.asarray(touch, dtype=np.float64).ravel()
        if t.size != g:
            raise ValueError(f"{t.size} shower-group values for {g} pair groups")
        sets.append(("shower", t))
    for name, vals in sets:
        bad = int(np.count_nonzero(~np.isfinite(vals)))
        if bad:
            return Estimate(float(full), n=int(n), method=f"{text}; no interval: θ is undefined with {bad} of {g} "
                                                            f"{name} groups left out")
    v = v_pair = _jk_variance(loo)
    f = None
    if touch is not None:
        v = max(_jk_variance(sets[1][1]) - v_pair, v_pair)
        # √(V/V_pair) is undefined when only the shower groups move θ: no factor is reported then
        f = math.sqrt(v / v_pair) if v_pair > 0 else (1.0 if v == 0 else None)
    se = math.sqrt(v)
    half = t_quantile_975(g - 1) * se
    return Estimate(float(full), float(full) - half, float(full) + half, se, int(n), text, None, f)


def ratio_estimate(num_point: float, num_reps: np.ndarray, den_point: float, den_reps: np.ndarray, n: int,
                   method: str, n_clusters: int | None = None, *, two_way: bool = False) -> Estimate:
    """A paired ratio: the point ratio, and the percentile interval of the replicates' ratios.

    ``n_clusters``: the pairs behind it, when pairs were resampled (they gate it, as in :func:`summarise`);
    ``two_way``: the replicates are a two-way set (:func:`summarise`).
    """
    if not (np.isfinite(num_point) and np.isfinite(den_point) and den_point > 0):
        return Estimate(None, n=int(n), method=method, n_clusters=None if n_clusters is None else int(n_clusters))
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(den_reps > 0, num_reps / den_reps, np.nan)
    return summarise(num_point / den_point, r, n, f"paired {method}", n_clusters, two_way=two_way)


# ---------------------------------------------------------------------------------------------------- bins --

def bin_index(p, edges=P_EDGES) -> np.ndarray:
    """Bin of each momentum in [edges[k], edges[k+1]), the top edge inclusive; −1 outside or NaN (int64)."""
    e = np.asarray(edges, dtype=np.float64)
    x = np.asarray(p, dtype=np.float64)
    k = np.searchsorted(e, x, side="right") - 1
    k = np.where(x == e[-1], e.size - 2, k)
    ok = np.isfinite(x) & (x >= e[0]) & (x <= e[-1])
    return np.where(ok, k, -1).astype(np.int64)


@dataclass(frozen=True)
class BinPositions:
    """Per bin: N, x_fit = ⟨1/√p⟩ (calosrv's abscissa) and e = 1/x_fit² (where a mark sits on a linear p axis)."""

    edges: np.ndarray
    n: np.ndarray
    x_fit: np.ndarray
    e: np.ndarray

    @property
    def centres(self) -> np.ndarray:
        return 0.5 * (self.edges[:-1] + self.edges[1:])

    @property
    def lo(self) -> np.ndarray:
        return self.edges[:-1]

    def in_training_edge(self) -> np.ndarray:
        """Bins from :data:`TRAINING_EDGE_GEV` up: shaded, not fitted, not summarised."""
        return self.edges[:-1] >= TRAINING_EDGE_GEV - 1e-9


def bin_positions(p, idx, edges=P_EDGES) -> BinPositions:
    e = np.asarray(edges, dtype=np.float64)
    nb = e.size - 1
    p = np.asarray(p, dtype=np.float64)
    idx = np.asarray(idx)
    ok = (idx >= 0) & np.isfinite(p) & (p > 0)
    n = np.bincount(idx[ok], minlength=nb)[:nb]
    s = np.bincount(idx[ok], weights=1.0 / np.sqrt(p[ok]), minlength=nb)[:nb]
    with np.errstate(invalid="ignore", divide="ignore"):
        x = np.where(n > 0, s / np.maximum(n, 1), np.nan)
        pos = np.where(n > 0, 1.0 / (x * x), np.nan)
    return BinPositions(e, n, x, pos)


# ----------------------------------------------------------------------------------------------------- fit --

#: The faces of {A, B} solved, in order: both free, a held (A = 0), b held (B = 0).
QUADRATURE_FACES: tuple[tuple[int, ...], ...] = ((0, 1), (1,), (0,))
TERMS = ("a", "b")


def wls_quadrature_nn(u: np.ndarray, z: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """``(A, B)`` of ``z = A·u + B`` with A, B ≥ 0, and their covariance: calosrv's ``wls_noise`` rule on (u, 1).

    Each face is solved by its own weighted normal equations (``rfit._solve_face``); a face whose free terms are all
    positive is feasible; the feasible face of least weighted SSR wins, faces within ``NOISE_TIE_RTOL·Σwz²`` of it
    tie and the tie goes to fewer free terms. Held terms are exact zeros, with zero rows and columns in the
    covariance. ``None`` when no face is feasible.
    """
    basis = np.stack([u, np.ones_like(u)], axis=1)
    feasible = []
    for face in QUADRATURE_FACES:
        design = basis[:, face]
        solved = rfit._solve_face(design, z, w)
        if solved is None:
            continue
        theta_face, cov_face = solved
        if not bool((theta_face > 0.0).all()):
            continue
        feasible.append((float((w * (z - design @ theta_face) ** 2).sum()), face, theta_face, cov_face))
    if not feasible:
        return None
    least = min(item[0] for item in feasible)
    tie = least + rfit.NOISE_TIE_RTOL * float((w * z * z).sum())
    _, face, theta_face, cov_face = min((item for item in feasible if item[0] <= tie),
                                        key=lambda item: (len(item[1]), item[0]))
    theta = np.zeros(2)
    cov = np.zeros((2, 2))
    index = list(face)
    theta[index] = theta_face
    cov[np.ix_(index, index)] = cov_face
    return theta, cov


def fit_constrained(x, r, n, kappa) -> rfit.Fit | None:
    """σ/E = a/√E ⊕ b with a², b² ≥ 0: ``fit_quadrature``'s iteration with :func:`wls_quadrature_nn` as the solver.

    ``x`` = ⟨1/√p⟩ per bin, ``r`` the σ/E fractions, ``n`` the bins' N, ``kappa`` each bin's relative SE (the pooled
    c/√N). Returns calosrv's ``Fit`` with form ``quadrature`` (θ = (A, B), a held term exactly 0, ν = n − free).
    """
    if len(x) < rfit.MIN_POINTS[rfit.FORM_QUADRATURE]:
        return None
    x, r, n, se0, kappa = rfit._arrays(x, r, n, kappa)
    u, z = x * x, r * r
    se_z0 = 2.0 * np.abs(r) * se0
    law = rfit._se_law(n, kappa)

    def se_z(zhat: np.ndarray) -> np.ndarray:
        yhat = np.sqrt(zhat)
        return 2.0 * yhat * law(yhat)

    out = rfit._iterate(lambda t: t[0] * u + t[1], lambda w: wls_quadrature_nn(u, z, w), se_z, se_z0)
    if out is None:
        return None
    theta, cov, w, iterations, converged = out
    return rfit._finish(rfit.FORM_QUADRATURE, theta, cov, z - (theta[0] * u + theta[1]), w, iterations, converged,
                        free=int(np.count_nonzero(theta)))


@dataclass(frozen=True)
class PooledScale:
    """c = the median of √N·κ over ``n_bins`` bins; each fitted bin is weighted by se = c·ŷ/√N."""

    c: float
    n_bins: int

    def kappa(self, n) -> np.ndarray:
        return self.c / np.sqrt(np.asarray(n, dtype=np.float64))


def pooled_scale(n, kappa) -> PooledScale | None:
    """The pooled scale over the bins with a κ (``None`` entries and κ below the floor carry no weight)."""
    vals = [math.sqrt(float(nn)) * float(k) for nn, k in zip(n, kappa) if k is not None and k >= KAPPA_FLOOR]
    if not vals:
        return None
    return PooledScale(float(np.median(vals)), len(vals))


@dataclass(frozen=True)
class ResolutionFit:
    """A fitted a/√E ⊕ b, its terms in fractions (a in GeV^½), and what was fitted."""

    fit: rfit.Fit
    scale: PooledScale
    bins: tuple[int, ...]
    a: float
    se_a: float | None
    b: float
    se_b: float | None

    @property
    def held(self) -> tuple[str, ...]:
        return tuple(t for t, v in zip(TERMS, self.fit.theta) if v == 0.0)

    @property
    def misfit(self) -> bool:
        return self.fit.misfit

    @property
    def converged(self) -> bool:
        return self.fit.converged

    def predict(self, e_gev) -> np.ndarray:
        """σ/E (fraction) at the energies ``e_gev``."""
        e = np.asarray(e_gev, dtype=np.float64)
        return self.fit.predict(1.0 / np.sqrt(e))

    def as_dict(self) -> dict:
        f = self.fit
        return {"form": "a/sqrt(E) (+) b, a^2, b^2 >= 0, in z = (sigma/E)^2 against u = 1/E",
                "a_pct_sqrt_gev": 100 * self.a, "se_a_pct_sqrt_gev": None if self.se_a is None else 100 * self.se_a,
                "b_pct": 100 * self.b, "se_b_pct": None if self.se_b is None else 100 * self.se_b,
                "held": list(self.held), "chi2": f.chi2, "ndf": f.ndf, "p_value": f.p_value,
                "scale_factor_S": f.scale_factor, "misfit": f.misfit, "converged": f.converged,
                "iterations": f.iterations, "n_points": f.n_points, "bins": list(self.bins),
                "pooled_c": self.scale.c, "pooled_from_bins": self.scale.n_bins,
                "weights": "se = c * yhat / sqrt(N), c the median of sqrt(N) * SE/value over the fitted bins"}


def fit_resolution(x_fit, values: Sequence[Estimate], use=None) -> ResolutionFit | None:
    """Fit a/√E ⊕ b through the bins whose Estimate is drawable (N ≥ 20, in pairs where pairs were resampled) with a
    κ, and where ``use`` is true.

    Returns ``None`` below two such bins or when the solver finds no feasible face. A held term is exactly 0; its SE
    is ``None`` (it was not estimated). SEs are scaled by S (calosrv's ``quadrature_terms``).
    """
    x_fit = np.asarray(x_fit, dtype=np.float64)
    use = np.ones(len(values), bool) if use is None else np.asarray(use, bool)
    idx = [k for k, est in enumerate(values)
           if use[k] and est.drawable and est.value > 0 and est.kappa is not None and np.isfinite(x_fit[k])]
    if len(idx) < rfit.MIN_POINTS[rfit.FORM_QUADRATURE]:
        return None
    # The pooled law se = c·ŷ/√N counts a cluster-bootstrapped bin in pairs, the units it was resampled in.
    scale = pooled_scale([values[k].n_gate for k in idx], [values[k].kappa for k in idx])
    if scale is None:
        return None
    n = np.array([values[k].n_gate for k in idx], dtype=np.float64)
    fit = fit_constrained(x_fit[idx], [values[k].value for k in idx], n, scale.kappa(n))
    if fit is None:
        return None
    terms = rfit.quadrature_terms(fit)
    return ResolutionFit(fit, scale, tuple(idx), terms.a or 0.0, terms.se_a, terms.b or 0.0, terms.se_b)


# ---------------------------------------------------------------------------------------------- calibration --

def calibration_bins(n: int) -> int:
    return int(min(CAL_MAX_BINS, max(CAL_MIN_BINS, n // CAL_SHOWERS_PER_BIN)))


@dataclass(frozen=True)
class Calibration:
    """ln p̂ = f(ln E): Tamás's ``evis`` medians, joined linearly, continued with slope 1 beyond the end bins."""

    ln_e: np.ndarray
    ln_p: np.ndarray
    n_train: int
    n_bins: int

    def ln_p_hat(self, deposit) -> np.ndarray:
        """ln p̂ for each deposit (GeV); −inf where the deposit is ≤ 0, NaN where it is NaN."""
        d = np.asarray(deposit, dtype=np.float64)
        out = np.full(d.shape, np.nan)
        pos = np.isfinite(d) & (d > 0)
        out[np.isfinite(d) & (d <= 0)] = -np.inf
        le = np.log(d[pos])
        v = np.interp(le, self.ln_e, self.ln_p)
        lo, hi = le < self.ln_e[0], le > self.ln_e[-1]
        v[lo] = self.ln_p[0] + (le[lo] - self.ln_e[0])
        v[hi] = self.ln_p[-1] + (le[hi] - self.ln_e[-1])
        out[pos] = v
        return out

    def p_hat(self, deposit) -> np.ndarray:
        """p̂ (GeV/c); 0 where the deposit is ≤ 0 (a shower the split lost: p̂/p − 1 = −1), NaN where NaN."""
        return np.exp(self.ln_p_hat(deposit))

    def tails(self, deposit) -> tuple[int, int]:
        """Deposits below the first and above the last bin median: the slope-1 continuation."""
        d = np.asarray(deposit, dtype=np.float64)
        pos = np.isfinite(d) & (d > 0)
        le = np.log(d[pos])
        return int(np.count_nonzero(le < self.ln_e[0])), int(np.count_nonzero(le > self.ln_e[-1]))

    def as_dict(self) -> dict:
        return {"n_train": self.n_train, "n_bins": self.n_bins,
                "rule": "median ln p in quantile bins of ln E (min(400, max(20, N/50)) bins), linear "
                        "interpolation, slope 1 beyond the end bins"}


def fit_calibration(deposit, p, n_bins: int | None = None) -> Calibration:
    """Tamás's ``evis_baseline`` on the given showers (deposit > 0 and p > 0 only)."""
    d = np.asarray(deposit, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    ok = np.isfinite(d) & np.isfinite(p) & (d > 0) & (p > 0)
    x, y = np.log(d[ok]), np.log(p[ok])
    n = int(x.size)
    if n < 2 * CAL_MIN_BINS:
        raise ValueError(f"a calibration needs at least {2 * CAL_MIN_BINS} showers, got {n}")
    nq = calibration_bins(n) if n_bins is None else int(n_bins)
    edges = np.quantile(x, np.linspace(0.0, 1.0, nq + 1))
    idx = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, nq - 1)
    order = np.argsort(idx, kind="stable")
    counts = np.bincount(idx, minlength=nq)
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    xc, yc = [], []
    for k in range(nq):
        if counts[k] == 0:
            continue
        sel = order[starts[k]:starts[k] + counts[k]]
        xc.append(float(np.median(x[sel])))
        yc.append(float(np.median(y[sel])))
    xc, yc = np.asarray(xc), np.asarray(yc)
    # Equal bin medians (ties in E) would make np.interp ill-defined: merge them, averaging their ln p.
    ux, inv = np.unique(xc, return_inverse=True)
    if ux.size < xc.size:
        yc = np.bincount(inv, weights=yc) / np.bincount(inv)
        xc = ux
    return Calibration(xc, yc, n, nq)


@dataclass(frozen=True)
class CrossFit:
    """Two calibrations, f[k] fitted on fold k; a shower of fold k is calibrated by f[1 − k]."""

    f: tuple[Calibration, Calibration]

    def p_hat(self, deposit, fold) -> np.ndarray:
        d = np.asarray(deposit, dtype=np.float64)
        fold = np.asarray(fold)
        out = np.full(d.shape, np.nan)
        for k in (0, 1):
            sel = fold == k
            out[sel] = self.f[1 - k].p_hat(d[sel])
        return out

    def tails(self, deposit, fold) -> tuple[int, int]:
        d = np.asarray(deposit, dtype=np.float64)
        fold = np.asarray(fold)
        lo = hi = 0
        for k in (0, 1):
            a, b = self.f[1 - k].tails(d[fold == k])
            lo, hi = lo + a, hi + b
        return lo, hi

    def as_dict(self) -> dict:
        return {"folds": [c.as_dict() for c in self.f],
                "rule": "cross-fitted: two folds by shower key; each shower calibrated by the fold it is not in"}


def cross_fit(deposit, p, fold) -> CrossFit:
    """Fit f[0] on fold 0's showers and f[1] on fold 1's (pass de-duplicated showers)."""
    d = np.asarray(deposit, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    fold = np.asarray(fold)
    return CrossFit((fit_calibration(d[fold == 0], p[fold == 0]), fit_calibration(d[fold == 1], p[fold == 1])))


@dataclass(frozen=True)
class SamplingFraction:
    """The energy sum's physics calibration: p̂ = deposit / f, one sampling fraction f per fold.

    f[k] = median(E_vis / p) over fold k's showers that qualify (the contained ones); a shower of fold k is calibrated
    by f[1 − k], as :class:`CrossFit` is. The median, not Σp/ΣE_vis: the ratio of sums is pulled by the low-response
    tail and leaves the median response off 1 (+12.8% for contained pions, 2026-12-12), which σ68 then scales.
    """

    f: tuple[float, float]
    n: tuple[int, int]

    def of(self, fold) -> np.ndarray:
        fold = np.asarray(fold)
        return np.where(fold == 0, self.f[1], self.f[0])

    def p_hat(self, deposit, fold) -> np.ndarray:
        return np.asarray(deposit, dtype=np.float64) / self.of(fold)

    def as_dict(self) -> dict:
        return {"f": [float(v) for v in self.f], "n": [int(v) for v in self.n],
                "rule": "f[k] = median(E_vis/p) over fold k's contained de-duplicated single showers; p̂ = deposit/f, "
                        "each shower calibrated by the fold it is not in"}


def sampling_fraction(deposit, p, fold, use=None) -> SamplingFraction:
    """Fit f[0] and f[1] on the folds' showers where ``use`` (all by default) and the ratio is finite and positive."""
    d = np.asarray(deposit, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    fold = np.asarray(fold)
    use = np.ones(d.shape, bool) if use is None else np.asarray(use, bool)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = d / p
    ok = use & np.isfinite(r) & (r > 0)
    f, n = [], []
    for k in (0, 1):
        m = ok & (fold == k)
        if not m.any():
            raise ValueError(f"no shower of fold {k} to fit the sampling fraction on")
        f.append(float(np.median(r[m])))
        n.append(int(m.sum()))
    return SamplingFraction((f[0], f[1]), (n[0], n[1]))
