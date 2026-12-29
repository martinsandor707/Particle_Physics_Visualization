"""classical_theta: F7's no-ML polar angle, its (w0, N) and bias correction chosen on one fold, applied to the other."""

from types import SimpleNamespace

import numpy as np
import pytest

from ai4eic import classical_theta as ct
from ai4eic import stats


def _species(n_slots: int) -> SimpleNamespace:
    ev = np.repeat(np.arange(n_slots // 2), 2)
    return SimpleNamespace(name="test", slots={"event": ev}, n_slots=ev.size, root=".")


def _table(sp, rows, **cols) -> dict:
    rows = np.asarray(rows)
    out = {"event_number": np.asarray(sp.slots["event"], dtype=np.int64)[rows], "org": rows % 2}
    out.update({k: np.asarray(v, dtype=np.float64)[rows] for k, v in cols.items()})
    return out


def test_columns_and_their_parameters():
    names = ["event_number", "org", "theta_w40_n10", "theta_plain", "theta_w55_n20"]
    assert ct.combo_columns(names) == ["theta_w40_n10", "theta_w55_n20"]
    assert ct.parse_combo("theta_w45_n20") == (4.5, 20)


def test_the_correction_removes_a_smooth_bias_and_holds_beyond_the_ends():
    rng = np.random.default_rng(3)
    theta = rng.uniform(0.1, 0.5, 4000)
    th_hat = theta + 0.01 + 0.05 * (theta - 0.3) + rng.normal(0.0, 1e-5, theta.size)
    corr = ct.fit_correction(th_hat, theta)
    assert corr.x.size == ct.N_CORRECTION_BINS and np.all(np.diff(corr.x) > 0)
    resid = th_hat - corr(th_hat) - theta
    inside = (th_hat >= corr.x[0]) & (th_hat <= corr.x[-1])
    assert np.max(np.abs(resid[inside])) < 1e-4
    assert corr(corr.x[0] - 1.0) == corr.y[0] and corr(corr.x[-1] + 1.0) == corr.y[-1]
    with pytest.raises(ValueError):
        ct.fit_correction(th_hat[:5], theta[:5])


def test_each_fold_takes_what_the_other_fold_chose():
    """w40 is exact on fold 0 and noisy on fold 1, w55 the reverse: fold 0 chooses w40 and fold 1 w55, so each fold,
    estimated by the other's choice, is noisy: no shower's estimate was tuned on itself."""
    rng = np.random.default_rng(5)
    n = 2000
    sp = _species(n)
    slots = np.arange(n)
    theta = rng.uniform(0.1, 0.5, n)
    fold = (slots // 2) % 2
    good, bad = rng.normal(0.0, 1e-5, n), rng.normal(0.0, 1e-2, n)
    w40 = theta + np.where(fold == 0, good, bad)
    w55 = theta + np.where(fold == 1, good, bad)
    table = _table(sp, slots, theta_w40_n10=w40, theta_w55_n20=w55, theta_plain=theta + 0.02)
    out = ct.cross_fit(sp, slots, theta, fold, table=table)
    assert out.choice[0].column == "theta_w40_n10" and out.choice[1].column == "theta_w55_n20"
    assert (out.choice[0].w0, out.choice[0].n_layers) == (4.0, 10)
    r = ct.residuals_mrad(out, theta)
    assert stats.sigma68(r[fold == 0]) > 5.0 and stats.sigma68(r[fold == 1]) > 5.0      # ~10 mrad each
    np.testing.assert_allclose(out.theta_hat[fold == 1],
                               w40[fold == 1] - out.choice[0].correction(w40[fold == 1]))
    assert not out.fallback.any() and not out.missing.any()


def test_no_weight_takes_the_plain_centroid_and_no_row_has_no_estimate():
    rng = np.random.default_rng(9)
    n = 400
    sp = _species(n)
    slots = np.arange(n)
    theta = rng.uniform(0.1, 0.5, n)
    fold = slots % 2
    lw = theta + rng.normal(0.0, 1e-3, n)
    lw[:10] = np.nan                                      # no hit of the first N layers carries a weight
    plain = theta + 1e-3
    table = _table(sp, slots[:-1], theta_w45_n20=lw, theta_plain=plain)    # the last shower has no row
    out = ct.cross_fit(sp, slots, theta, fold, table=table)
    assert out.fallback[:10].all() and out.fallback.sum() == 10
    assert out.missing[-1] and out.missing.sum() == 1 and np.isnan(out.theta_hat[-1])
    ch = out.choice[1 - fold[0]]
    assert out.theta_hat[0] == pytest.approx(plain[0] - ch.correction(plain[0]))
    assert out.as_dict()["fallback"] == 10 and out.as_dict()["missing"] == 1


def test_a_repeated_shower_row_is_refused():
    sp = _species(4)
    table = {"event_number": np.array([0, 0]), "org": np.array([0, 0]), "theta_w45_n20": np.zeros(2),
             "theta_plain": np.zeros(2)}
    with pytest.raises(ValueError, match="repeats"):
        ct.slot_rows(sp, table)
