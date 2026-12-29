"""The single showers the energy and angle figures share (F1, F6, F7), and the energy-sum calibration.

One computation, so F1's energy-sum curve, F6's isolated single shower and F7's energy and angle panels agree exactly:

- :func:`single_showers`: the de-duplicated showers (``Species.singles``) with their truth, E_vis, fold, the networks'
  p̂ and θ̂ per readout, and their 5-GeV/c bins (``stats.P_EDGES``) and bin positions;
- :func:`calibration`: Tamás's ``evis`` calibration, cross-fitted on those showers' E_vis (``stats.cross_fit``); a
  shower of fold k is calibrated by the fold it is not in, wherever it appears (F6 applies it to the pairs' slots by
  the same key);
- :func:`sf_calibration`: the energy sum's physics calibration (2026-12-12, after Novitzky's slide-6 question), one
  sampling fraction per species: p̂ = E_vis / f, f the median of E_vis/p over the contained showers, cross-fitted on
  the same two folds (``stats.sampling_fraction``). The series "sf"; Tamás's calibrated sum stays the series "sum";
- :func:`energy_residuals` / :func:`angle_residuals`: p̂/p − 1 per readout and for both sums; θ̂ − θ in mrad;
- ``SingleShowers.contained``: the shower's axis lies inside the active area at every layer (``containment``); the
  subsets "contained" and "leaking" (:func:`subset_mask`);
- :func:`per_bin` / :func:`over_range`: σ68 and the median per bin, or over a momentum range, by the exact bootstrap
  (single showers are independent), seeded by :data:`SERIES_CODE` (and the subset) so every figure quotes the same
  interval.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import containment, stats
from .aggregates import Species

#: The seed position of each series: (42, code, bin). Readouts by their order, then the sums, then the angle series.
SERIES_CODE = {"60": 0, "hw1": 1, "epic7": 2, "sum": 3, "sf": 4, "angle:60": 10, "angle:hw1": 11,
               "angle:epic7": 12, "angle:lw": 13}
#: The seed's fourth position for a subset of the showers; the whole set keeps the three-position seed.
SUBSET_CODE = {"contained": 1, "leaking": 2}
SUBSETS = ("contained", "leaking")
#: The bin number used as the seed of a whole-range summary.
RANGE_SEED_BIN = 999


@dataclass
class SingleShowers:
    species: str
    readouts: tuple[str, ...]
    slot: np.ndarray
    p: np.ndarray
    theta: np.ndarray
    e_vis: np.ndarray
    fold: np.ndarray
    p_hat: dict[str, np.ndarray]
    theta_hat: dict[str, np.ndarray]
    bins: np.ndarray
    positions: stats.BinPositions
    contained: np.ndarray
    info: dict = field(default_factory=dict)

    @property
    def n(self) -> int:
        return int(self.p.size)


def single_showers(sp: Species, edges=stats.P_EDGES) -> SingleShowers:
    s = sp.singles
    idx = s.index
    p = sp.slot("p")[idx]
    keep = np.isfinite(p) & (p > 0) & (sp.slot("e_vis")[idx] > 0)
    info = {**s.as_dict(), "dropped_nonpositive_p_or_deposit": int(np.count_nonzero(~keep))}
    idx = idx[keep]
    p = p[keep]
    bins = stats.bin_index(p, edges)
    contained = containment.of_species(sp).contained[idx]
    info["contained"] = int(np.count_nonzero(contained))
    info["leaking"] = int(contained.size - np.count_nonzero(contained))
    info["containment_rule"] = containment.RULE
    return SingleShowers(
        species=sp.name, readouts=sp.readouts, slot=idx, p=p, theta=sp.slot("theta")[idx],
        e_vis=sp.slot("e_vis")[idx], fold=sp.fold[idx],
        p_hat={r: sp.slot("p_hat", r)[idx] for r in sp.readouts},
        theta_hat={r: sp.slot("theta_hat", r)[idx] for r in sp.readouts},
        bins=bins, positions=stats.bin_positions(p, bins, edges), contained=contained, info=info)


def subset_mask(ss: SingleShowers, subset: str | None) -> np.ndarray:
    """The showers of a subset: "contained", "leaking", or None for all."""
    if subset is None:
        return np.ones(ss.n, bool)
    if subset == "contained":
        return ss.contained.copy()
    if subset == "leaking":
        return ~ss.contained
    raise KeyError(subset)


def calibration(ss: SingleShowers) -> stats.CrossFit:
    """The cross-fitted energy-sum calibration, fitted on the single showers' E_vis against p."""
    return stats.cross_fit(ss.e_vis, ss.p, ss.fold)


def sf_calibration(ss: SingleShowers) -> stats.SamplingFraction:
    """The sampling-fraction calibration, fitted on the contained single showers (``stats.sampling_fraction``)."""
    return stats.sampling_fraction(ss.e_vis, ss.p, ss.fold, use=ss.contained)


def energy_residuals(ss: SingleShowers, cf: stats.CrossFit | None,
                     sf: stats.SamplingFraction | None = None) -> dict[str, np.ndarray]:
    """p̂/p − 1 for each readout's network and, with ``cf``, Tamás's calibrated energy sum ("sum"); with ``sf``, the
    energy sum divided by the sampling fraction ("sf")."""
    out = {r: ss.p_hat[r] / ss.p - 1.0 for r in ss.readouts}
    if cf is not None:
        out["sum"] = cf.p_hat(ss.e_vis, ss.fold) / ss.p - 1.0
    if sf is not None:
        out["sf"] = sf.p_hat(ss.e_vis, ss.fold) / ss.p - 1.0
    return out


def angle_residuals_mrad(ss: SingleShowers) -> dict[str, np.ndarray]:
    """θ̂ − θ in mrad for each readout's angle network."""
    return {r: (ss.theta_hat[r] - ss.theta) * 1e3 for r in ss.readouts}


def _seed(code: int, k: int, subset: str | None) -> tuple:
    return (stats.SEED, code, k) if subset is None else (stats.SEED, code, k, SUBSET_CODE[subset])


def per_bin(residual: np.ndarray, bins: np.ndarray, n_bins: int, code: int, subset: str | None = None,
            mask: np.ndarray | None = None) -> list[stats.Resolution]:
    """σ68 and the median of the residuals in each bin (exact bootstrap, seed (42, code, bin[, subset])).

    ``subset`` names the showers ``mask`` keeps (all when both are None): the seed follows the name, so a subset's
    numbers are the same wherever they are quoted.
    """
    if (subset is None) != (mask is None):
        raise ValueError("pass a subset's name together with its mask")
    m = np.ones(bins.shape, bool) if mask is None else np.asarray(mask, bool)
    return [stats.resolution_iid(residual[m & (bins == k)], seed=_seed(code, k, subset)) for k in range(n_bins)]


def over_range(residual: np.ndarray, p: np.ndarray, lo: float, hi: float, code: int, subset: str | None = None,
               mask: np.ndarray | None = None) -> stats.Resolution:
    """σ68 and the median over lo ≤ p ≤ hi (the slide-6 table's ranges), of a subset when given (as :func:`per_bin`)."""
    if (subset is None) != (mask is None):
        raise ValueError("pass a subset's name together with its mask")
    sel = (p >= lo) & (p <= hi)
    if mask is not None:
        sel &= np.asarray(mask, bool)
    seed = (stats.SEED, code, RANGE_SEED_BIN, int(lo), int(hi))
    if subset is not None:
        seed = seed + (SUBSET_CODE[subset],)
    return stats.resolution_iid(residual[sel], seed=seed)
