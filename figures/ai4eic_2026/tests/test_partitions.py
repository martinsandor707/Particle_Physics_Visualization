"""partitions.py against brute force on small synthetic W, and the full 60-layer, 13-channel landscape."""

import math
import time
import warnings
from itertools import combinations

import numpy as np
import pytest

from ai4eic import partitions as P
from ai4eic import schema


# ------------------------------------------------------------------------------------------------ fixtures --

def tower_w(n_layers: int, n_towers: int, n_pairs: int, seed: int) -> np.ndarray:
    """W summed over pairs exactly as defined: sum over towers of min(E_A[i:j].sum(), E_B[i:j].sum()) / E_tot."""
    rng = np.random.default_rng(seed)
    z = np.arange(n_layers) + 0.5
    W = np.zeros((n_layers + 1, n_layers + 1))
    for _ in range(n_pairs):
        e = []
        for _shower in range(2):
            t = rng.uniform(0.07, 0.2) * n_layers                     # shower-like longitudinal profile
            prof = (z / t) ** 2 * np.exp(-z / t)
            e.append(rng.gamma(0.5, 1.0, (n_towers, 1)) * prof * rng.uniform(0.3, 1.7, (n_towers, n_layers)))
        ea, eb = e
        one_sided = rng.random(n_towers) < 0.3                         # some towers see one shower only
        side = rng.random(n_towers) < 0.5
        ea[one_sided & side] = 0.0
        eb[one_sided & ~side] = 0.0
        ca = np.concatenate([np.zeros((n_towers, 1)), np.cumsum(ea, axis=1)], axis=1)
        cb = np.concatenate([np.zeros((n_towers, 1)), np.cumsum(eb, axis=1)], axis=1)
        sa = ca[:, None, :] - ca[:, :, None]                          # [t, i, j] = E_A[i:j].sum()
        sb = cb[:, None, :] - cb[:, :, None]
        W += np.minimum(sa, sb).sum(axis=0) / (ea.sum() + eb.sum())
    W = np.triu(W, k=1)
    W[np.tril_indices(n_layers + 1)] = np.nan                         # only i < j is defined
    return W


def all_partitions(n_layers: int, n_channels: int, min_width: int = 1, max_width: int | None = None):
    out = []
    for inner in combinations(range(1, n_layers), n_channels - 1):
        widths = P.widths_of((0, *inner, n_layers))
        if min(widths) >= min_width and (max_width is None or max(widths) <= max_width):
            out.append(widths)
    return out


SMALL = [(8, 3, None), (10, 4, None), (12, 5, None), (14, 4, None), (12, 4, 4), (14, 5, 3), (11, 3, 5)]


# ------------------------------------------------------------------------------------------------ basics --

def test_cuts_and_widths_roundtrip_and_validation():
    w = (3, 2, 2, 2, 2, 3, 3, 3, 8, 8, 8, 8, 8)
    cuts = P.cuts_of(w, 60)
    assert cuts[0] == 0 and cuts[-1] == 60 and len(cuts) == 14
    assert P.widths_of(cuts, 60) == w
    for bad in [(0, 60), (-1, 61), (2.5, 57.5)]:
        with pytest.raises(ValueError):
            P.cuts_of(bad)
    with pytest.raises(ValueError):
        P.cuts_of((30, 29), 60)
    with pytest.raises(ValueError):
        P.widths_of((0, 5, 5, 60))
    with pytest.raises(ValueError):
        P.widths_of((1, 5, 60))


def test_eta_endpoints_and_superadditivity():
    W = tower_w(12, 30, 3, seed=1)
    assert P.eta(W, (1,) * 12) == pytest.approx(0.0, abs=1e-12)
    assert P.eta(W, (12,)) == pytest.approx(1.0, abs=1e-12)
    for widths in all_partitions(12, 4):
        assert P.cost(W, widths) >= P.o60(W) - 1e-12
        assert P.cost(W, widths) <= P.o1(W) + 1e-12


@pytest.mark.parametrize("L,n,max_width", SMALL)
def test_dp_extremes_match_brute_force(L, n, max_width):
    W = tower_w(L, 25, 3, seed=L * 10 + n)
    parts = all_partitions(L, n, max_width=max_width)
    costs = np.array([P.cost(W, p) for p in parts])
    wmin, cmin = P.dp_extreme(W, n, max_width=max_width)
    wmax, cmax = P.dp_extreme(W, n, maximize=True, max_width=max_width)
    assert cmin == pytest.approx(costs.min(), rel=1e-12)
    assert cmax == pytest.approx(costs.max(), rel=1e-12)
    assert wmin == parts[int(np.argmin(costs))] or P.cost(W, wmin) == pytest.approx(costs.min(), rel=1e-12)
    assert max_width is None or max(wmin) <= max_width
    assert len(wmin) == n and sum(wmin) == L
    # eta of the optimum is >= 0 and below every other partition's
    e_opt = P.eta(W, wmin)
    assert e_opt >= -1e-12
    assert all(P.eta(W, p) >= e_opt - 1e-12 for p in parts)


def test_dp_min_width_and_infeasible():
    W = tower_w(12, 20, 2, seed=5)
    parts = all_partitions(12, 3, min_width=3, max_width=5)
    costs = [P.cost(W, p) for p in parts]
    _, c = P.dp_extreme(W, 3, min_width=3, max_width=5)
    assert c == pytest.approx(min(costs), rel=1e-12)
    with pytest.raises(ValueError):
        P.dp_extreme(W, 3, max_width=3)          # 3 x 3 < 12
    assert P.n_partitions(12, 3, min_width=3, max_width=5) == len(parts)


def test_dp_tie_rule_last_channel_widest():
    W = np.zeros((9, 9))
    assert P.dp_extreme(W, 3)[0] == (1, 1, 6)
    assert P.dp_extreme(W, 3, maximize=True)[0] == (1, 1, 6)
    assert P.dp_extreme(W, 3, max_width=4)[0] == (1, 3, 4)


def test_dp_optimum_is_dp_extreme_minimum():
    W = tower_w(14, 20, 2, seed=8)
    assert P.dp_optimum(W, 4) == P.dp_extreme(W, 4)
    assert P.dp_optimum(W, 4, max_width=4) == P.dp_extreme(W, 4, max_width=4)


# ------------------------------------------------------------------------------------------- landscape --

def brute_histogram(W, ls: P.Landscape, parts):
    """The same quantised costs binned the same way, partition by partition."""
    q = np.zeros_like(W, dtype=np.int64)
    iu = np.triu_indices(W.shape[0], k=1)
    q[iu] = np.rint(W[iu] / ls.delta).astype(np.int64)
    counts = np.zeros(ls.n_bins, dtype=np.int64)
    errs = []
    for p in parts:
        a = P.cuts_of(p)
        Q = int(q[a[:-1], a[1:]].sum())
        b = math.floor((Q - ls.o_min / ls.delta) / ls.sub)
        counts[min(max(b, 0), ls.n_bins - 1)] += 1
        errs.append(abs(Q * ls.delta - P.cost(W, p)))
    return counts, max(errs)


@pytest.mark.parametrize("L,n,max_width", SMALL)
@pytest.mark.parametrize("n_bins,sub", [(16, 4), (64, 128), (7, 1)])
def test_landscape_matches_brute_force(L, n, max_width, n_bins, sub):
    W = tower_w(L, 25, 3, seed=L * 10 + n)
    parts = all_partitions(L, n, max_width=max_width)
    ls = P.landscape(W, n, n_bins=n_bins, sub=sub, max_width=max_width)
    assert ls.total == len(parts)
    if max_width is None:
        assert ls.total == math.comb(L - 1, n - 1)
    assert ls.counts.dtype == np.int64 and ls.counts.shape == (n_bins,)
    assert int(ls.counts.sum()) == ls.total
    counts, err = brute_histogram(W, ls, parts)
    np.testing.assert_array_equal(ls.counts, counts)
    assert err <= ls.max_cost_error * (1 + 1e-9)
    assert ls.max_cost_error == pytest.approx(n * ls.delta / 2)
    costs = np.array([P.cost(W, p) for p in parts])
    assert ls.o_min == pytest.approx(costs.min()) and ls.o_max == pytest.approx(costs.max())
    assert len(ls.cost_edges) == n_bins + 1 and len(ls.eta_edges) == n_bins + 1
    assert ls.eta_edges[0] == pytest.approx(P.eta(W, ls.widths_min))
    assert ls.eta_edges[-1] == pytest.approx(P.eta(W, ls.widths_max))
    assert np.all(np.diff(ls.cost_edges) > 0)


def test_landscape_percentile():
    W = tower_w(12, 25, 3, seed=3)
    ls = P.landscape(W, 4, n_bins=32, sub=16)
    assert ls.percentile_of(ls.o_min - 1.0) == 0.0
    assert ls.percentile_of(ls.o_max + 1.0) == 1.0
    assert ls.percentile_of(ls.o_min) == pytest.approx(0.5 * ls.counts[0] / ls.total)
    grid = np.linspace(ls.o_min, ls.o_max, 200)
    pct = [ls.percentile_of(v) for v in grid]
    assert np.all(np.diff(pct) >= 0)
    # mid-rank against the exact share of partitions below, to within the partition's bin
    parts = all_partitions(12, 4)
    costs = np.array([P.cost(W, p) for p in parts])
    for v in costs[::17]:
        b = ls.bin_of(v)
        lo, hi = ls.counts[:max(b - 1, 0)].sum() / ls.total, ls.counts[:b + 2].sum() / ls.total
        assert lo <= ls.percentile_of(v) <= hi


def test_landscape_degenerate_and_guards():
    W = np.zeros((11, 11))
    ls = P.landscape(W, 4)
    assert ls.counts[0] == ls.total == math.comb(9, 3)
    assert np.all(np.isnan(ls.eta_edges))
    with pytest.raises(ValueError):
        P.landscape(W, 11)
    bad = tower_w(8, 10, 1, seed=0)
    bad[0, 3] = -1.0
    with pytest.raises(ValueError):
        P.landscape(bad, 3)


def test_no_mixing_gives_nan_without_warnings():
    L = 10
    i, j = np.meshgrid(np.arange(L + 1), np.arange(L + 1), indexing="ij")
    W = np.where(i < j, (j - i).astype(float), np.nan)        # additive: O1 == O60
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert math.isnan(P.eta(W, (5, 5)))
        x, d = P.seam_importance(W)
        assert np.all(np.isnan(d)) and np.allclose(x, np.arange(1, L) - 0.5)
        assert np.allclose(P.layer_mixing(W), 0.1)
        assert np.all(np.isnan(P.layer_mixing(np.zeros((L + 1, L + 1)))))
        ls = P.landscape(W, 3)
        assert np.all(np.isnan(ls.eta_edges))


@pytest.fixture(scope="module")
def w60():
    return tower_w(schema.N_LAYERS, 60, 6, seed=2026)


def test_full_size_landscape(w60):
    t0 = time.perf_counter()
    ls = P.landscape(w60, 13)
    elapsed = time.perf_counter() - t0
    assert ls.total == math.comb(59, 12) == 1_119_487_075_980
    assert np.all(ls.counts >= 0)
    assert int(ls.counts.sum()) == ls.total
    wopt, copt = P.dp_optimum(w60, 13)
    assert ls.widths_min == wopt and ls.o_min == copt
    assert ls.eta_min == pytest.approx(P.eta(w60, wopt)) and ls.eta_min >= 0
    assert ls.max_cost_error / (ls.cost_edges[1] - ls.cost_edges[0]) == pytest.approx(13 / (2 * 128))
    # the named layouts all sit inside the landscape
    for widths in [schema.READOUTS["hw1"], schema.OTHER_PARTITIONS["dp6_issue3"], P.near_uniform()]:
        assert ls.o_min - 1e-12 <= P.cost(w60, widths) <= ls.o_max + 1e-12
    assert elapsed < 90, elapsed


def test_full_size_dp6_landscape(w60):
    ls = P.landscape(w60, 13, max_width=6)
    assert ls.total == P.n_partitions(60, 13, max_width=6)
    assert int(ls.counts.sum()) == ls.total
    assert max(ls.widths_min) <= 6


# ----------------------------------------------------------------------------------- named partitions --

def test_orderings_238():
    rows = P.orderings_238()
    assert rows.shape == (90090, 13) == (math.factorial(13) // (24 * 24 * 120), 13)
    assert rows.dtype == np.int8
    assert len(np.unique(rows, axis=0)) == 90090
    assert np.all(rows.astype(int).sum(axis=1) == 60)
    assert np.all(np.sort(rows, axis=1) == np.array([2] * 4 + [3] * 4 + [8] * 5))
    assert np.any(np.all(rows == np.array(schema.READOUTS["hw1"]), axis=1))


def test_best_ordering_is_brute_force_minimum(w60):
    r = P.best_ordering(w60)
    rows = P.orderings_238()
    brute = np.array([P.cost(w60, tuple(int(x) for x in row)) for row in rows[::97]])
    assert r.cost <= brute.min() + 1e-12
    np.testing.assert_allclose(r.costs[::97], brute, rtol=1e-12)
    assert r.cost == pytest.approx(r.costs.min()) and r.cost == pytest.approx(P.cost(w60, r.widths))
    assert r.rank_of(r.widths) == 0
    assert r.costs[r.order[0]] == r.costs.min() and np.all(np.diff(r.costs[r.order]) >= 0)
    assert 0 <= r.rank_of(schema.READOUTS["hw1"]) < 90090
    assert r.cost >= P.dp_optimum(w60, 13)[1] - 1e-12


def test_near_uniform():
    assert P.near_uniform(60, 13) == (5, 4, 5, 4, 5, 5, 4, 5, 5, 4, 5, 4, 5)
    assert "".join(map(str, P.near_uniform())) == "5454554554545"
    for L in range(1, 30):
        for n in range(1, L + 1):
            w = P.near_uniform(L, n)
            assert len(w) == n and sum(w) == L and min(w) >= 1 and max(w) - min(w) <= 1


def test_energy_quantile():
    assert P.energy_quantile(np.ones(60), 13) == P.near_uniform(60, 13)
    rng = np.random.default_rng(4)
    for L in (8, 20, 60):
        for n in (1, 3, 7, L):
            for frac in (rng.random(L), np.r_[1.0, np.zeros(L - 1)], np.r_[np.zeros(L - 1), 1.0]):
                w = P.energy_quantile(frac, n)
                assert len(w) == n and sum(w) == L and min(w) >= 1
    # a front-loaded profile puts narrow channels in front
    z = np.arange(60) + 0.5
    w = P.energy_quantile(z * np.exp(-z / 5), 13)
    assert w[0] < w[-1]
    with pytest.raises(ValueError):
        P.energy_quantile(np.zeros(10), 3)
    with pytest.raises(ValueError):
        P.energy_quantile(-np.ones(10), 3)


# ------------------------------------------------------------------------------------------ F5 helpers --

def test_layer_mixing_and_seams(w60):
    m = P.layer_mixing(w60)
    assert m.shape == (60,) and m.sum() == pytest.approx(1.0) and np.all(m >= 0)
    x, d = P.seam_importance(w60)
    assert x.shape == d.shape == (59,) and x[0] == 0.5 and x[-1] == 58.5
    assert np.all(d >= -1e-12)
    b = 7
    assert d[b - 1] == pytest.approx(P.eta(w60, (1,) * (b - 1) + (2,) + (1,) * (60 - b - 1)))
