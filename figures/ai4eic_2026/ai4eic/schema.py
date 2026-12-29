"""The layout of the v3 dashboard tables: the one definition every module of this package reads.

The tables are written by Tamás's ``lib/scripts/v3_dashboard.py`` (tool 1.0; particle issue #4), one dataset folder
per species and readout, ``v3_<species>_<readout>/`` holding ``part-NNNNN.parquet`` and ``_manifest.json``:

- the packaged ``hits_all_models`` layout (schema version 2) without the two contribution times: 67 columns;
- one row per hit of each shower of a test pair (particle issue #5), rows sorted by (event_number, particle_origin, z,
  cellID); a cell hit by both showers is one 'A' and one 'B' row with its own shower's energy, and there are no 'A+B'
  rows;
- float32 except ``energy`` (float64); ``event_number`` int32, ``overlap`` int16, ``cellID`` int64, ``particle_origin``
  string;
- the v3 networks were trained in absolute coordinates only, so the 20 local and trans network columns are 0;
- the parts hold whole pairs, the manifest lists them (never glob a folder), and the three readouts of a species hold
  the same rows in the same order: only their network columns differ.

Column meanings (the manifest's ``conventions``):

- ``segmentation_absolute_pred``: the network's A share of the hit's readout cell (tower x channel), oriented per pair;
- ``segmentation_absolute_true``: the true A share of the hit's 60-layer cell, E_A / (E_A + E_B);
- ``energy_absolute_pred`` / ``_true``: the predicted and true momentum (GeV/c) of the row's shower;
- ``angle_absolute_pred`` / ``_true``: the same for the polar angle (rad);
- ``*_gradcam`` in [0, 1] and ``*_shapcam`` in [-1, 1], normalised per pair (segmentation) or per shower (energy,
  angle), computed on the tokens (tower x channel): a hit takes its token's value, so a per-channel sum must count
  every token once.
"""

from __future__ import annotations

import math

import numpy as np

SPECIES = ("proton", "pion", "electron")

#: Layers per channel of each readout the v3 tables hold, finest first.
READOUTS: dict[str, tuple[int, ...]] = {
    "60": (1,) * 60,
    "hw1": (3, 2, 2, 2, 2, 3, 3, 3, 8, 8, 8, 8, 8),
    "epic7": (5, 5, 10, 10, 10, 10, 10),
}
#: Partitions slide 13 names that the tables do not hold. ePIC 8 is lfhcal.xml tag 26.09.0; "dp6_issue3" is the
#: DP <= 6 layout of particle issue #3 on the earlier pairs (recomputed on v3 by partitions.py).
OTHER_PARTITIONS: dict[str, tuple[int, ...]] = {
    "f7": (5, 5, 5, 5, 10, 15, 15),
    "epic8": (5, 5, 5, 5, 10, 10, 10, 10),
    "dp6_issue3": (3, 3, 3, 3, 3, 4, 5, 6, 6, 6, 6, 6, 6),
}
READOUT_LABELS = {"60": "60 layers", "hw1": "hw#1 (13 ch)", "epic7": "ePIC 7 ch"}

N_LAYERS = 60
Z_FIRST_MM = 3662.4          # the first layer's z (raw detector z)
LAYER_PITCH_MM = 20.5
SHIFT_Z_MM = 3649.0          # the deck's and calosrv's depth label: Z = z - 3649 mm

MODELS = ("angle", "energy", "segmentation")
FRAMES = ("absolute", "local", "trans")
FIELDS = ("pred", "true", "gradcam", "shapcam")

#: Columns derived from others and not carried (the manifest's ``dropped_derivable``).
_DERIVED = {"angle_local_true", "angle_trans_true", "energy_local_true", "energy_trans_true"}


def _columns() -> tuple[str, ...]:
    cols = ["event_number", "overlap", "cellID", "x", "y", "z", "energy", "particle_origin",
            "incoming_momentum_A", "incoming_momentum_B", "incoming_theta_A", "incoming_theta_B",
            "incoming_phi_A", "incoming_phi_B"]
    for suffix in ("", "_trans", "_local"):
        for shower in "AB":
            cols += [f"centroid_{shower}_{a}{suffix}" for a in "xyz"]
        cols.append(f"centroid_AB_distance{suffix}")
    for m in MODELS:
        for f in FRAMES:
            cols += [f"{m}_{f}_{k}" for k in FIELDS if f"{m}_{f}_{k}" not in _DERIVED]
    return tuple(cols)


#: The 67 columns, in file order.
COLUMNS: tuple[str, ...] = _columns()
assert len(COLUMNS) == 67, len(COLUMNS)

#: Non-float32 columns; every other column is float32.
ARROW_TYPES: dict[str, str] = {"event_number": "int32", "overlap": "int16", "cellID": "int64",
                               "particle_origin": "string", "energy": "double"}


def arrow_type(column: str) -> str:
    """The column's Arrow type name as ``str(pyarrow type)`` prints it: int32, int16, int64, string, double or float."""
    return ARROW_TYPES.get(column, "float")


#: The local and trans network columns, all 0 in v3.
ZERO_COLUMNS: tuple[str, ...] = tuple(c for c in COLUMNS
                                      if any(c.startswith(f"{m}_{f}_") for m in MODELS for f in ("local", "trans")))
assert len(ZERO_COLUMNS) == 20, len(ZERO_COLUMNS)

SORT_KEY = ("event_number", "particle_origin", "z", "cellID")
ORIGINS = ("A", "B")
OVERLAP_CLASSES = (0, 10, 20, 30, 40)    # the pair's class of particle issue #5 (40 stands for 40+ %)

#: calosrv's v2 hit layout is these 67 columns plus the two contribution times, which v3 does not carry.
CONTRIBUTION_TIMES = ("earliest_contribution_time_A", "earliest_contribution_time_B")

MANIFEST_NAME = "_manifest.json"
SCHEMA_NAME = "hits_all_models"
SCHEMA_VERSION = 2


def table_dir_name(species: str, readout: str) -> str:
    """The dataset folder's name: ``v3_<species>_<readout>``."""
    return f"v3_{species}_{readout}"


def network_column(model: str, field: str, frame: str = "absolute") -> str:
    """``<model>_<frame>_<field>``, e.g. ``energy_absolute_pred``."""
    name = f"{model}_{frame}_{field}"
    if name not in COLUMNS:
        raise KeyError(name)
    return name


# ------------------------------------------------------------------------------------------------- binning --

#: Fine separation classes (mm, on ``centroid_AB_distance``), the last open-ended. Every class a figure uses is a
#: union of adjacent fine classes: 0-20, 20-50, 50-100, 100-200, 200-500, 500-1000, >= 1000, 0-50, >= 500, < 80.
D_EDGES_MM: tuple[float, ...] = (0.0, 10.0, 20.0, 30.0, 50.0, 80.0, 100.0, 150.0, 200.0, 300.0, 500.0, 700.0,
                                 1000.0, 1500.0, math.inf)

#: Momentum range of the v3 test pairs (GeV/c); p = 80 belongs to the top bin.
P_MIN, P_MAX = 0.0, 80.0


def d_class(d_mm: np.ndarray) -> np.ndarray:
    """Index of each separation's fine class in :data:`D_EDGES_MM` (int16; -1 for NaN or negative)."""
    d = np.asarray(d_mm, dtype=np.float64)
    idx = np.searchsorted(np.asarray(D_EDGES_MM), d, side="right") - 1
    bad = ~np.isfinite(d) | (d < 0)
    idx = np.where(bad, -1, np.minimum(idx, len(D_EDGES_MM) - 2))
    return idx.astype(np.int16)


def p_bin(p: np.ndarray, width: float) -> np.ndarray:
    """Momentum bin ``floor(p / width)`` with p = 80 in the top bin; -1 outside [0, 80] or NaN (int16)."""
    p = np.asarray(p, dtype=np.float64)
    n = int(round(P_MAX / width))
    ok = np.isfinite(p) & (p >= P_MIN) & (p <= P_MAX)
    idx = np.floor(np.where(ok, p, 0.0) / width).astype(np.int64)
    idx = np.where(p == P_MAX, n - 1, idx)
    return np.where(ok, idx, -1).astype(np.int16)


# ------------------------------------------------------------------------------------------------- frames --

def rebuild_frames(cx, cy, cz, p0, theta, phi):
    """Centroids in the per-shower translated and local frames: v3_dashboard.py ``frames()`` (float64).

    ``p0`` = (x, y, z) of the shower's entry point P0: the energy-weighted (x, y) centroid of its first populated layer,
    at that layer's z. trans = centroid - P0; local = R(theta, phi) applied to trans (calosrv's verify convention).
    """
    xt, yt, zt = (np.asarray(cx, np.float64) - p0[0], np.asarray(cy, np.float64) - p0[1],
                  np.asarray(cz, np.float64) - p0[2])
    ct, st, cp, sp = np.cos(theta), np.sin(theta), np.cos(phi), np.sin(phi)
    xl = xt * ct * cp + yt * ct * sp - zt * st
    yl = -xt * sp + yt * cp
    zl = xt * st * cp + yt * st * sp + zt * ct
    return (xt, yt, zt), (xl, yl, zl)
