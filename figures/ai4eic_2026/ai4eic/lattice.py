"""The detector lattice as the data hold it, and the readouts' channel maps.

Positions come from the stored coordinates, never from an index times a pitch (CLAUDE.md, "Irregular Detector
Lattices"): the layers are the distinct stored z values, each mapped to its ordinal on the nominal 60-layer grid
only after checking it lies on that grid; a tower is a distinct stored (x, y) column, keyed by the exact float32 bit
patterns of x and y, so the irregular x lattice (tight pairs 4.4 mm apart) needs no model at all.

A readout of widths (w_0, ..., w_{C-1}) sums layers a_c .. a_{c+1} - 1 into channel c. A summed readout does not
know a hit's layer, so a channel's depth is its centre: the mean of its layers' stored z values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import numpy as np

from . import schema

#: Largest |z - nominal| (mm) accepted for a stored layer position: float32 spacing near 4.9 m is 0.5 µm.
Z_GRID_TOL_MM = 0.01


def tower_key(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """One int64 per (x, y): the float32 bit patterns of x (high word) and y (low word); -0.0 is read as +0.0."""
    xb = (np.asarray(x, dtype=np.float32) + np.float32(0.0)).view(np.uint32).astype(np.uint64)
    yb = (np.asarray(y, dtype=np.float32) + np.float32(0.0)).view(np.uint32).astype(np.uint64)
    return ((xb << np.uint64(32)) | yb).view(np.int64)


def channel_of_layer(widths: Sequence[int], n_layers: int = schema.N_LAYERS) -> np.ndarray:
    """The channel index of every layer (int16), for a widths tuple summing to ``n_layers``."""
    w = np.asarray(widths, dtype=np.int64)
    if w.ndim != 1 or w.size == 0 or np.any(w < 1) or int(w.sum()) != n_layers:
        raise ValueError(f"widths {tuple(widths)} must be positive and sum to {n_layers}")
    return np.repeat(np.arange(w.size), w).astype(np.int16)


@dataclass(frozen=True)
class Lattice:
    """The layers and towers of one table, read from its stored coordinates."""

    #: Stored z (mm, float64) of each layer ordinal 0 .. 59; a layer no row populates keeps its nominal z.
    layer_z: np.ndarray
    #: Whether each layer's z was read from the data (False: nominal, no row populates it).
    layer_seen: np.ndarray
    #: The distinct stored z values (float32, sorted) and their layer ordinals.
    z_values: np.ndarray
    z_layer: np.ndarray
    #: The distinct towers: sorted int64 keys (:func:`tower_key`) and their stored x, y (float32).
    tower_keys: np.ndarray
    tower_x: np.ndarray
    tower_y: np.ndarray
    #: Largest |stored z - nominal z| over the distinct values (mm).
    z_max_offset_mm: float = 0.0
    readout_widths: dict = field(default_factory=dict)

    @property
    def n_layers(self) -> int:
        return int(self.layer_z.size)

    @property
    def n_towers(self) -> int:
        return int(self.tower_keys.size)

    def layer_of_z(self, z: np.ndarray) -> np.ndarray:
        """Layer ordinal (int16) of each stored z; every value must be one of the lattice's distinct values."""
        z = np.asarray(z, dtype=np.float32)
        i = np.searchsorted(self.z_values, z)
        i = np.minimum(i, self.z_values.size - 1)
        bad = self.z_values[i] != z
        if np.any(bad):
            raise ValueError(f"{int(bad.sum())} rows have a z outside the lattice, e.g. {float(z[bad][0])!r} mm")
        return self.z_layer[i]

    def tower_of(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Tower index (int32) of each (x, y); every pair must be one of the lattice's towers."""
        k = tower_key(x, y)
        i = np.searchsorted(self.tower_keys, k)
        i = np.minimum(i, self.tower_keys.size - 1)
        bad = self.tower_keys[i] != k
        if np.any(bad):
            raise ValueError(f"{int(bad.sum())} rows have an (x, y) outside the lattice")
        return i.astype(np.int32)

    def channel_map(self, readout: str) -> np.ndarray:
        """Channel index of every layer under ``readout`` (its widths from the manifest, else the schema's)."""
        return channel_of_layer(self.widths(readout), self.n_layers)

    def widths(self, readout: str) -> tuple[int, ...]:
        return tuple(self.readout_widths.get(readout, schema.READOUTS[readout]))

    def channel_z(self, readout: str) -> np.ndarray:
        """The depth of each channel of ``readout``: the mean of its layers' stored z (mm, float64)."""
        ch = self.channel_map(readout)
        return np.bincount(ch, weights=self.layer_z) / np.bincount(ch)

    def layer_channel_z(self, readout: str) -> np.ndarray:
        """For every layer, the depth its channel reports under ``readout`` (mm, float64)."""
        return self.channel_z(readout)[self.channel_map(readout)]

    def as_dict(self) -> dict:
        return {"layer_z_mm": [float(v) for v in self.layer_z], "layer_seen": [bool(v) for v in self.layer_seen],
                "n_towers": self.n_towers, "z_max_offset_mm": self.z_max_offset_mm,
                "readouts": {r: {"widths": list(self.widths(r)),
                                 "channel_z_mm": [float(v) for v in self.channel_z(r)]}
                             for r in self.readout_widths}}


def build(z_values: np.ndarray, x: np.ndarray, y: np.ndarray, readout_widths: dict | None = None,
          *, n_layers: int = schema.N_LAYERS, z_first: float = schema.Z_FIRST_MM,
          pitch: float = schema.LAYER_PITCH_MM) -> Lattice:
    """A lattice from the distinct stored z values and the distinct stored (x, y) pairs of a table.

    Each distinct z is mapped to the nominal layer whose position it lies within :data:`Z_GRID_TOL_MM` of; a value
    on no layer, or two values on one layer, is an error.
    """
    zv = np.unique(np.asarray(z_values, dtype=np.float32))
    if zv.size == 0:
        raise ValueError("no z values")
    nominal = z_first + pitch * np.arange(n_layers)
    k = np.rint((zv.astype(np.float64) - z_first) / pitch).astype(np.int64)
    off_range = (k < 0) | (k >= n_layers)
    if np.any(off_range):
        raise ValueError(f"z values off the {n_layers}-layer grid: {zv[off_range][:5].tolist()}")
    offset = np.abs(zv.astype(np.float64) - nominal[k])
    if np.any(offset > Z_GRID_TOL_MM):
        raise ValueError(f"z values more than {Z_GRID_TOL_MM} mm off the layer grid: "
                         f"{zv[offset > Z_GRID_TOL_MM][:5].tolist()}")
    if np.unique(k).size != k.size:
        raise ValueError("two distinct z values map to one layer")
    layer_z = nominal.copy()
    layer_z[k] = zv.astype(np.float64)
    seen = np.zeros(n_layers, dtype=bool)
    seen[k] = True
    keys = tower_key(x, y)
    order = np.argsort(keys, kind="stable")
    keys, xs, ys = keys[order], np.asarray(x, np.float32)[order], np.asarray(y, np.float32)[order]
    keep = np.r_[True, keys[1:] != keys[:-1]]
    widths = {r: tuple(int(v) for v in w) for r, w in (readout_widths or {}).items()}
    for r, w in widths.items():
        channel_of_layer(w, n_layers)
    return Lattice(layer_z=layer_z, layer_seen=seen, z_values=zv, z_layer=k.astype(np.int16),
                   tower_keys=keys[keep], tower_x=xs[keep] + np.float32(0.0), tower_y=ys[keep] + np.float32(0.0),
                   z_max_offset_mm=float(offset.max()), readout_widths=widths)


def from_parts(paths: Sequence, readout_widths: dict | None = None, *, con=None) -> Lattice:
    """A lattice from a table's part files, by two DuckDB scans (DISTINCT z; DISTINCT x, y)."""
    import duckdb

    own = con is None
    con = duckdb.connect() if own else con
    try:
        files = [str(p) for p in paths]
        z = con.execute("SELECT DISTINCT z FROM read_parquet(?)", [files]).fetchnumpy()["z"]
        xy = con.execute("SELECT DISTINCT x + 0.0::FLOAT AS x, y + 0.0::FLOAT AS y FROM read_parquet(?)",
                         [files]).fetchnumpy()
    finally:
        if own:
            con.close()
    return build(np.asarray(z), np.asarray(xy["x"]), np.asarray(xy["y"]), readout_widths)
