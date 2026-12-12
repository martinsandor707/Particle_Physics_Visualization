"""F7's classical polar-angle baseline (no ML): θ of the shower's log-weighted centroid, seen from the origin.

Every test shower points at the detector origin, so any point of its axis has the shower's θ; the classical estimate
is θ̂ = atan2(√((Σwx)² + (Σwy)²), Σwz) over the shower's hits, the weights w = max(0, w0 + ln(E_i/E_shower)) over the
hits less than N layers behind its first populated layer (the log weighting of position reconstruction, which damps
the halo). The server computes it for every shower of the test tables on a grid of w0 and N (``extract_extra.py``,
``theta_lw.parquet``), and θ of the plain energy-weighted centroid beside it.

**Cross-fitted, as the energy sums are.** On each fold k of the de-duplicated single showers (``Species.fold``), every
(w0, N) of the grid is bias-corrected (the median residual in :data:`N_CORRECTION_BINS` quantile bins of θ̂, linearly
interpolated in θ̂, constant beyond the end bins' medians) and scored by the σ68 of its corrected residual; the best
(w0, N) and its correction, both fitted on fold k, give the estimate of every shower of the other fold. So no shower's
estimate was tuned on itself.

**No weight, no log-weighted centroid.** Where no hit of a shower's first N layers carries a weight (a hadron that
starts late leaves only MIP hits there), θ̂ is undefined: the shower takes its plain centroid's θ, and the showers
that do are counted (``fallback``), never dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import stats
from .aggregates import Species

FILE = "theta_lw.parquet"
PLAIN = "theta_plain"
#: Quantile bins of θ̂ for the bias correction.
N_CORRECTION_BINS = 8
#: The series' label wherever it is drawn or quoted.
LABEL = "log-weighted centroid θ (no ML)"
RULE = ("θ̂ = atan2(√((Σwx)² + (Σwy)²), Σwz), w = max(0, w0 + ln(E_i/E_shower)) over the hits in the shower's first N "
        "layers; (w0, N) and a bias correction in θ̂ chosen on one fold of the single showers, applied to the other; "
        "the plain centroid's θ where no hit carries weight")


def combo_columns(names) -> list[str]:
    """The table's log-weighted columns (``theta_w45_n20``), in the table's order."""
    return [c for c in names if c.startswith("theta_w")]


def parse_combo(column: str) -> tuple[float, int]:
    """``theta_w45_n20`` -> (4.5, 20)."""
    w, n = column[len("theta_w"):].split("_n")
    return int(w) / 10.0, int(n)


def read_table(sp: Species) -> dict[str, np.ndarray]:
    """``theta_lw.parquet`` of a species, as float64 arrays (event_number and org as int64); NaN where null."""
    import pyarrow.parquet as pq

    path = Path(sp.root) / FILE
    if not path.is_file():
        raise FileNotFoundError(f"{path}: missing (run extract_extra.py for {sp.name})")
    t = pq.read_table(path)
    out = {}
    for name in t.column_names:
        col = t.column(name)
        if name in ("event_number", "org", "k0", "n_hits"):
            out[name] = col.combine_chunks().to_numpy(zero_copy_only=False).astype(np.int64)
        else:
            out[name] = col.combine_chunks().to_numpy(zero_copy_only=False).astype(np.float64)
    return out


def slot_rows(sp: Species, table: dict[str, np.ndarray]) -> np.ndarray:
    """Each slot's row of the table (−1 where the shower has no row: no hit with energy > 0)."""
    key_t = table["event_number"] * 2 + table["org"]
    order = np.argsort(key_t, kind="stable")
    key_sorted = key_t[order]
    if np.any(np.diff(key_sorted) == 0):
        raise ValueError(f"{sp.name}: {FILE} repeats an (event, origin)")
    ev = np.asarray(sp.slots["event"], dtype=np.int64)
    key_s = ev * 2 + (np.arange(sp.n_slots) % 2)
    pos = np.searchsorted(key_sorted, key_s)
    pos_c = np.minimum(pos, max(key_sorted.size - 1, 0))
    hit = (pos < key_sorted.size) & (key_sorted[pos_c] == key_s) if key_sorted.size else np.zeros(key_s.size, bool)
    return np.where(hit, order[pos_c], -1)


@dataclass(frozen=True)
class Correction:
    """The median residual at the median θ̂ of each quantile bin of θ̂, interpolated linearly, constant beyond."""

    x: np.ndarray
    y: np.ndarray

    def __call__(self, theta_hat) -> np.ndarray:
        return np.interp(np.asarray(theta_hat, dtype=np.float64), self.x, self.y)


def fit_correction(theta_hat, theta, n_bins: int = N_CORRECTION_BINS) -> Correction:
    th = np.asarray(theta_hat, dtype=np.float64)
    r = th - np.asarray(theta, dtype=np.float64)
    ok = np.isfinite(th) & np.isfinite(r)
    th, r = th[ok], r[ok]
    if th.size < n_bins:
        raise ValueError(f"{th.size} showers cannot fill {n_bins} correction bins")
    edges = np.quantile(th, np.linspace(0, 1, n_bins + 1))
    k = np.clip(np.searchsorted(edges, th, side="right") - 1, 0, n_bins - 1)
    xs, ys = [], []
    for b in range(n_bins):
        m = k == b
        if m.any():
            xs.append(float(np.median(th[m])))
            ys.append(float(np.median(r[m])))
    x, y = np.asarray(xs), np.asarray(ys)
    order = np.argsort(x, kind="stable")
    return Correction(x[order], y[order])


@dataclass(frozen=True)
class FoldChoice:
    """What fold k chose: the column, its (w0, N), its correction, and every column's σ68 on fold k (mrad)."""

    column: str
    w0: float
    n_layers: int
    correction: Correction
    score_mrad: dict
    n: int
    fallback: int


@dataclass
class ClassicalTheta:
    """The cross-fitted classical θ̂ of each single shower (rad), and how it was made."""

    theta_hat: np.ndarray
    choice: tuple[FoldChoice, FoldChoice]
    fallback: np.ndarray            # the shower took its plain centroid's θ
    missing: np.ndarray             # the shower has no row (no estimate at all)
    info: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"rule": RULE, "folds": [{"column": c.column, "w0": c.w0, "n_layers": c.n_layers,
                                         "sigma68_mrad_on_fold": c.score_mrad[c.column], "n": c.n,
                                         "fallback_on_fold": c.fallback,
                                         "correction_mrad": {"theta_hat_rad": [float(v) for v in c.correction.x],
                                                             "median_residual_mrad": [1e3 * float(v) for v in
                                                                                      c.correction.y]}}
                                        for c in self.choice],
                "fallback": int(self.fallback.sum()), "missing": int(self.missing.sum()), **self.info}


def _with_fallback(values: np.ndarray, plain: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    use = ~np.isfinite(values) & np.isfinite(plain)
    return np.where(use, plain, values), use


def choose(theta_by_col: dict[str, np.ndarray], plain: np.ndarray, theta: np.ndarray) -> FoldChoice:
    """The column whose bias-corrected residual has the least σ68 over the given showers (ties: the first)."""
    scores, best = {}, None
    for c, v in theta_by_col.items():
        th, fb = _with_fallback(v, plain)
        ok = np.isfinite(th) & np.isfinite(theta)
        corr = fit_correction(th[ok], theta[ok])
        s = stats.sigma68((th[ok] - corr(th[ok])) - theta[ok]) * 1e3
        scores[c] = float(s)
        if best is None or s < scores[best[0]] - 1e-12:
            best = (c, corr, int(np.count_nonzero(fb & ok)), int(ok.sum()))
    c, corr, fb, n = best
    w0, nl = parse_combo(c)
    return FoldChoice(c, w0, nl, corr, scores, n, fb)


def cross_fit(sp: Species, slots: np.ndarray, theta: np.ndarray, fold: np.ndarray,
              table: dict[str, np.ndarray] | None = None) -> ClassicalTheta:
    """The classical θ̂ (rad) of the given slots (the single showers), each from the fold it is not in."""
    table = read_table(sp) if table is None else table
    rows = slot_rows(sp, table)[np.asarray(slots, dtype=np.int64)]
    missing = rows < 0
    take = np.where(missing, 0, rows)
    cols = combo_columns(table)
    if not cols:
        raise ValueError(f"{sp.name}: {FILE} holds no log-weighted column")
    plain = np.where(missing, np.nan, table[PLAIN][take])
    vals = {c: np.where(missing, np.nan, table[c][take]) for c in cols}
    theta = np.asarray(theta, dtype=np.float64)
    fold = np.asarray(fold)
    choices = []
    for k in (0, 1):
        m = (fold == k) & ~missing
        if not m.any():
            raise ValueError(f"{sp.name}: no shower of fold {k} to choose the classical θ on")
        choices.append(choose({c: v[m] for c, v in vals.items()}, plain[m], theta[m]))
    out = np.full(theta.shape, np.nan)
    fallback = np.zeros(theta.shape, bool)
    for k in (0, 1):
        ch = choices[1 - k]                     # fold k is estimated by what the other fold chose
        m = (fold == k) & ~missing
        th, fb = _with_fallback(vals[ch.column][m], plain[m])
        out[m] = th - ch.correction(th)
        fallback[m] = fb
    info = {"grid": sorted({parse_combo(c) for c in cols}), "n_showers": int(theta.size),
            "undefined_without_fallback": int(np.count_nonzero(~np.isfinite(out) & ~missing))}
    return ClassicalTheta(out, (choices[0], choices[1]), fallback, missing, info)


def residuals_mrad(ct: ClassicalTheta, theta) -> np.ndarray:
    """θ̂ − θ in mrad (NaN where there is no estimate)."""
    return (ct.theta_hat - np.asarray(theta, dtype=np.float64)) * 1e3
