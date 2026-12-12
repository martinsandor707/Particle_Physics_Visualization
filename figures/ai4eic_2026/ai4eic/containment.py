"""Which showers the calorimeter contains: the true shower axis inside the active area at every layer.

**Why.** Every shower points at the detector origin (its incident direction is the ray from the origin through its
entry point), and the face is a ring: a hole round the beam pipe and an outer edge, a polygon at r ≈ 2.68–2.82 m (cell
centres). The data cover θ = 3–36°, so a shower with θ above about 28° has its axis leave through the outer side before
the back face. 36% of the test showers do so, in every species and momentum bin. Hadrons lose energy there (a leaking
pion's median response is 0.82 → 0.74 of a contained one's, 10–20 → 70–80 GeV/c), and that low tail, not sampling,
sets the energy sum's σ68 (Novitzky's slide-6 question, 2026-12-12).

**The rule** (the investigation's, ``data/dev/scratch_ai4eic/novitzky/i1_hadron_resolution/geom.py``):

- the face is rasterised at :data:`PIXEL_MM` from the occupied cell centres (x, y): a pixel is covered when a cell
  centre lies within :data:`COVER_RADIUS_MM` (half the diagonal of a 48.3 × 52.4 mm pitch, so no gap opens between
  cells; the edge is therefore placed up to about 12 mm outside the true cell edge);
- an uncovered pixel is outside only if it connects to the image border or to the beam hole at the origin, so a gap
  inside the ring (a cell no shower hit) is filled;
- the axis at layer l is (z_l tanθ cos φ, z_l tanθ sin φ), z_l the layer's stored centre (raw z, from the origin);
- a shower is **contained** when the axis lies in a covered pixel at all of the lattice's layers (``n_in = L``); it
  **leaks** otherwise (``first_out`` is the first layer outside).

**The occupied cells** come from the data: the distinct (x, y) of every hit in the per-hit files the aggregates hold
(``face_cells.parquet`` written by ``extract_extra.py`` over the whole 60-layer table when present, the dashboard
samples otherwise). The two give the same 8,752 cells on the v3 tables.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

PIXEL_MM = 10.0
#: Half-width of the rasterised square (mm): beyond every cell centre of the lattice (|x|, |y| ≤ 2,602 mm).
HALF_SPAN_MM = 2900.0
COVER_RADIUS_MM = 36.0
#: Cell positions are rounded to this (mm) before taking the distinct ones (float32 noise).
ROUND_MM = 0.1
RULE = ("contained: the true shower axis, the ray from the detector origin along (θ, φ), lies inside the active area "
        f"at every layer; the face is rasterised at {PIXEL_MM:g} mm, a pixel covered when an occupied cell centre lies "
        f"within {COVER_RADIUS_MM:g} mm, with the gaps inside the ring filled")


@dataclass(frozen=True)
class Face:
    """The rasterised active area: ``cover[ix, iy]`` over pixels of :data:`PIXEL_MM` from −span to +span."""

    cover: np.ndarray
    n_cells: int
    filled: int          # uncovered pixels inside the ring that the fill counted as active
    source: str

    @property
    def n_pixels(self) -> int:
        return int(self.cover.shape[0])

    def covered(self, x, y) -> np.ndarray:
        """Whether each point (mm) lies on the active face (a point off the raster is outside)."""
        x, y = np.broadcast_arrays(np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64))
        finite = np.isfinite(x) & np.isfinite(y)
        ix = np.floor((np.where(finite, x, 0.0) + HALF_SPAN_MM) / PIXEL_MM).astype(np.int64)
        iy = np.floor((np.where(finite, y, 0.0) + HALF_SPAN_MM) / PIXEL_MM).astype(np.int64)
        n = self.n_pixels
        on = (ix >= 0) & (ix < n) & (iy >= 0) & (iy < n) & finite
        out = np.zeros(x.shape, dtype=bool)
        out[on] = self.cover[ix[on], iy[on]]
        return out


def face_from_cells(xy: np.ndarray, source: str = "cells") -> Face:
    """Rasterise the face from occupied cell centres ``xy`` (n, 2), in mm."""
    xy = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
    n = int(round(2 * HALF_SPAN_MM / PIXEL_MM))
    c = (np.arange(n) + 0.5) * PIXEL_MM - HALF_SPAN_MM
    cover = np.zeros((n, n), dtype=bool)
    reach = int(np.ceil(COVER_RADIUS_MM / PIXEL_MM)) + 1
    r2 = COVER_RADIUS_MM ** 2
    for x, y in xy:
        i0 = int(np.floor((x + HALF_SPAN_MM) / PIXEL_MM))
        j0 = int(np.floor((y + HALF_SPAN_MM) / PIXEL_MM))
        ii = np.arange(max(i0 - reach, 0), min(i0 + reach + 1, n))
        jj = np.arange(max(j0 - reach, 0), min(j0 + reach + 1, n))
        if ii.size == 0 or jj.size == 0:
            continue
        cover[np.ix_(ii, jj)] |= ((c[ii, None] - x) ** 2 + (c[None, jj] - y) ** 2) < r2
    # Outside = uncovered pixels connected to the border or to the beam hole (the centre pixel); the rest is filled.
    out = np.zeros_like(cover)
    out[0, :] = out[-1, :] = out[:, 0] = out[:, -1] = True
    out[n // 2, n // 2] = True
    out &= ~cover
    while True:
        p = np.pad(out, 1)
        grown = (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:] | out) & ~cover
        if np.array_equal(grown, out):
            break
        out = grown
    filled = int(np.count_nonzero(~cover & ~out))
    return Face(~out, int(xy.shape[0]), filled, source)


def distinct_cells(x, y) -> np.ndarray:
    """The distinct (x, y) cell centres (n, 2) of hit positions, rounded to :data:`ROUND_MM`."""
    xy = np.round(np.column_stack([np.asarray(x, np.float64), np.asarray(y, np.float64)]) / ROUND_MM) * ROUND_MM
    return np.unique(xy, axis=0)


def cells_from_aggregates(agg: Path | str, species: list[str]) -> tuple[np.ndarray, str]:
    """The occupied cells: ``<agg>/<species>/face_cells.parquet`` (every hit of the table) where present, else the
    distinct hit positions of the dashboard samples; the union over the species given."""
    import pyarrow.parquet as pq

    agg = Path(agg)
    parts, sources = [], []
    for s in species:
        full = agg / s / "face_cells.parquet"
        if full.is_file():
            t = pq.read_table(full, columns=["x", "y"])
            parts.append(np.column_stack([t["x"].to_numpy(), t["y"].to_numpy()]))
            sources.append(f"{s}: face_cells.parquet (every hit of the 60-layer table)")
            continue
        sample = agg / s / "dashboard_sample.parquet"
        if sample.is_file():
            f = pq.ParquetFile(sample)
            for rg in range(f.num_row_groups):
                t = f.read_row_group(rg, columns=["x", "y"])
                parts.append(distinct_cells(t["x"].to_numpy(), t["y"].to_numpy()))
            sources.append(f"{s}: dashboard_sample.parquet")
    if not parts:
        raise FileNotFoundError(f"{agg}: no face_cells.parquet or dashboard_sample.parquet for {species}")
    return distinct_cells(*np.concatenate(parts).T), "; ".join(sources)


@dataclass(frozen=True)
class Containment:
    n_in: np.ndarray         # layers (of L) with the axis inside the active area
    first_out: np.ndarray    # the first layer outside (L when contained)
    n_layers: int

    @property
    def contained(self) -> np.ndarray:
        return self.n_in == self.n_layers

    @property
    def leaking(self) -> np.ndarray:
        return ~self.contained


def axis_containment(face: Face, theta, phi, layer_z) -> Containment:
    """Where each axis (θ, φ) from the origin lies in the active area at the layers' z (mm, raw)."""
    t = np.tan(np.asarray(theta, dtype=np.float64))
    cx, cy = np.cos(np.asarray(phi, dtype=np.float64)), np.sin(np.asarray(phi, dtype=np.float64))
    z = np.asarray(layer_z, dtype=np.float64)
    inside = face.covered((z[None, :] * t[:, None]) * cx[:, None], (z[None, :] * t[:, None]) * cy[:, None])
    bad = ~np.isfinite(t) | ~np.isfinite(cx)
    inside[bad] = False
    n_in = inside.sum(axis=1).astype(np.int64)
    first_out = np.where(inside.all(axis=1), z.size, np.argmin(inside, axis=1)).astype(np.int64)
    return Containment(n_in, first_out, int(z.size))


_FACES: dict[str, Face] = {}


def face_for(root: Path | str) -> Face:
    """The face of an aggregates folder, from every species it holds (cached per folder)."""
    from . import schema

    key = str(Path(root).resolve())
    if key not in _FACES:
        species = [s for s in schema.SPECIES if (Path(root) / s).is_dir()]
        cells, src = cells_from_aggregates(root, species)
        _FACES[key] = face_from_cells(cells, src)
    return _FACES[key]


def layer_z(meta: dict) -> np.ndarray:
    """The lattice's layer z (mm) as extract.py recorded it, else the v3 layout's 60 layers."""
    from . import schema

    z = (meta.get("lattice") or {}).get("layer_z_mm")
    if z:
        return np.asarray(z, dtype=np.float64)
    return schema.Z_FIRST_MM + schema.LAYER_PITCH_MM * np.arange(schema.N_LAYERS)


def of_species(sp) -> Containment:
    """Every shower slot's containment (``sp`` an ``aggregates.Species``), the face from its aggregates folder."""
    return axis_containment(face_for(sp.root.parent), sp.slot("theta"), sp.slot("phi"), layer_z(sp.meta))
