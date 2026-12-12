"""F8's geometry: showers in the dashboard's Local frame, splatted onto a display grid, and the readouts' seams there.

**The frame** (calosrv ``grid/frame.py`` ``per_shower_local``, ``rotation_matrix``): every hit of a shower is moved by
p′ = R(θ, φ)(p − P₀), P₀ the energy-weighted (x, y) of the shower's first populated layer at that layer's z, θ and φ
the shower's true direction, R = R_y(θ)R_z(φ), so the shower's direction lies along +w. Axes u, v, w (the dashboard's
x′, y′, z′). A pair is drawn whole in one shower's frame (the *frame shower*): one rigid motion for every hit, so
distances and the detector's planes survive it exactly.

**Splatting** (calosrv ``grid/footprint.py``, the Event Inspector's Local panels): each cell is its measured box,
48.27 × 48.6 mm by the layer pitch, sampled by k × k × k_z equal sub-deposits that are rotated with the shower and
binned on a uniform grid; never point binning, which combs against the irregular lattice. Energy is conserved; a
sub-deposit outside the window is counted outside.

**Seams.** The detector's layers are planes of constant z. In the frame, z − z_P₀ = −u sin θ + w cos θ (the third
column of R), so the plane z_P₀ + s is the line w = s / cos θ + u tan θ on u–w, whatever φ: a readout's channel
boundary between layers L − 1 and L is the line of s = (z_{L−1} + z_L)/2 − z_P₀, with the stored layer z (never an
index times a pitch). On u–v a plane projects onto the whole panel, so the u–v view carries no seams.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

#: The measured cell footprint (calosrv ``footprint_from_occupancy``) and its sub-deposits.
FOOTPRINT_MM = (48.27, 48.6)
SUB_K = 4
SUB_KZ = 2
#: The display grid.
BIN_MM = 20.0
#: Hits per chunk of the splat (each becomes SUB_K² · SUB_KZ sub-deposits).
CHUNK_HITS = 150_000

#: The columns every F8 file holds (``extract_extra.py``); org is 0 for shower A, 1 for B.
HIT_COLUMNS = ("event_number", "org", "x", "y", "z", "energy", "p", "theta", "phi")


@dataclass
class Hits:
    """One file's hit rows, grouped by shower (event_number, org) in ``key`` order."""

    event: np.ndarray            # per hit
    org: np.ndarray
    xyz: np.ndarray              # (n, 3) mm, detector frame
    energy: np.ndarray
    columns: dict                # name -> per-hit array (the network columns, seg_true, …)
    key: np.ndarray              # per shower: event * 2 + org, sorted
    inv: np.ndarray              # per hit: its shower's index in ``key``
    p: np.ndarray                # per shower
    theta: np.ndarray
    phi: np.ndarray
    dropped_rows: int = 0        # rows without a positive, finite energy, a finite position or column

    @property
    def n_showers(self) -> int:
        return int(self.key.size)


def read_hits(path: Path | str, columns=()) -> Hits:
    """The rows of an F8 file (``extract_extra.py``), with the given extra columns."""
    import pyarrow.parquet as pq

    want = list(HIT_COLUMNS) + [c for c in columns if c not in HIT_COLUMNS]
    t = pq.read_table(path, columns=want)
    a = {c: t.column(c).combine_chunks().to_numpy(zero_copy_only=False) for c in want}
    xyz = np.column_stack([a["x"], a["y"], a["z"]]).astype(np.float64)
    e = a["energy"].astype(np.float64)
    ok = np.isfinite(e) & (e > 0) & np.isfinite(xyz).all(axis=1)
    for c in columns:
        ok &= np.isfinite(a[c].astype(np.float64))
    ev = a["event_number"].astype(np.int64)[ok]
    org = a["org"].astype(np.int64)[ok]
    key_hit = ev * 2 + org
    key, first, inv = np.unique(key_hit, return_index=True, return_inverse=True)
    return Hits(ev, org, xyz[ok], e[ok], {c: a[c][ok].astype(np.float64) for c in columns}, key, inv.ravel(),
                a["p"][ok][first].astype(np.float64), a["theta"][ok][first].astype(np.float64),
                a["phi"][ok][first].astype(np.float64), int(np.count_nonzero(~ok)))


def entry_points(h: Hits) -> tuple[np.ndarray, np.ndarray]:
    """Per shower: P₀ (n, 3), the energy-weighted (x, y) of its first populated layer at that layer's z; that z."""
    z = h.xyz[:, 2]
    zmin = np.full(h.n_showers, np.inf)
    np.minimum.at(zmin, h.inv, z)
    first = z == zmin[h.inv]
    w = np.bincount(h.inv[first], weights=h.energy[first], minlength=h.n_showers)
    px = np.bincount(h.inv[first], weights=(h.energy * h.xyz[:, 0])[first], minlength=h.n_showers) / w
    py = np.bincount(h.inv[first], weights=(h.energy * h.xyz[:, 1])[first], minlength=h.n_showers) / w
    return np.column_stack([px, py, zmin]), zmin


def first_layer(zmin: np.ndarray, layer_z: np.ndarray) -> np.ndarray:
    """The ordinal of each shower's first populated layer, by the nearest stored layer z."""
    lz = np.asarray(layer_z, dtype=np.float64)
    return np.abs(zmin[:, None] - lz[None, :]).argmin(axis=1)


@dataclass(frozen=True)
class Motion:
    """p′ = R (p − anchor), per hit (``r`` (n, 3, 3) or (3, 3); ``anchor`` (n, 3) or (3,))."""

    r: np.ndarray
    anchor: np.ndarray

    def apply(self, p: np.ndarray) -> np.ndarray:
        d = np.asarray(p, dtype=np.float64) - self.anchor
        if self.r.ndim == 2:
            return d @ self.r.T
        return np.einsum("nij,nj->ni", self.r, d)

    def take(self, sl) -> "Motion":
        """The motion of the hits ``sl`` (itself when it is one rigid motion)."""
        return self if self.r.ndim == 2 else Motion(self.r[sl], self.anchor[sl])


def rotation(theta, phi) -> np.ndarray:
    from calosrv.grid import frame as fr

    return fr.rotation_matrix(theta, phi)


def own_frames(h: Hits, p0: np.ndarray, idx: np.ndarray) -> Motion:
    """The hits ``idx``, each in its own shower's Local frame."""
    s = h.inv[idx]
    return Motion(rotation(h.theta, h.phi)[s], p0[s])


def frame_of_shower(h: Hits, p0: np.ndarray, s: int) -> Motion:
    """Any hits in shower ``s``'s Local frame: one rigid motion for all of them."""
    return Motion(rotation(h.theta[s], h.phi[s]), p0[s])


@dataclass
class Grid:
    """A uniform display grid: ``edges`` per axis (mm), the axes named (0 = u, 1 = v, 2 = w)."""

    axes: tuple[int, int]
    edges: tuple[np.ndarray, np.ndarray]

    @property
    def shape(self) -> tuple[int, int]:
        return (self.edges[0].size - 1, self.edges[1].size - 1)

    @property
    def extent(self) -> tuple[float, float, float, float]:
        """(left, right, bottom, top) for imshow with axis 1 across and axis 0 up."""
        return (float(self.edges[1][0]), float(self.edges[1][-1]), float(self.edges[0][0]),
                float(self.edges[0][-1]))

    def span(self, i: int) -> float:
        return float(self.edges[i][-1] - self.edges[i][0])

    def crop(self, inner: "Grid") -> tuple[slice, slice]:
        """The index ranges of ``inner`` within this grid (same axes and bin, edges on this grid's)."""
        if inner.axes != self.axes:
            raise ValueError(f"crop: axes {inner.axes} against {self.axes}")
        out = []
        for a in (0, 1):
            step = self.edges[a][1] - self.edges[a][0]
            i0 = int(round((inner.edges[a][0] - self.edges[a][0]) / step))
            i1 = i0 + inner.edges[a].size - 1
            if i0 < 0 or i1 > self.edges[a].size - 1 or not np.allclose(self.edges[a][i0:i1 + 1], inner.edges[a]):
                raise ValueError("crop: the inner grid is not on this grid")
            out.append(slice(i0, i1))
        return out[0], out[1]


@dataclass
class Splat:
    """Rasters (one per weight name) on a grid, and the weight outside it."""

    grid: Grid
    maps: dict
    outside: dict
    total: dict
    k: int
    k_z: int
    info: dict = field(default_factory=dict)


def splat(xyz: np.ndarray, motion: Motion, weights: dict, grid: Grid, *, k: int = SUB_K, k_z: int = SUB_KZ,
          layer_pitch: float = 20.5, footprint=FOOTPRINT_MM, chunk: int = CHUNK_HITS) -> Splat:
    """Splat every hit's box as k × k × k_z rotated sub-deposits onto ``grid`` (calosrv's Local-frame rule).

    ``weights``: name -> per-hit weight (energy, CAM × energy, …); each sub-deposit carries 1/m of it. The weight
    outside the grid is the total less the weight binned.
    """
    from calosrv.grid import footprint as fp

    offs = fp.subdeposit_offsets((footprint[0], footprint[1], layer_pitch), k, k_z)        # (m, 3) cell axes
    m = offs.shape[0]
    shape = grid.shape
    maps = {n: np.zeros(shape) for n in weights}
    total = {n: float(np.sum(w)) for n, w in weights.items()}
    a0, a1 = grid.axes
    e0, e1 = grid.edges
    p0, p1 = e0[1] - e0[0], e1[1] - e1[0]
    n = xyz.shape[0]
    for lo in range(0, n, chunk):
        sl = slice(lo, min(n, lo + chunk))
        part = motion.take(sl)
        centre = part.apply(xyz[sl])                                                        # (c, 3)
        r = part.r
        rot = offs @ r.T if r.ndim == 2 else np.einsum("nij,mj->nmi", r, offs)             # (m, 3) | (c, m, 3)
        pts = centre[:, None, :] + rot                                                      # (c, m, 3)
        i0 = np.floor((pts[..., a0] - e0[0]) / p0).astype(np.int64)
        i1 = np.floor((pts[..., a1] - e1[0]) / p1).astype(np.int64)
        inside = (i0 >= 0) & (i0 < shape[0]) & (i1 >= 0) & (i1 < shape[1])
        flat = (i0 * shape[1] + i1)[inside]
        for name, w in weights.items():
            ww = np.broadcast_to((np.asarray(w[sl], dtype=np.float64) / m)[:, None], inside.shape)
            maps[name] += np.bincount(flat, weights=ww[inside], minlength=shape[0] * shape[1]).reshape(shape)
    outside = {n: total[n] - float(maps[n].sum()) for n in weights}
    return Splat(grid, maps, outside, total, k, k_z)


def snap_out(lo: float, hi: float, step: float = BIN_MM) -> tuple[float, float]:
    return float(np.floor(lo / step) * step), float(np.ceil(hi / step) * step)


def weighted_quantiles(values: np.ndarray, weights: np.ndarray, probs) -> np.ndarray:
    o = np.argsort(values, kind="stable")
    c = np.cumsum(weights[o])
    c /= c[-1]
    return np.interp(np.asarray(probs, dtype=np.float64), c, values[o])


# -------------------------------------------------------------------------------------------------- seams --

def seam_depths(layer_z: np.ndarray, edges_layers, z_ref: float) -> np.ndarray:
    """Depths s (mm below ``z_ref``) of the boundaries between channels: midway between the stored layer z on either
    side of each inner edge (``edges_layers`` the readout's cumulative layer edges, 0 … L)."""
    lz = np.asarray(layer_z, dtype=np.float64)
    inner = [int(e) for e in edges_layers[1:-1]]
    return np.array([0.5 * (lz[e - 1] + lz[e]) - z_ref for e in inner])


def faces(layer_z: np.ndarray, z_ref: float) -> tuple[float, float]:
    """The front and back faces (mm below ``z_ref``): half a layer pitch outside the first and last stored z."""
    lz = np.asarray(layer_z, dtype=np.float64)
    return float(lz[0] - 0.5 * (lz[1] - lz[0]) - z_ref), float(lz[-1] + 0.5 * (lz[-1] - lz[-2]) - z_ref)


def seam_w(s: float, theta: float, u) -> np.ndarray:
    """w of the plane z = z_ref + s at u, in a frame of polar angle θ (its line on u–w)."""
    return s / np.cos(theta) + np.asarray(u, dtype=np.float64) * np.tan(theta)


def seam_spread(s_values, theta_lo: float, theta_hi: float, theta_c: float, u_half: float) -> float:
    """The largest |Δw| over the window |u| ≤ u_half between a seam at θ in [θ_lo, θ_hi] and the one drawn at θ_c."""
    u = np.array([-u_half, u_half])
    worst = 0.0
    for s in s_values:
        for t in (theta_lo, theta_hi):
            worst = max(worst, float(np.max(np.abs(seam_w(s, t, u) - seam_w(s, theta_c, u)))))
    return worst
