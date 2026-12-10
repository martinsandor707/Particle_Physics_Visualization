"""Longitudinal partitions of the 60 layers and their overlap cost: Tamás's overlap oracle (particle issue #3).

Definitions
-----------
For one pair of showers m, a *tower* is a transverse (x, y) column, and ``E_A[l]``, ``E_B[l]`` are the two showers'
energies in that tower's layer l (l = 0 .. L - 1, L = 60 on the detector). For a layer interval [i, j),
0 <= i < j <= L, the pair's interval cost is

    W_m(i, j) = sum over towers of min(E_A[i:j].sum(), E_B[i:j].sum()) / E_tot,m        (E_tot = visible energy),

the energy a readout summing layers i .. j - 1 into one channel can no longer attribute to one shower. The
extraction script sums W_m over the pairs of a class, so every function here takes one float64 array ``W`` of
shape (L + 1, L + 1) with ``W[i, j]`` read only for i < j (every other entry is ignored). W >= 0. No function
assumes a scale: a normalisation by the number of pairs cancels in eta.

- A partition of the L layers into C channels is a widths tuple (each >= 1, sum L), with cut points
  a_0 = 0 < a_1 < ... < a_C = L (:func:`cuts_of`, :func:`widths_of`).
- O(P) = sum_c W[a_c, a_{c+1}] (:func:`cost`); O60 = sum_l W[l, l + 1], the L single layers (:func:`o60`);
  O1 = W[0, L], one channel (:func:`o1`).
- eta(P) = (O(P) - O60) / (O1 - O60) (:func:`eta`): 0 is as good as L separate layers, 1 as bad as one channel.
  If O1 - O60 <= 0 nothing mixes and eta is undefined: NaN, never a division.
- Superadditivity: min(a + b, c + d) >= min(a, c) + min(b, d), so W[i, k] >= W[i, j] + W[j, k] and merging two
  channels never lowers the cost. Hence O60 <= O(P) <= O1 and 0 <= eta <= 1 for every partition.

Contents: the exact extreme partitions by dynamic programming (:func:`dp_extreme`, :func:`dp_optimum`); the exact
cost histogram of all C(L - 1, n - 1) partitions into n channels (:func:`landscape`); the named partitions of
slide 13 (:func:`near_uniform`, :func:`energy_quantile`, :func:`orderings_238`, :func:`best_ordering`); and the
per-layer helpers of F5 (:func:`layer_mixing`, :func:`seam_importance`).

numpy and the standard library only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations
from typing import NamedTuple, Sequence

import numpy as np

__all__ = [
    "N_LAYERS_DEFAULT", "HW1", "cuts_of", "widths_of", "cost", "costs_of", "o60", "o1", "eta", "n_partitions",
    "dp_extreme", "dp_optimum", "Landscape", "landscape", "near_uniform", "energy_quantile", "orderings_238",
    "OrderingRanking", "best_ordering", "layer_mixing", "seam_importance",
]

N_LAYERS_DEFAULT = 60
#: hw#1, the 13-channel readout the v3 tables hold (``schema.READOUTS['hw1']``).
HW1: tuple[int, ...] = (3, 2, 2, 2, 2, 3, 3, 3, 8, 8, 8, 8, 8)


# ------------------------------------------------------------------------------------------------ basics --

def _check_w(W: np.ndarray) -> np.ndarray:
    """``W`` as float64 (L + 1, L + 1); its upper triangle (i < j) must be finite and non-negative."""
    w = np.asarray(W, dtype=np.float64)
    if w.ndim != 2 or w.shape[0] != w.shape[1] or w.shape[0] < 2:
        raise ValueError(f"W must be square (L + 1, L + 1) with L >= 1, got shape {w.shape}")
    upper = w[np.triu_indices(w.shape[0], k=1)]
    if not np.all(np.isfinite(upper)):
        raise ValueError("W[i, j] must be finite for every i < j")
    if np.any(upper < 0):
        raise ValueError("W[i, j] must be non-negative for every i < j")
    return w


def _n_layers(W: np.ndarray) -> int:
    return int(np.shape(W)[0]) - 1


def cuts_of(widths: Sequence[int], n_layers: int | None = None) -> np.ndarray:
    """Cut points (a_0 = 0, ..., a_C = L) of a widths tuple, int64. Widths must be positive integers.

    ``n_layers`` (optional) is checked against the widths' sum.
    """
    w = np.asarray(widths)
    if w.ndim != 1 or w.size == 0:
        raise ValueError("widths must be a non-empty 1-D sequence")
    if not np.issubdtype(w.dtype, np.integer):
        if not np.all(np.asarray(w, dtype=np.float64) == np.rint(np.asarray(w, dtype=np.float64))):
            raise ValueError(f"widths must be integers, got {widths!r}")
        w = np.rint(np.asarray(w, dtype=np.float64))
    w = w.astype(np.int64)
    if np.any(w < 1):
        raise ValueError(f"every width must be >= 1, got {tuple(int(x) for x in w)}")
    cuts = np.concatenate(([0], np.cumsum(w)))
    if n_layers is not None and cuts[-1] != n_layers:
        raise ValueError(f"widths sum to {int(cuts[-1])}, not to the layer count {n_layers}")
    return cuts


def widths_of(cuts: Sequence[int], n_layers: int | None = None) -> tuple[int, ...]:
    """Widths tuple of strictly increasing cut points starting at 0 (and ending at ``n_layers`` if given)."""
    a = np.asarray(cuts, dtype=np.int64)
    if a.ndim != 1 or a.size < 2 or a[0] != 0:
        raise ValueError("cuts must start at 0 and hold at least two points")
    w = np.diff(a)
    if np.any(w < 1):
        raise ValueError(f"cuts must be strictly increasing, got {tuple(int(x) for x in a)}")
    if n_layers is not None and a[-1] != n_layers:
        raise ValueError(f"cuts end at {int(a[-1])}, not at the layer count {n_layers}")
    return tuple(int(x) for x in w)


def cost(W: np.ndarray, widths: Sequence[int]) -> float:
    """O(P) = sum_c W[a_c, a_{c+1}] of the partition ``widths`` (which must sum to L)."""
    w = _check_w(W)
    a = cuts_of(widths, _n_layers(w))
    return float(w[a[:-1], a[1:]].sum())


def costs_of(W: np.ndarray, widths: np.ndarray) -> np.ndarray:
    """O(P) of every row of an integer (K, C) widths array at once (each row summing to L): float64 (K,)."""
    w = _check_w(W)
    arr = np.asarray(widths, dtype=np.int64)
    if arr.ndim != 2:
        raise ValueError("widths must be a 2-D (K, C) array")
    if np.any(arr < 1):
        raise ValueError("every width must be >= 1")
    cuts = np.zeros((arr.shape[0], arr.shape[1] + 1), dtype=np.int64)
    np.cumsum(arr, axis=1, out=cuts[:, 1:])
    if np.any(cuts[:, -1] != _n_layers(w)):
        raise ValueError(f"every row must sum to the layer count {_n_layers(w)}")
    return w[cuts[:, :-1], cuts[:, 1:]].sum(axis=1)


def o60(W: np.ndarray) -> float:
    """O60 = sum_l W[l, l + 1]: the cost of L single-layer channels (L = 60 on the detector)."""
    w = _check_w(W)
    n = _n_layers(w)
    return float(w[np.arange(n), np.arange(1, n + 1)].sum())


def o1(W: np.ndarray) -> float:
    """O1 = W[0, L]: the cost of one channel holding every layer."""
    w = _check_w(W)
    return float(w[0, _n_layers(w)])


def _eta_map(W: np.ndarray, values):
    """(values - O60) / (O1 - O60), NaN (no warning) when O1 - O60 <= 0."""
    lo, hi = o60(W), o1(W)
    denom = hi - lo
    v = np.asarray(values, dtype=np.float64)
    if not denom > 0:
        return np.full(v.shape, np.nan) if v.ndim else float("nan")
    out = (v - lo) / denom
    return out if v.ndim else float(out)


def eta(W: np.ndarray, widths: Sequence[int]) -> float:
    """eta(P) = (O(P) - O60) / (O1 - O60); NaN when O1 - O60 <= 0 (nothing mixes)."""
    return float(_eta_map(W, cost(W, widths)))


def _width_bounds(n_layers: int, min_width: int, max_width: int | None) -> tuple[int, int]:
    if min_width < 1:
        raise ValueError(f"min_width must be >= 1, got {min_width}")
    hi = n_layers if max_width is None else int(max_width)
    if hi < min_width:
        raise ValueError(f"max_width {max_width} is below min_width {min_width}")
    return int(min_width), hi


def _count_tables(n_layers: int, n_channels: int, lo: int, hi: int) -> tuple[list[list[int]], list[list[int]]]:
    """Exact Python-int counts: f[c][j] prefixes [0, j) in c channels, g[c][j] completions of [j, L) in n - c."""
    L, n = n_layers, n_channels
    f = [[0] * (L + 1) for _ in range(n + 1)]
    f[0][0] = 1
    for c in range(1, n + 1):
        for j in range(1, L + 1):
            f[c][j] = sum(f[c - 1][i] for i in range(max(0, j - hi), j - lo + 1))
    g = [[0] * (L + 1) for _ in range(n + 1)]
    g[n][L] = 1
    for c in range(n - 1, -1, -1):
        for i in range(L + 1):
            g[c][i] = sum(g[c + 1][j] for j in range(i + lo, min(L, i + hi) + 1))
    return f, g


def n_partitions(n_layers: int, n_channels: int, *, min_width: int = 1, max_width: int | None = None) -> int:
    """The exact number of partitions of ``n_layers`` into ``n_channels`` channels within the width bounds.

    C(L - 1, n - 1) without bounds: 1,119,487,075,980 for 60 layers in 13 channels.
    """
    lo, hi = _width_bounds(n_layers, min_width, max_width)
    if n_channels < 1:
        raise ValueError("n_channels must be >= 1")
    f, _ = _count_tables(n_layers, n_channels, lo, hi)
    return f[n_channels][n_layers]


# ------------------------------------------------------------------------------------------------ the DP --

def dp_extreme(W: np.ndarray, n_channels: int, *, maximize: bool = False, min_width: int = 1,
               max_width: int | None = None) -> tuple[tuple[int, ...], float]:
    """The exact cheapest (or, with ``maximize``, the dearest) partition into ``n_channels`` channels.

    A dynamic programme over (channels used c, end layer j): best[c][j] = opt_i best[c - 1][i] + W[i, j] over
    min_width <= j - i <= max_width. Returns (widths, cost); raises ValueError when no partition fits the bounds.

    Tie rule (deterministic): each state keeps the *smallest* start i among exactly tied candidates (numpy's
    first argmin / argmax), and the partition is read back from (n, L). So among exactly tied optima the last
    cut is as early as possible, then the one before it, and so on: the widths tuple ends as wide as possible.
    Ties are exact float comparisons; costs equal only to rounding are resolved by their float values.
    """
    w = _check_w(W)
    L = _n_layers(w)
    n = int(n_channels)
    if n < 1:
        raise ValueError("n_channels must be >= 1")
    lo, hi = _width_bounds(L, min_width, max_width)
    bad = -np.inf if maximize else np.inf
    best = np.full((n + 1, L + 1), bad)
    arg = np.full((n + 1, L + 1), -1, dtype=np.int64)
    best[0, 0] = 0.0
    pick = np.argmax if maximize else np.argmin
    for c in range(1, n + 1):
        for j in range(c * lo, L + 1):
            i0, i1 = max(0, j - hi), j - lo          # candidates i in [i0, i1]
            if i1 < i0:
                continue
            cand = best[c - 1, i0:i1 + 1] + w[i0:i1 + 1, j]
            if not np.any(np.isfinite(cand)):
                continue
            k = int(pick(cand))
            best[c, j] = cand[k]
            arg[c, j] = i0 + k
    if not np.isfinite(best[n, L]):
        raise ValueError(f"no partition of {L} layers into {n} channels with widths in [{lo}, {hi}]")
    cuts = [L]
    j = L
    for c in range(n, 0, -1):
        j = int(arg[c, j])
        cuts.append(j)
    cuts.reverse()
    widths = widths_of(cuts, L)
    return widths, cost(w, widths)


def dp_optimum(W: np.ndarray, n: int = 13, max_width: int | None = None) -> tuple[tuple[int, ...], float]:
    """The minimum-cost partition into ``n`` channels (``max_width=6`` gives issue #3's "DP <= 6" layout)."""
    return dp_extreme(W, n, maximize=False, max_width=max_width)


# ----------------------------------------------------------------------------------------- the landscape --

@dataclass(frozen=True, eq=False)
class Landscape:
    """The exact cost histogram of every partition of ``n_layers`` into ``n_channels`` channels.

    Every interval cost W[i, j] is rounded to the nearest integer number of quanta ``delta``; a partition's
    quantised cost Q(P) = delta * sum of its rounded interval costs is binned into ``n_bins`` equal bins of
    ``cost_edges`` between ``o_min`` and ``o_max`` (bin b holds o_min + b * w <= Q < o_min + (b + 1) * w, w the
    bin width; a Q that rounds outside [o_min, o_max] is put in the end bin). The count is exact: ``total`` is
    the number of partitions (C(L - 1, n - 1) without width bounds) and ``counts.sum() == total``.

    ``max_cost_error`` = n_channels * delta / 2 bounds |Q(P) - O(P)| for every partition (each of its n
    intervals is off by at most half a quantum). It is n / (2 * sub) of a bin: 0.051 bin at n = 13, sub = 128,
    so a partition sits in its true bin or, within that distance of an edge, the neighbouring one.
    """

    counts: np.ndarray          # int64 (n_bins,)
    cost_edges: np.ndarray      # float64 (n_bins + 1,)
    eta_edges: np.ndarray       # float64 (n_bins + 1,), the eta map of cost_edges (NaN when O1 - O60 <= 0)
    total: int
    o_min: float
    o_max: float
    widths_min: tuple[int, ...]
    widths_max: tuple[int, ...]
    o60: float
    o1: float
    delta: float
    sub: int
    n_bins: int
    n_channels: int
    n_layers: int
    min_width: int
    max_width: int | None
    max_cost_error: float

    @property
    def eta_min(self) -> float:
        return float(self.eta_edges[0])

    @property
    def eta_max(self) -> float:
        return float(self.eta_edges[-1])

    def bin_of(self, value: float) -> int:
        """The bin holding cost ``value`` (clipped to the end bins outside [o_min, o_max])."""
        if self.o_max <= self.o_min:
            return 0
        b = math.floor((float(value) - self.o_min) / (self.o_max - self.o_min) * self.n_bins)
        return min(max(b, 0), self.n_bins - 1)

    def percentile_of(self, value: float) -> float:
        """The share of partitions whose quantised cost lies below ``value``, from the histogram (in [0, 1]).

        Every bin wholly below ``value``'s bin counts in full and ``value``'s own bin counts half (a mid-rank:
        the histogram cannot say where in its bin a cost sits). A value below o_min gives 0 and above o_max 1;
        a partition's own cost thus reads as its mid-rank to within one bin.
        """
        v = float(value)
        if v < self.o_min:
            return 0.0
        if v > self.o_max:
            return 1.0
        b = self.bin_of(v)
        below = int(self.counts[:b].sum())
        return (below + 0.5 * int(self.counts[b])) / self.total


def landscape(W: np.ndarray, n_channels: int = 13, n_bins: int = 1024, sub: int = 128, *, min_width: int = 1,
              max_width: int | None = None) -> Landscape:
    """The exact cost histogram of all partitions of the L layers into ``n_channels`` channels.

    O_min and O_max come from :func:`dp_extreme`; the quantum is delta = (O_max - O_min) / (n_bins * sub). Each
    interval cost becomes q(i, j) = rint(W[i, j] / delta), and a DP over (channels c, end layer j) carries an
    int64 histogram of the integer partial sums: hist[c][j] += shift(hist[c - 1][i], q(i, j)) for every i < j
    within the width bounds. Each state stores only its support [qmin(c, j), qmax(c, j)] (the exact integer min
    and max of its partial sums, over prefixes that can still be completed), which never spans more than the
    full range (n_bins * sub + n quanta, since the same completions are added to its least and greatest prefix).
    Only two channel layers are held at a time. The full histogram (c = n, j = L) is re-binned into ``n_bins``.

    Full size (L = 60, n = 13): C(59, 12) = 1,119,487,075,980 partitions in int64.
    """
    w = _check_w(W)
    L = _n_layers(w)
    n = int(n_channels)
    if n < 1 or n > L:
        raise ValueError(f"n_channels must be in [1, {L}], got {n_channels}")
    if n_bins < 1 or sub < 1:
        raise ValueError("n_bins and sub must be >= 1")
    lo, hi = _width_bounds(L, min_width, max_width)
    widths_min, o_min = dp_extreme(w, n, min_width=lo, max_width=max_width)
    widths_max, o_max = dp_extreme(w, n, maximize=True, min_width=lo, max_width=max_width)
    f, g = _count_tables(L, n, lo, hi)
    total = f[n][L]
    lo60, hi1 = o60(w), o1(w)
    span = o_max - o_min

    def done(counts: np.ndarray, delta: float, err: float) -> Landscape:
        edges = o_min + np.arange(n_bins + 1, dtype=np.float64) * (span / n_bins)
        edges[-1] = o_max
        eta_edges = np.asarray(_eta_map(w, edges), dtype=np.float64)
        return Landscape(counts=counts, cost_edges=edges, eta_edges=eta_edges, total=total, o_min=o_min,
                         o_max=o_max, widths_min=widths_min, widths_max=widths_max, o60=lo60, o1=hi1,
                         delta=delta, sub=int(sub), n_bins=int(n_bins), n_channels=n, n_layers=L,
                         min_width=lo, max_width=max_width, max_cost_error=err)

    if not span > 0:
        # Every partition costs the same: one bin holds them all, and nothing is quantised.
        counts = np.zeros(n_bins, dtype=np.int64)
        counts[0] = total
        return done(counts, 0.0, 0.0)

    delta = span / (n_bins * sub)
    if o_max / delta > 2.0 ** 52:
        raise ValueError("the cost range is too narrow against the costs themselves to be quantised in int64")
    q = np.zeros((L + 1, L + 1), dtype=np.int64)
    iu = np.triu_indices(L + 1, k=1)
    q[iu] = np.rint(w[iu] / delta).astype(np.int64)

    alive = [[f[c][j] > 0 and g[c][j] > 0 for j in range(L + 1)] for c in range(n + 1)]
    # Previous channel layer: start index (absolute quantised partial sum) and histogram of each alive state.
    prev_lo: dict[int, int] = {0: 0}
    prev_h: dict[int, np.ndarray] = {0: np.ones(1, dtype=np.int64)}
    for c in range(1, n + 1):
        cur_lo: dict[int, int] = {}
        cur_h: dict[int, np.ndarray] = {}
        for j in range(L + 1):
            if not alive[c][j]:
                continue
            preds = [i for i in range(max(0, j - hi), j - lo + 1) if i in prev_h]
            starts = [prev_lo[i] + int(q[i, j]) for i in preds]
            ends = [s + prev_h[i].size for s, i in zip(starts, preds)]
            base = min(starts)
            h = np.zeros(max(ends) - base, dtype=np.int64)
            for i, s in zip(preds, starts):
                src = prev_h[i]
                h[s - base:s - base + src.size] += src
            cur_lo[j], cur_h[j] = base, h
        prev_lo, prev_h = cur_lo, cur_h

    fine, k0 = prev_h[L], prev_lo[L]
    kk = np.arange(k0, k0 + fine.size, dtype=np.float64)
    b = np.floor((kk - o_min / delta) / sub).astype(np.int64)
    np.clip(b, 0, n_bins - 1, out=b)
    counts = np.zeros(n_bins, dtype=np.int64)
    np.add.at(counts, b, fine)
    if int(counts.sum()) != total:          # an int64 overflow or a lost state would show here
        raise RuntimeError(f"landscape lost partitions: {int(counts.sum())} binned of {total}")
    return done(counts, delta, n * delta / 2.0)


# ---------------------------------------------------------------------------------- named partitions --

def near_uniform(L: int = N_LAYERS_DEFAULT, n: int = 13) -> tuple[int, ...]:
    """Cuts at numpy.rint(L * c / n), c = 0 .. n (half to even): (5, 4, 5, 4, 5, 5, 4, 5, 5, 4, 5, 4, 5) at 60 / 13.

    Every width is >= 1 when n <= L, since consecutive cuts are at least one layer apart.
    """
    if not 1 <= n <= L:
        raise ValueError(f"need 1 <= n <= L, got n = {n}, L = {L}")
    cuts = np.rint(L * np.arange(n + 1) / n).astype(np.int64)
    return widths_of(cuts, L)


def energy_quantile(layer_fraction: Sequence[float], n: int = 13) -> tuple[int, ...]:
    """Cuts where the cumulative energy fraction crosses c / n, every channel at least one layer.

    ``layer_fraction`` is a length-L non-negative array (normalised here). With F[k] the share of the energy in
    layers 0 .. k - 1 (F[0] = 0, F[L] = 1), cut a_c (0 < c < n) is the layer boundary k whose F[k] is nearest to
    c / n (the lower k on an exact tie). The cuts are then made valid in one forward pass,
    a_c = clip(a_c, a_{c-1} + 1, L - (n - c)): a cut that would leave an empty channel moves one layer deeper,
    and one that would leave too few layers for the channels after it moves up. A uniform fraction gives
    :func:`near_uniform` (up to exact half-layer ties, which rint breaks to even).
    """
    frac = np.asarray(layer_fraction, dtype=np.float64)
    if frac.ndim != 1 or frac.size < 1:
        raise ValueError("layer_fraction must be a non-empty 1-D array")
    if not np.all(np.isfinite(frac)) or np.any(frac < 0):
        raise ValueError("layer_fraction must be finite and non-negative")
    L = frac.size
    if not 1 <= n <= L:
        raise ValueError(f"need 1 <= n <= L, got n = {n}, L = {L}")
    tot = frac.sum()
    if not tot > 0:
        raise ValueError("layer_fraction holds no energy")
    F = np.concatenate(([0.0], np.cumsum(frac) / tot))
    cuts = [0]
    for c in range(1, n):
        k = int(np.argmin(np.abs(F - c / n)))           # first (lowest) k on a tie
        k = min(max(k, cuts[-1] + 1), L - (n - c))
        cuts.append(k)
    cuts.append(L)
    return widths_of(cuts, L)


def orderings_238(L: int = N_LAYERS_DEFAULT, n: int = 13) -> np.ndarray:
    """Every ordering of the hw#1 widths multiset {2 x 4, 3 x 4, 8 x 5}: int8 (90090, 13), lexicographic order.

    13! / (4! 4! 5!) = 90,090 rows, each summing to 60; hw#1 = (3, 2, 2, 2, 2, 3, 3, 3, 8, 8, 8, 8, 8) is one.
    Only L = 60, n = 13 is defined (the multiset is hw#1's).
    """
    if (L, n) != (60, 13):
        raise ValueError("orderings_238 is defined for the hw#1 multiset only: L = 60, n = 13")
    slots = np.arange(13)
    threes = list(combinations(range(9), 4))            # among the 9 slots the 2s leave
    t_idx = np.asarray(threes, dtype=np.int64)          # (126, 4)
    blocks = []
    for twos in combinations(range(13), 4):
        rest = np.setdiff1d(slots, twos)                # 9 slots, ascending
        block = np.full((len(threes), 13), 8, dtype=np.int8)
        block[:, list(twos)] = 2
        rows = np.arange(len(threes))[:, None]
        block[rows, rest[t_idx]] = 3
        blocks.append(block)
    out = np.unique(np.concatenate(blocks), axis=0)     # lexicographic; also proves the rows distinct
    if out.shape != (90090, 13):
        raise AssertionError(out.shape)
    return out


class OrderingRanking(NamedTuple):
    """The 90,090 orderings of hw#1's widths ranked by cost on one W."""

    widths: tuple[int, ...]     # the cheapest ordering ("B" on slide 13)
    cost: float                 # its cost
    orderings: np.ndarray       # int8 (90090, 13), lexicographic (orderings_238())
    costs: np.ndarray           # float64 (90090,), the cost of each row
    order: np.ndarray           # int64 (90090,), row indices from cheapest to dearest (the rank list)
    ranks: np.ndarray           # int64 (90090,), the 0-based rank of each row (ranks[order] = arange)

    def rank_of(self, widths: Sequence[int]) -> int:
        """The 0-based rank of one ordering (0 = cheapest)."""
        hit = np.flatnonzero(np.all(self.orderings == np.asarray(widths, dtype=np.int8), axis=1))
        if hit.size != 1:
            raise KeyError(f"{tuple(widths)} is not an ordering of the hw#1 multiset")
        return int(self.ranks[hit[0]])


def best_ordering(W: np.ndarray) -> OrderingRanking:
    """The cheapest of the 90,090 orderings of hw#1's widths, with every ordering's cost and rank.

    Tie rule: a stable sort by cost over the lexicographic rows, so exactly tied orderings rank in lexicographic
    order of their widths and the lexicographically first of the cheapest is returned.
    """
    w = _check_w(W)
    rows = orderings_238(_n_layers(w), 13)
    c = costs_of(w, rows)
    order = np.argsort(c, kind="stable")
    ranks = np.empty_like(order)
    ranks[order] = np.arange(order.size)
    top = int(order[0])
    return OrderingRanking(widths=tuple(int(x) for x in rows[top]), cost=float(c[top]), orderings=rows,
                           costs=c, order=order, ranks=ranks)


# ------------------------------------------------------------------------------------------ F5 helpers --

def layer_mixing(W: np.ndarray) -> np.ndarray:
    """Each layer's share of O60: W[l, l + 1] / O60 for l = 0 .. L - 1 (all NaN, no warning, when O60 = 0)."""
    w = _check_w(W)
    L = _n_layers(w)
    d = w[np.arange(L), np.arange(1, L + 1)]
    tot = d.sum()
    if not tot > 0:
        return np.full(L, np.nan)
    return d / tot


def seam_importance(W: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The eta lost by summing layers b - 1 and b into one channel, at x = b - 0.5, for b = 1 .. L - 1.

    delta_eta_b = [W(b - 1, b + 1) - W(b - 1, b) - W(b, b + 1)] / (O1 - O60), >= 0 by superadditivity.
    Returns (x, delta_eta); delta_eta is NaN (no warning) when O1 - O60 <= 0.
    """
    w = _check_w(W)
    L = _n_layers(w)
    b = np.arange(1, L)
    x = b - 0.5
    gain = w[b - 1, b + 1] - w[b - 1, b] - w[b, b + 1]
    denom = o1(w) - o60(w)
    if not denom > 0:
        return x, np.full(b.size, np.nan)
    return x, gain / denom
