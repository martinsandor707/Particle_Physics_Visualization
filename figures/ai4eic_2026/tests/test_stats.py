"""Tests of ai4eic/stats.py: σ68, the bootstraps, the bins, the constrained fit and the calibration."""

from __future__ import annotations

import math

import numpy as np
import pytest

from ai4eic import stats
from calosrv.stats import resolution_fit as rfit

RNG = np.random.default_rng(7)


# ------------------------------------------------------------------------------------------------- σ68 --

def test_sigma68_is_tamas_definition():
    x = RNG.normal(0.0, 0.1, 997)
    q16, q84 = np.quantile(x, [0.16, 0.84])
    assert stats.sigma68(x) == (q84 - q16) / 2
    assert stats.sigma68(np.r_[x, np.nan, np.inf]) == (q84 - q16) / 2
    assert math.isnan(stats.sigma68([1.0]))


def test_weighted_quantiles_unit_weights_are_numpy():
    v = np.sort(RNG.normal(size=313))
    probs = (0.16, 0.5, 0.84, 0.68, 0.0, 1.0)
    got = stats.weighted_quantiles(v, np.ones((4, v.size), np.int64), probs)
    for row in got:
        np.testing.assert_allclose(row, np.quantile(v, probs), rtol=1e-13, atol=1e-15)


def test_weighted_quantiles_equal_the_expanded_multiset():
    v = np.sort(RNG.normal(size=57))
    w = RNG.integers(0, 4, size=(30, v.size))
    w[3] = 0
    probs = (0.16, 0.5, 0.84)
    got = stats.weighted_quantiles(v, w, probs)
    for r in range(w.shape[0]):
        if w[r].sum() == 0:
            assert np.isnan(got[r]).all()
            continue
        np.testing.assert_allclose(got[r], np.quantile(np.repeat(v, w[r]), probs), rtol=1e-13, atol=1e-15)


# ------------------------------------------------------------------------------------------- estimates --

def test_resolution_iid_gates_and_reproduces():
    small = stats.resolution_iid(RNG.normal(0, 0.1, 10))
    assert small.sigma68.value is not None and small.sigma68.lo is None and small.sigma68.weak
    assert not small.sigma68.drawable
    x = RNG.normal(0.02, 0.1, 400)
    a, b = stats.resolution_iid(x), stats.resolution_iid(x)
    assert a == b
    s = a.sigma68
    assert s.lo < s.value < s.hi and s.se > 0 and s.n == 400 and s.drawable
    assert s.value == stats.sigma68(x)
    assert a.median.lo < np.median(x) < a.median.hi
    assert "exact bootstrap" in s.method and "seed 42" in s.method


def test_quantile_iid_r68():
    r = np.abs(RNG.normal(size=500))
    est = stats.quantile_iid(r, stats.R68_PROB)
    assert est.value == float(np.quantile(r, 0.68)) and est.lo < est.value < est.hi


# --------------------------------------------------------------------------------------- cluster bootstrap --

def test_cluster_quantiles_point_is_numpy_and_reproducible():
    n = 600
    v = RNG.normal(size=n)
    bins = RNG.integers(-1, 3, size=n)
    cl = np.arange(n) // 2
    a = stats.cluster_quantiles([v], cl, bins, 3, replicates=200)
    b = stats.cluster_quantiles([v], cl, bins, 3, replicates=200)
    np.testing.assert_array_equal(a.replicates, b.replicates)
    for k in range(3):
        sel = bins == k
        np.testing.assert_allclose(a.point[0, k], np.quantile(v[sel], stats.RESOLUTION_PROBS), rtol=1e-13)
        assert a.n[0, k] == sel.sum() and a.n_clusters[0, k] == np.unique(cl[sel]).size
    assert np.isfinite(a.replicates).all()


def test_cluster_replicate_is_the_expanded_resample():
    """Replicate b equals np.quantile of the rows of the clusters resample b drew, each as often as drawn."""
    n = 80
    v = RNG.normal(size=n)
    cl = np.arange(n) // 2
    bins = np.zeros(n, np.int64)
    cq = stats.cluster_quantiles([v], cl, bins, 1, probs=(0.16, 0.84), replicates=5, seed=3)
    mult = next(stats.cluster_multiplicities(40, 5, 3, 256))
    for b in range(5):
        expanded = np.repeat(v, mult[b, cl])
        np.testing.assert_allclose(cq.replicates[0, 0, :, b], np.quantile(expanded, (0.16, 0.84)), rtol=1e-13)


def test_paired_ratio_of_a_series_with_itself_is_exactly_one():
    n = 400
    v = np.abs(RNG.normal(size=n))
    bins = np.zeros(n, np.int64)
    cq = stats.cluster_quantiles([v, v.copy()], np.arange(n) // 2, bins, 1, replicates=300)
    pt, reps = cq.sigma68_arrays()
    est = stats.ratio_estimate(pt[0, 0], reps[0, 0], pt[1, 0], reps[1, 0], int(cq.n[0, 0]), cq.method)
    assert est.value == 1.0 and est.lo == 1.0 and est.hi == 1.0 and est.se == 0.0


def test_cluster_bootstrap_widens_for_correlated_pairs():
    """Both showers of each pair carry the same |error| (Ê_A − E_A = −(Ê_B − E_B), E_A = E_B): the pairs hold half
    the information of as many independent showers, so the cluster interval is about √2 wider than the i.i.d. one."""
    n_pairs = 3000
    e = np.abs(RNG.normal(size=n_pairs))
    v = np.repeat(e, 2)
    bins = np.zeros(v.size, np.int64)
    pairs = stats.cluster_quantiles([v], np.arange(v.size) // 2, bins, 1, probs=(0.5,), replicates=1000)
    iid = stats.cluster_quantiles([v], np.arange(v.size), bins, 1, probs=(0.5,), replicates=1000)
    wp = np.subtract(*np.quantile(pairs.replicates[0, 0, 0], [0.975, 0.025]))
    wi = np.subtract(*np.quantile(iid.replicates[0, 0, 0], [0.975, 0.025]))
    assert 1.2 < wp / wi < 1.7
    assert "over pairs" in pairs.method and "over showers" in iid.method


def test_cluster_estimates_are_gated_by_their_pairs():
    """A pair-resampled quantity counts its pairs, the independent units: 30 showers in 15 pairs get a value and no
    interval, as 15 independent showers would; 40 showers in 20 pairs get both."""
    for n_pairs, has_interval in ((15, False), (20, True)):
        v = np.abs(RNG.normal(size=2 * n_pairs))
        cq = stats.cluster_quantiles([v], np.arange(v.size) // 2, np.zeros(v.size, np.int64), 1, replicates=200)
        for est in (cq.quantile(0, 0, 0.5), cq.sigma68(0, 0)):
            assert est.n == 2 * n_pairs and est.n_clusters == n_pairs and est.n_gate == n_pairs
            assert est.value is not None
            assert (est.lo is not None) is has_interval and est.weak is (not has_interval)
            assert est.as_dict()["n_pairs"] == n_pairs
        pt, reps = cq.sigma68_arrays()
        r = stats.ratio_estimate(pt[0, 0], reps[0, 0], pt[0, 0], reps[0, 0], 2 * n_pairs, cq.method, n_pairs)
        assert r.n_clusters == n_pairs and (r.lo is not None) is has_interval
    single = stats.summarise(1.0, np.ones(100), 25, "iid")
    assert single.n_clusters is None and single.n_gate == 25 and not single.weak
    assert single.scaled(2.0).n_clusters is None
    paired = stats.summarise(1.0, np.ones(100), 40, "pairs", n_clusters=20)
    assert paired.scaled(-1.0).n_clusters == 20


def test_fit_weights_count_a_clustered_bin_in_pairs():
    """The pooled law se = c·ŷ/√N reads N_pairs for a pair-resampled bin: doubling every bin's showers at fixed
    pairs leaves the fit unchanged."""
    e = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
    x = 1 / np.sqrt(e)
    r = np.sqrt((50 / np.sqrt(e)) ** 2 + 5.0 ** 2) / 100
    pairs = np.array([400, 300, 200, 150, 100])
    rel = 0.05 / np.sqrt(pairs / 100)

    def ests(n):
        return [stats.Estimate(v, v * 0.9, v * 1.1, v * k, int(m), "pairs", int(c))
                for v, k, m, c in zip(r, rel, n, pairs)]

    f1 = stats.fit_resolution(x, ests(2 * pairs))
    f2 = stats.fit_resolution(x, ests(pairs + RNG.integers(0, 50, pairs.size)))
    assert f1 is not None and f2 is not None
    assert f1.a == pytest.approx(f2.a, rel=1e-12) and f1.b == pytest.approx(f2.b, rel=1e-12)


def test_cluster_means_point_and_pairing():
    n = 500
    v = RNG.normal(size=n)
    bins = RNG.integers(0, 2, size=n)
    pt, reps, cnt = stats.cluster_means([v, v], np.arange(n) // 2, bins, 2, replicates=100)
    for k in range(2):
        assert pt[0, k] == pytest.approx(v[bins == k].mean(), rel=1e-12)
    np.testing.assert_array_equal(reps[0], reps[1])


# -------------------------------------------------------------------------------------------------- bins --

def test_bin_index_edges():
    p = np.array([4.999, 5.0, 9.999, 10.0, 79.0, 80.0, 80.001, np.nan, -1.0])
    np.testing.assert_array_equal(stats.bin_index(p), [-1, 0, 0, 1, 14, 14, -1, -1, -1])
    np.testing.assert_array_equal(stats.bin_index(np.array([0.0, 4.9, 80.0]), stats.P_EDGES_FROM_0), [0, 0, 15])


def test_bin_positions():
    p = RNG.uniform(5, 80, 2000)
    idx = stats.bin_index(p)
    pos = stats.bin_positions(p, idx)
    k = 3
    x = np.mean(1 / np.sqrt(p[idx == k]))
    assert pos.x_fit[k] == pytest.approx(x, rel=1e-12) and pos.e[k] == pytest.approx(1 / x**2, rel=1e-12)
    assert pos.n.sum() == 2000
    np.testing.assert_array_equal(pos.in_training_edge(), pos.lo >= 70)


# ---------------------------------------------------------------------------------------------------- fit --

def _bins(a, b, noise=0.0, n=2000):
    e = np.arange(7.5, 70, 5.0)
    x = 1 / np.sqrt(e)
    r = np.sqrt(a * a / e + b * b) * (1 + noise * RNG.normal(size=e.size))
    return x, r, np.full(e.size, n, float)


def test_constrained_equals_fit_quadrature_when_both_terms_are_positive():
    x, r, n = _bins(0.5, 0.05, noise=0.01)
    kappa = 1.3 / np.sqrt(n)
    ours, theirs = stats.fit_constrained(x, r, n, kappa), rfit.fit_quadrature(x, r, n, kappa)
    assert all(t > 0 for t in theirs.theta)
    np.testing.assert_allclose(ours.theta, theirs.theta, rtol=1e-9)
    assert ours.ndf == theirs.ndf == x.size - 2
    assert ours.chi2 == pytest.approx(theirs.chi2, rel=1e-9)


def test_constrained_fit_holds_a_negative_term_at_zero():
    """A pure a/√E with b pulled negative: the unconstrained B < 0, the constrained fit holds b at exactly 0."""
    x, _, n = _bins(0.4, 0.0)
    e = 1 / x**2
    r = np.sqrt(np.maximum(0.16 / e - 0.0004, 1e-6))
    kappa = 1.3 / np.sqrt(n)
    free = rfit.fit_quadrature(x, r, n, kappa)
    assert free.theta[1] < 0
    fit = stats.fit_constrained(x, r, n, kappa)
    assert fit.theta[1] == 0.0 and fit.theta[0] > 0 and fit.ndf == x.size - 1


def test_nnls_face_choice_matches_a_grid():
    u = np.linspace(0.015, 0.14, 9)
    z = 0.2 * u + 0.002 + RNG.normal(0, 0.003, u.size)
    w = RNG.uniform(0.5, 2.0, u.size)
    theta, _ = stats.wls_quadrature_nn(u, z, w)
    ssr = lambda A, B: float((w * (z - A * u - B) ** 2).sum())  # noqa: E731
    A = np.linspace(0, 0.6, 601)
    B = np.linspace(0, 0.02, 401)
    grid = min(ssr(a, b) for a in A[::3] for b in B[::3])
    assert ssr(*theta) <= grid + 1e-12
    assert theta.min() >= 0


def test_fit_resolution_uses_drawable_bins_only():
    x, r, n = _bins(0.45, 0.03, noise=0.02)
    ests = [stats.Estimate(float(v), float(v) * 0.97, float(v) * 1.03, float(v) * 0.015, int(m), "t")
            for v, m in zip(r, n)]
    ests[0] = stats.Estimate(float(r[0]), n=12, method="t")          # weak: not fitted
    use = np.ones(len(ests), bool)
    use[-2:] = False                                                  # e.g. the training-range edge
    fit = stats.fit_resolution(x, ests, use)
    assert fit.bins == tuple(range(1, len(ests) - 2))
    assert fit.scale.c == pytest.approx(math.sqrt(2000) * 0.015, rel=1e-12)
    assert 0.3 < fit.a < 0.6 and fit.held == ()
    assert fit.predict(np.array([25.0]))[0] == pytest.approx(math.sqrt(fit.a**2 / 25 + fit.b**2), rel=1e-12)
    d = fit.as_dict()
    assert d["held"] == [] and d["n_points"] == len(fit.bins)
    assert stats.fit_resolution(x[:1], ests[:1]) is None


# ------------------------------------------------------------------------------------------- calibration --

def test_calibration_bins_rule():
    assert stats.calibration_bins(100) == 20
    assert stats.calibration_bins(5000) == 100
    assert stats.calibration_bins(10**6) == 400


def test_calibration_recovers_a_known_response():
    p = RNG.uniform(1, 80, 40000)
    e = 0.3 * p * np.exp(RNG.normal(0, 0.05, p.size))
    cal = stats.fit_calibration(e, p)
    assert cal.n_bins == 400 and cal.n_train == p.size
    ratio = cal.p_hat(e) / p
    for lo in range(5, 80, 15):
        sel = (p >= lo) & (p < lo + 5)
        assert np.median(ratio[sel]) == pytest.approx(1.0, abs=0.01)
    assert stats.sigma68(ratio - 1) == pytest.approx(0.05, rel=0.1)


def test_calibration_tails_continue_with_slope_one_and_lost_showers_are_zero():
    p = RNG.uniform(5, 80, 5000)
    e = 0.3 * p
    cal = stats.fit_calibration(e, p)
    far = np.array([cal.ln_e[-1] + 1.0, cal.ln_e[0] - 2.0])
    lp = cal.ln_p_hat(np.exp(far))
    assert lp[0] == pytest.approx(cal.ln_p[-1] + 1.0, rel=1e-12)
    assert lp[1] == pytest.approx(cal.ln_p[0] - 2.0, rel=1e-12)
    assert cal.tails(np.exp(far)) == (1, 1)
    out = cal.p_hat(np.array([0.0, -1.0, np.nan]))
    assert out[0] == 0.0 and out[1] == 0.0 and np.isnan(out[2])


def test_cross_fit_calibrates_each_fold_by_the_other():
    p = RNG.uniform(5, 80, 6000)
    e = 0.3 * p * np.exp(RNG.normal(0, 0.05, p.size))
    fold = (np.arange(p.size) % 2).astype(np.int8)
    cf = stats.cross_fit(e, p, fold)
    assert cf.f[0].n_train == (fold == 0).sum() and cf.f[1].n_train == (fold == 1).sum()
    ph = cf.p_hat(e, fold)
    np.testing.assert_array_equal(ph[fold == 0], cf.f[1].p_hat(e[fold == 0]))
    np.testing.assert_array_equal(ph[fold == 1], cf.f[0].p_hat(e[fold == 1]))
    with pytest.raises(ValueError):
        stats.fit_calibration(e[:10], p[:10])


# ---------------------------------------------------------------------------------------------- jackknife --

def test_jackknife_of_a_mean_is_the_standard_error():
    """For a mean over equal groups the jackknife SE equals the SD of the group means / √G."""
    groups = RNG.normal(3.0, 1.0, (32, 50))
    full = groups.mean()
    loo = np.array([np.delete(groups, g, axis=0).mean() for g in range(32)])
    est = stats.jackknife(full, loo, n=groups.size)
    want = groups.mean(axis=1).std(ddof=1) / math.sqrt(32)
    assert est.se == pytest.approx(want, rel=1e-10)
    from calosrv.stats.gaussian import t_quantile_975
    assert est.hi - est.value == pytest.approx(t_quantile_975(31) * want, rel=1e-10)
    assert "32 groups" in est.method
    weak = stats.jackknife(full, loo, n=12)
    assert weak.value == full and weak.lo is None
