"""One chunk of whole pairs, with the per-row indices every accumulator shares.

Rows are sorted by (event_number, particle_origin, z, cellID) (``source.lockstep`` checks it), so a pair is a
contiguous run of rows and, inside it, shower A's rows precede shower B's. Indices:

- ``pair_id``: the pair's ordinal in the chunk (0 .. n_pairs - 1); ``pair_first``: the first row of each pair;
- ``slot_id`` = 2 * pair_id + (origin == 'B'): one *shower slot* per (pair, shower), 2 * n_pairs slots; a slot with
  no rows (a shower with no hit) is possible and is handled as empty;
- ``layer``: the 60-layer ordinal from the stored z (``Lattice.layer_of_z``); ``tower``: the (x, y) column's index.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .lattice import Lattice


def running_max(old: float, values) -> float:
    """The larger of a check's running maximum ``old`` and the largest of ``values``, keeping a NaN from either.

    Python's ``max(0.0, nan)`` is 0.0, so a NaN in a checked quantity would vanish from a running maximum and its
    check would pass. Kept, a NaN fails the check: ``nan <= tolerance`` is False.
    """
    new = float(np.max(values))
    return float("nan") if np.isnan(old) or np.isnan(new) else max(float(old), new)

#: Columns read from the 60-layer table only: the rows, the pair and shower truth.
COMMON = ("x", "y", "z", "energy", "overlap",
          "incoming_momentum_A", "incoming_momentum_B", "incoming_theta_A", "incoming_theta_B",
          "incoming_phi_A", "incoming_phi_B",
          "centroid_A_x", "centroid_A_y", "centroid_A_z", "centroid_B_x", "centroid_B_y", "centroid_B_z",
          "centroid_AB_distance",
          "segmentation_absolute_true", "energy_absolute_true", "angle_absolute_true")
#: Columns read from every readout's table: its networks' outputs and maps.
NETWORK = ("segmentation_absolute_pred", "energy_absolute_pred", "angle_absolute_pred",
           "energy_absolute_gradcam", "energy_absolute_shapcam", "angle_absolute_gradcam", "angle_absolute_shapcam",
           "segmentation_absolute_gradcam", "segmentation_absolute_shapcam")
#: Per-pair columns: constant over a pair's rows (checked).
PAIR_COLUMNS = ("overlap", "incoming_momentum_A", "incoming_momentum_B", "incoming_theta_A", "incoming_theta_B",
                "incoming_phi_A", "incoming_phi_B", "centroid_A_x", "centroid_A_y", "centroid_A_z",
                "centroid_B_x", "centroid_B_y", "centroid_B_z", "centroid_AB_distance")
#: Per-shower network columns: constant over a shower's rows (checked).
SHOWER_COLUMNS = ("energy_absolute_pred", "angle_absolute_pred", "energy_absolute_true", "angle_absolute_true")

REFERENCE = "60"


def columns_by_readout(readouts) -> dict[str, tuple[str, ...]]:
    """The columns ``source.lockstep`` reads from each readout's table (the key columns are added there)."""
    if REFERENCE not in readouts:
        raise ValueError(f"the {REFERENCE!r} readout must be read: it carries the rows' truth")
    return {r: (COMMON + NETWORK) if r == REFERENCE else NETWORK for r in readouts}


@dataclass
class PairChunk:
    rows: dict[str, np.ndarray]                    # the reference table's columns (``particle_origin`` as is_b)
    net: dict[str, dict[str, np.ndarray]]          # per readout: its network columns
    lattice: Lattice
    n_rows: int
    n_pairs: int
    pair_id: np.ndarray
    pair_first: np.ndarray
    is_b: np.ndarray
    slot_id: np.ndarray
    layer: np.ndarray
    tower: np.ndarray
    energy: np.ndarray
    _cache: dict = field(default_factory=dict, repr=False)

    @property
    def n_slots(self) -> int:
        return 2 * self.n_pairs

    @property
    def readouts(self) -> tuple[str, ...]:
        return tuple(self.net)

    def f64(self, name: str) -> np.ndarray:
        """A reference column as float64 (cached)."""
        if name not in self._cache:
            self._cache[name] = self.rows[name].astype(np.float64)
        return self._cache[name]

    def pair_value(self, name: str) -> np.ndarray:
        """A per-pair column at each pair's first row (its own dtype)."""
        return self.rows[name][self.pair_first]

    def slot_first(self) -> np.ndarray:
        """The first row of each slot, -1 for a slot with no rows (int64, length n_slots)."""
        if "slot_first" not in self._cache:
            starts = np.flatnonzero(np.r_[True, self.slot_id[1:] != self.slot_id[:-1]]) if self.n_rows else \
                np.empty(0, np.int64)
            first = np.full(self.n_slots, -1, np.int64)
            first[self.slot_id[starts]] = starts
            self._cache["slot_first"] = first
        return self._cache["slot_first"]

    def slot_value(self, values: np.ndarray, fill=np.nan) -> np.ndarray:
        """A per-shower row column at each slot's first row (float64), ``fill`` for an empty slot."""
        first = self.slot_first()
        out = np.full(self.n_slots, fill, np.float64)
        has = first >= 0
        out[has] = values[first[has]]
        return out

    def not_constant(self, values: np.ndarray, per: str) -> int:
        """How many pairs (``per='pair'``) or slots (``per='slot'``) hold more than one value of a column."""
        if self.n_rows == 0:
            return 0
        if per == "pair":
            ref = values[self.pair_first][self.pair_id]
            idx, m = self.pair_id, self.n_pairs
        else:
            ref = values[self.slot_first()[self.slot_id]]
            idx, m = self.slot_id, self.n_slots
        diff = values != ref
        return int(np.count_nonzero(np.bincount(idx[diff], minlength=m)))

    def order_by_cell(self) -> np.ndarray:
        """Row order sorted by (slot, tower, layer): each readout's tokens (tower x channel) are then contiguous."""
        if "order_cell" not in self._cache:
            key = (self.slot_id * self.lattice.n_towers + self.tower) * self.lattice.n_layers + self.layer
            self._cache["order_cell"] = np.argsort(key, kind="stable")
        return self._cache["order_cell"]


def make_chunk(data: dict[str, dict[str, np.ndarray]], lattice: Lattice) -> PairChunk:
    """A :class:`PairChunk` from one ``source.lockstep`` chunk."""
    rows = data[REFERENCE]
    ev = rows["event_number"]
    n = len(ev)
    change = np.r_[True, ev[1:] != ev[:-1]] if n else np.empty(0, bool)
    pair_first = np.flatnonzero(change).astype(np.int64)
    pair_id = (np.cumsum(change) - 1).astype(np.int64)
    is_b = rows["is_b"].astype(bool)
    slot_id = 2 * pair_id + is_b
    layer = lattice.layer_of_z(rows["z"]).astype(np.int64) if n else np.empty(0, np.int64)
    tower = lattice.tower_of(rows["x"], rows["y"]).astype(np.int64) if n else np.empty(0, np.int64)
    net = {r: {c: d[c] for c in NETWORK} for r, d in data.items()}
    return PairChunk(rows=rows, net=net, lattice=lattice, n_rows=n, n_pairs=int(pair_first.size), pair_id=pair_id,
                     pair_first=pair_first, is_b=is_b, slot_id=slot_id, layer=layer, tower=tower,
                     energy=rows["energy"].astype(np.float64))
