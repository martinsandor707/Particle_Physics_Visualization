"""One event, one shower, three frames: the reference notebook's comparison figure.

``local-coords.ipynb`` (cell 6) draws one event nine times - the original
detector coordinates, the translated-only coordinates and the local
(translated and rotated) ones, each as X-Y, X-Z and Y-Z - with the incident
direction forward and extrapolated backward, the first-layer plane, the
shower's origin and the angle between the cloud's principal axis and the
local depth axis. This module builds that figure for one shower of one event
from the database, as server-rendered rasters rather than a scatter: the
frontend never receives hit rows, and a cell is a footprint, not a point.

**The three frames** are the service's own (``grid/frame.py``): the
laboratory lattice, the per-shower translated frame (``p - P0``) and the
per-shower local frame (``R(theta, phi) (p - P0)``), applied here in NumPy
to the event's cells by the same ``Se3`` the ensemble scans apply in SQL. The
file's own ``*_trans`` / ``*_local`` columns are read beside them and the
largest difference reported, as every per-shower response reports it.

**What a panel holds.** The laboratory panels are the native lattice, one bin
per cell, cropped to the event's window; the translated panels integrate each
cell's footprint by exact box overlap on a 20 mm grid; the local panels split
each cell into ``k x k x k_z`` sub-deposits rotated with the shower (the
gap-free ``k``, ``k_z = 2``), on a 20 mm grid with depth at the layer pitch.
Every panel is the projected energy *surface density* in GeV per mm² - the
cell's energy over its own area on the lattice, a bin's over its area on the
grids - so the nine panels share one colour ramp honestly, as the notebook's
one ``LogNorm`` does: the floor is the 1st percentile of the event's positive
cell densities (the notebook's ``vmin``), the top its brightest bin, both
stated. Unlike the ensemble panels, every panel projects the *whole* depth,
as the notebook's do; no entrance slab is cut.

**The window** is one half-width for every panel of the event, so the tilt
reads at its true angle: the widest energy-weighted 0.1st-99.9th percentile
range of the cells over the six coordinates (u and v measured from the
shower's own axis, so the local window stays centred on it), plus one cell
footprint so the cells at either end are drawn whole, never below 150 mm,
snapped outward to whole 20 mm bins. It is the co-registered frames' recorded window (CLAUDE.md section 2,
``query/window.py``) applied to one event, and Martin's decision D-3 for both
pages: the notebook's rule, 1.15 x half the cloud's largest extent, let one
stray cell set the window (a single-shower event spanned 3.7 times the
detector's depth with its cubes in a few percent of the box). The cells
beyond the window are counted per frame (``frames.<f>.outside_window``) and
named in ``window.rule``; each panel states the energy it leaves out. Depth
is cropped the same way, which the ensemble frames never do and the
inspector says it does. The window is what the axes span.

**Per-axis windows** (``window=per_axis``, Martin's decision of 2026-10-27,
the Models page's event pair). One half-width per axis of each frame: the
axis's own energy-weighted 0.1st-99.9th percentile range, plus one cell
footprint across the beam and one layer pitch along depth (the larger of the
two on every axis of the local frame, whose rotation tilts a cell's footprint
into depth), never below 150 mm, snapped outward to 20 mm; u and v stay
centred on the shower's axis. Stray cells far across the beam then no longer
stretch the depth axis: on the synthetic single-shower event 3 the shared
half-width ran the box 4 m deep against a 1.23 m detector. The panels stay
1:1 by being sized from their two millimetre spans and letterboxed. The 3-D
event (``query/voxel_event.py``) takes the same rule on the same
coordinates, so its box and its three projections agree to the millimetre.
The default stays ``shared``: Page 1's nine panels keep one scale. The raster under
it covers only the populated part - the cells inside the window, the grid
bins the splat can reach, the layers the detector has - so everything
between the raster and the window edge is empty by construction and is
drawn as the card.

**Marks** travel as three-dimensional lines and points in each frame's own
coordinates, and the client projects them onto each panel: the incident
direction from the origin (forward, and backward as "extrapolated"), the
first-layer plane - ``z = z0`` in the laboratory, ``delta z = 0`` translated,
and the tilted line ``z' = tan(theta) x'`` on the local X'Z' panel, which is
where the plane ``z = z0`` lands - and the origin itself.

**Payload.** Nine quantised rasters plus the marks. The grids start at 20 mm
and are coarsened by doubling, and disclosed, until the whole response fits
the 100 KB contract; the lattice panels have no coarser form and are served
as measured.

**One shower per event.** A single-shower experiment's event has one shower,
stored under the shower-A names: ``shower=b`` is refused naming the parameter,
the event block's second momentum, separation and overlap class are null, and
the pick rule ranks events by that shower's own polar angle.

**Pick rules.** :func:`pick` serves two notebook rules and a uniform draw:
``tilted`` (the default of a request naming none; Page 1's Most tilted), the
local-coords notebook's seeded draw from the densest, most tilted events;
``densest`` (Page 2's 3-D displays, ``query/voxel_event.py``), the
High_energy notebook's event with the most cells; and ``uniform`` (Pick for
me), entry ``draw mod N`` of a seeded shuffle of the candidates. All three
draw from one pool - the selection, the events the per-shower frames can
place and, when the particle filter is set, the events holding a matching
shower (``query/particle.py``) - and previous / next walk the same pool.
Under ``basis=experiment`` the whole experiment replaces the selection
(``filters.unbounded``); the sentences then say "events of the experiment",
the bodies carry ``"basis": "experiment"`` and the geometry is untouched.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

import duckdb
import numpy as np

from ..db import ddl, naming
from ..db.naming import quote
from ..db.registry import ExperimentRecord
from ..encode import matrix as matrix_encode
from ..encode import scale as scale_mod
from ..errors import NotFoundError, ValidationError
from ..grid import footprint as footprint_mod
from ..grid import frame as frame_mod
from ..grid.frame import KIND_CANONICAL, KIND_LOCAL, KIND_TRANS
from ..stats import shape
from ..text import typographic
from . import capabilities, density, frame_sql, layer_profile, shower_frames
from . import particle as particle_mod
from . import showers as showers_mod
from .filters import FilterSpec

#: The event window: the energy-weighted percentiles of the cells it spans (the
#: co-registered frames' recorded window, CLAUDE.md section 2) and its smallest half-width.
WINDOW_PERCENTILES = (frame_mod.WINDOW_LOW_PERCENTILE, frame_mod.WINDOW_HIGH_PERCENTILE)
WINDOW_MIN_HALF_MM = 150.0
#: The window's half-width and centres snap to whole bins of the grids' starting pitch.
WINDOW_SNAP_MM = 20.0

#: The window rules of ``/api/event``: one half-width for every axis of the event (the
#: default, Page 1's Event Inspector) or one per axis of each frame (the Models page's event
#: pair, and the default of its 3-D cubes).
WINDOW_SHARED = "shared"
WINDOW_PER_AXIS = "per_axis"
WINDOW_MODES: tuple[str, ...] = (WINDOW_SHARED, WINDOW_PER_AXIS)

#: The notebook's colour floor: this percentile of the event's positive cell densities.
FLOOR_PERCENTILE = 1.0

#: Accumulation pitch the grids start at, and the coarsest the budget may go to.
START_PITCH_MM = frame_mod.CANONICAL_PITCH_MM
MAX_PITCH_MM = 160.0

#: Bins per grid panel axis above which the pitch is doubled before encoding.
MAX_BINS_PER_AXIS = 96

#: The frames of the figure, in the notebook's order.
FRAMES: tuple[str, ...] = ("lab", KIND_TRANS, KIND_LOCAL)

#: Panels in the notebook's order: X-Y, X-Z, Y-Z (depth on the column axis).
PANELS: tuple[str, ...] = ("xy", "xz", "yz")
_PANEL_AXES = {"xy": ("y", "x"), "xz": ("x", "z"), "yz": ("y", "z")}

SYMBOLS = {
    "lab": {"x": "x", "y": "y", "z": "z"},
    KIND_TRANS: shower_frames.SYMBOLS[KIND_TRANS],
    KIND_LOCAL: shower_frames.SYMBOLS[KIND_LOCAL],
}

TITLES = {
    "lab": "Original — detector coordinates (x, y, z)",
    KIND_TRANS: "Translated only — origin shifted to P₀, not rotated (Δx, Δy, Δz)",
    KIND_LOCAL: "Local — translated and rotated by R(θ, φ) (u, v, w)",
}

SHOWERS = {"a": "A", "b": "B"}

UNIT = "GeV/mm^2"


@dataclass
class ShowerRows:
    """One shower's cells of one event, in every frame."""

    lab: np.ndarray        # (n, 3) laboratory positions
    ix: np.ndarray
    iy: np.ndarray
    iz: np.ndarray
    energy: np.ndarray
    file_trans: np.ndarray  # (n, 3): x_trans, y_trans, kt * pitch
    file_local: np.ndarray  # (n, 3)
    kt: np.ndarray

    @property
    def n(self) -> int:
        return int(self.energy.size)


#: The event-table fields the figure reads, and those only a two-shower event has.
_EVENT_FIELDS: tuple[str, ...] = (
    "event_number", "e1", "e2", "d", "ovl", "n_hits", "n_a_rows", "n_b_rows", "n_ab_rows",
    "theta_a", "phi_a", "theta_b", "phi_b", "p0ax", "p0ay", "p0az", "p0bx", "p0by", "p0bz",
)
_TWO_SHOWER_FIELDS: frozenset[str] = frozenset({
    "e2", "d", "ovl", "n_b_rows", "n_ab_rows", "theta_b", "phi_b", "p0bx", "p0by", "p0bz",
})


def _event_row(con: duckdb.DuckDBPyConnection, record: ExperimentRecord, event_number: int) -> dict[str, Any]:
    """The event's fields; a single-shower event has no B, D or E2 column and reads them as null."""
    table = quote(naming.event_table(record.table_name))
    two = len(showers_mod.of(record)) == 2
    present = [name for name in _EVENT_FIELDS if two or name not in _TWO_SHOWER_FIELDS]
    cursor = con.execute(
        f"SELECT {', '.join(present)} FROM {table} WHERE event_number = ?", [int(event_number)],
    )
    names = [d[0] for d in cursor.description]
    row = cursor.fetchone()
    if row is None:
        raise NotFoundError(f"No event {event_number} in experiment {record.table_name!r}.")
    fields = {name: None for name in _EVENT_FIELDS}
    fields.update(zip(names, row))
    return fields


def _rows(con, record, event_number: int, shower: str, pitch: float) -> ShowerRows:
    proj = quote(naming.proj_table(record.table_name))
    origin = "org = 0" if shower == "a" else "org IN (1, 2)"
    columns = con.execute(
        f"""SELECT ix, iy, iz, xt, yt, kt, xl, yl, zl, energy FROM {proj}
            WHERE event_number = ? AND {origin} ORDER BY iz, iy, ix""", [int(event_number)],
    ).fetchnumpy()
    lat = record.lattice
    ix = np.asarray(columns["ix"], dtype=np.int64)
    iy = np.asarray(columns["iy"], dtype=np.int64)
    iz = np.asarray(columns["iz"], dtype=np.int64)
    kt = np.asarray(columns["kt"], dtype=np.int64)
    lab = np.column_stack([lat.x.coords[ix], lat.y.coords[iy], lat.z.coords[iz]]) if ix.size \
        else np.zeros((0, 3))
    f = lambda name: np.asarray(columns[name], dtype=np.float64)  # noqa: E731
    return ShowerRows(
        lab=lab, ix=ix, iy=iy, iz=iz, energy=f("energy"),
        file_trans=np.column_stack([f("xt"), f("yt"), kt * pitch]) if ix.size else np.zeros((0, 3)),
        file_local=np.column_stack([f("xl"), f("yl"), f("zl")]) if ix.size else np.zeros((0, 3)),
        kt=kt,
    )


#: The pick rules: the local-coords notebook's seeded draw (Page 1's Most tilted,
#: the rule a request naming none gets), the High_energy notebook's densest
#: event (Page 2's 3-D displays) and a seeded uniform draw (Pick for me).
RULE_TILTED = "tilted"
RULE_DENSEST = "densest"
RULE_UNIFORM = "uniform"
RULES: tuple[str, ...] = (RULE_TILTED, RULE_DENSEST, RULE_UNIFORM)

#: The seed a pick takes when the request names none.
DEFAULT_SEED = 42

#: How many events the tilted and densest rules rank before one is chosen: the
#: default of ``pick`` and of ``GET /api/event/pick``'s ``pool_size``, the
#: Methodology's PICK_SHORTLIST.
DEFAULT_POOL_SIZE = 20


def pick(con, record, spec: FilterSpec, seed: int = DEFAULT_SEED, pool_size: int = DEFAULT_POOL_SIZE,
         rule: str = RULE_TILTED, particle: particle_mod.ParticleSpec | None = None,
         draw: int = 0) -> dict[str, Any]:
    """One event of the pool by a stated rule; ``rule_id`` names it, ``rule`` says it.

    The pool is the selection, the events the per-shower frames can place
    (``capabilities.frame_gate``: a defined separation for two showers; an
    incident direction and an entry point for a single shower) and, when the
    particle filter is active, the events holding a matching shower
    (``query/particle.py``). Every rule draws from it.

    ``tilted`` is the local-coords notebook's ``_select_events``: events with
    more hits than the pool's mean, the ``pool_size`` of them with the
    largest incident polar angle (the larger of the two showers' here; of the
    matching showers' when the particle filter is active), and one drawn at
    random with ``seed``; when no pool event has more hits than the mean (always
    so at N = 1) the ``pool_size`` with the most hits are taken instead, and the
    sentence says so. ``densest`` is the High_energy notebook's
    ``groupby('event_number').size().idxmax()``: the event with the most cells,
    ties to the lowest event number - deterministic, so the seed is echoed and
    unused (``seed_used``). ``uniform`` shuffles the pool's event numbers,
    sorted ascending, with ``numpy.random.default_rng(seed).permutation`` and
    takes entry ``draw mod N``, so N consecutive draws visit every candidate
    once. Every body names the chosen event's matching showers (``matched``)
    and echoes the particle filter. Under the experiment basis (``spec`` is
    ``filters.unbounded``) the pool is the whole experiment's, the sentences
    and the empty pool's 404 say so, and the body carries
    ``"basis": "experiment"``.
    """
    if rule not in RULES:
        raise ValidationError(f"rule must be one of {', '.join(RULES)}; got {rule!r}.", field="rule")
    particle = particle_mod.INACTIVE if particle is None else particle
    basis = particle_mod.basis_of(spec)
    table = quote(naming.event_table(record.table_name))
    where = spec.where_sql()
    showers = showers_mod.of(record)
    two = len(showers) == 2
    gate = capabilities.frame_gate(record)
    # The particle filter's clause, written only when it is active (no unused parameter).
    narrow = f" AND ({particle.pool_sql(record)})" if particle.active else ""
    params = particle_mod.pool_params(spec, particle)
    if rule == RULE_UNIFORM:
        body = _pick_uniform(con, record, spec, particle, int(seed), int(draw))
        return particle_mod.with_basis(body, basis)
    mean_hits, n = con.execute(
        f"SELECT avg(n_hits), count(*) FROM {table} WHERE {where} AND {gate}{narrow}", params,
    ).fetchone()
    if not n:
        raise NotFoundError(particle_mod.empty_pool_detail(record, particle, basis))
    if rule == RULE_DENSEST:
        body = _pick_densest(con, table, where + narrow, params, gate, two, int(n), float(mean_hits),
                             int(seed), int(pool_size), _population(record, particle, basis))
    else:
        body = _pick_tilted(con, record, table, where + narrow, params, gate, particle, int(n),
                            float(mean_hits), int(seed), int(pool_size), basis)
    body["matched"] = particle_mod.matched(con, record, particle, [body["event_number"]])[body["event_number"]]
    body["particle"] = particle.as_dict()
    return particle_mod.with_basis(body, basis)


def _population(record, particle: particle_mod.ParticleSpec,
                basis: str = particle_mod.BASIS_SELECTION) -> str:
    """The pick sentences' population words: today's, or the particle filter's phrase when active.

    Under the experiment basis, 'events of the experiment' for 'selected events'.
    """
    if not particle.active:
        return f"{particle_mod.population_words(basis)} {particle_mod.placed_words(record)}"
    return particle_mod.population_phrase(record, particle, basis)


def _pick_tilted(con, record, table: str, where: str, params: dict, gate: str,
                 particle: particle_mod.ParticleSpec, n: int, mean_hits: float, seed: int,
                 pool_size: int, basis: str = particle_mod.BASIS_SELECTION) -> dict[str, Any]:
    """The local-coords notebook's seeded draw from the densest, most tilted events of the pool."""
    showers = showers_mod.of(record)
    two = len(showers) == 2
    if particle.active:
        # The largest polar angle among the event's matching showers (greatest ignores NULL).
        terms = [f"CASE WHEN {particle.shower_sql(s)} THEN {s.theta} END" for s in showers]
        angle = f"greatest({', '.join(terms)})" if two else terms[0]
    else:
        angle = f"greatest({', '.join(s.theta for s in showers)})" if two else showers[0].theta
    rows = con.execute(
        f"""SELECT event_number FROM {table}
            WHERE {where} AND {gate} AND n_hits > $mean
            ORDER BY {angle} DESC, event_number LIMIT {int(pool_size)}""",
        {**params, "mean": float(mean_hits)},
    ).fetchall()
    pool = [int(r[0]) for r in rows]
    fallback = not pool
    if fallback:
        rows = con.execute(
            f"SELECT event_number FROM {table} WHERE {where} AND {gate} "
            f"ORDER BY n_hits DESC, event_number LIMIT {int(pool_size)}", params).fetchall()
        pool = [int(r[0]) for r in rows]
    rng = np.random.default_rng(int(seed))
    chosen = int(rng.choice(np.asarray(pool)))
    population = _population(record, particle, basis)
    if n == 1:
        # One candidate: none can have more hits than the mean, and there is nothing to rank.
        sentence = (f"The only one of the {population}: the reference notebook's selection rule has "
                    f"one event to choose from (seed {int(seed)}).")
    elif fallback:
        sentence = (
            f"Among the {n:,} {population}, none has more hits than the mean "
            f"({float(mean_hits):.1f}), so the {len(pool)} with the most hits are taken instead; one "
            f"drawn at random with seed {int(seed)} - the reference notebook's selection rule, with "
            "the service's fallback.")
    else:
        angle_words = ("the largest incident polar angle of a matching shower" if particle.active else
                       "the largest incident polar angle (the larger of the two showers')" if two else
                       "the largest incident polar angle")
        sentence = (
            f"Among the {n:,} {population}, those with more hits than the mean "
            f"({float(mean_hits):.1f}); of those the {len(pool)} with {angle_words}; one drawn at "
            f"random with seed {int(seed)} - the reference notebook's selection rule.")
    sentence = typographic(sentence)
    return {
        "event_number": chosen,
        "pool": pool,
        "pool_size": int(pool_size),
        "mean_hits": float(mean_hits),
        "n_events": int(n),
        "seed": int(seed),
        "rule": sentence,
        "rule_id": RULE_TILTED,
        "seed_used": True,
    }


def _pick_densest(con, table: str, where: str, params: dict, gate: str, two: bool, n: int,
                  mean_hits: float, seed: int, pool_size: int, population: str) -> dict[str, Any]:
    """The densest placeable events by cell count, ties to the lowest number; the first is chosen."""
    rows = con.execute(
        f"""SELECT event_number, n_cells FROM {table}
            WHERE {where} AND {gate}
            ORDER BY n_cells DESC NULLS LAST, event_number ASC LIMIT {int(pool_size)}""", params,
    ).fetchall()
    pool = [int(r[0]) for r in rows]
    cells = int(rows[0][1] or 0)
    if n == 1:
        sentence = typographic(
            f"The only one of the {population}: the reference notebook's densest event, with one "
            f"event to choose from. The choice is deterministic: the seed ({seed}) is echoed and not "
            "used.")
    else:
        sentence = typographic(
            f"Among the {n:,} {population}, the one with the most detector cells "
            f"({cells:,}; ties go to the lowest event number) - the reference notebook's densest event, "
            "groupby('event_number').size().idxmax()"
            + (", counted in cells, since a split cell is two rows of the two-shower file" if two
               else ", where one row is one cell")
            + f". The choice is deterministic: the seed ({seed}) is echoed and not used."
        )
    return {
        "event_number": pool[0],
        "pool": pool,
        "pool_size": int(pool_size),
        "mean_hits": float(mean_hits),
        "n_events": int(n),
        "seed": int(seed),
        "rule": sentence,
        "rule_id": RULE_DENSEST,
        "seed_used": False,
        "n_cells": cells,
    }


def _pick_uniform(con, record, spec: FilterSpec, particle: particle_mod.ParticleSpec, seed: int,
                  draw: int) -> dict[str, Any]:
    """Entry ``draw mod N`` of a seeded shuffle of the pool's event numbers, sorted ascending.

    ``numpy.random.default_rng(seed).permutation(N)`` orders the pool once per
    seed and pool, so the draws ``0 .. N - 1`` visit every candidate once and
    ``draw >= N`` wraps round to the start of the same shuffle.
    """
    basis = particle_mod.basis_of(spec)
    events = particle_mod.pool_events(con, record, spec, particle)
    n = int(events.size)
    if not n:
        raise NotFoundError(particle_mod.empty_pool_detail(record, particle, basis))
    k = int(draw) % n
    chosen = int(events[np.random.default_rng(int(seed)).permutation(n)[k]])
    population = particle_mod.population_phrase(record, particle, basis)
    if n == 1:
        sentence = f"The only one of the {population} (seed {int(seed)}, draw {int(draw)})."
    else:
        sentence = (
            f"Drawn uniformly at random from the {n:,} {population}: entry {k + 1:,} of a seeded shuffle "
            f"of them in event-number order (seed {int(seed)}, draw {int(draw)}), so no event repeats "
            f"until all {n:,} have been drawn.")
    return {
        "event_number": chosen,
        "n_events": n,
        "seed": int(seed),
        "draw": int(draw),
        "entry": k + 1,
        "rule": typographic(sentence),
        "rule_id": RULE_UNIFORM,
        "seed_used": True,
        "matched": particle_mod.matched(con, record, particle, [chosen])[chosen],
        "particle": particle.as_dict(),
    }


# ---------------------------------------------------------------- windows --


def _weighted_range(values: np.ndarray, weights: np.ndarray) -> tuple[float, float]:
    """The cell positions holding the energy-weighted 0.1st and 99.9th percentiles.

    Cells are taken in order of position; the low end is the first cell at
    which the cumulative energy passes 0.1% of the total, the high end the
    first at which it reaches 99.9%, so both cells lie inside the range (as
    ``window.fit_axis`` keeps the bins holding its percentile points). Every
    cell counts when no energy is positive.
    """
    v = np.asarray(values, dtype=np.float64)
    if v.size == 0:
        return 0.0, 0.0
    w = np.clip(np.asarray(weights, dtype=np.float64), 0.0, None)
    total = float(w.sum())
    if not total > 0:
        return float(v.min()), float(v.max())
    order = np.argsort(v, kind="stable")
    v, cumulative = v[order], np.cumsum(w[order])
    low, high = WINDOW_PERCENTILES
    i0 = int(np.searchsorted(cumulative, total * low / 100.0, side="right"))
    i1 = int(np.searchsorted(cumulative, total * high / 100.0, side="left"))
    i0 = min(max(i0, 0), v.size - 1)
    i1 = min(max(i1, i0), v.size - 1)
    return float(v[i0]), float(v[i1])


def _window(coords: dict[str, np.ndarray], energy: np.ndarray, centred: tuple[str, ...] = (),
            pad: float = 0.0) -> tuple[float, dict[str, float]]:
    """One half-width for a set of coordinates, and each coordinate's window centre.

    Each coordinate's energy-weighted 0.1st-99.9th percentile range of cell
    centres sets a half-width - half the range, or the larger excursion from
    the origin for a coordinate in ``centred`` (centre 0) - and the window
    takes the largest, so every axis keeps one scale. ``pad`` (one cell
    footprint, the margin the grids keep round the data) is added so the cells
    at either end are drawn whole, not cut through their centres. The result
    is snapped outward to whole ``WINDOW_SNAP_MM`` bins, its centres to the
    same bins, so on the 20 mm grid panels the window edges are bin edges, and
    is never below ``WINDOW_MIN_HALF_MM``. The cells beyond it are counted, not
    drawn.
    """
    half = 0.0
    centres: dict[str, float] = {}
    snap = WINDOW_SNAP_MM
    for name, values in coords.items():
        lo, hi = _weighted_range(values, energy)
        if name in centred:
            centres[name] = 0.0
            half = max(half, abs(lo), abs(hi))
        else:
            centres[name] = round(0.5 * (lo + hi) / snap) * snap
            # The excursion from the snapped centre, so the snap never moves an end inside.
            half = max(half, hi - centres[name], centres[name] - lo)
    return max(math.ceil((half + pad) / snap - 1e-9) * snap, WINDOW_MIN_HALF_MM), centres


def window_pads(kind: str, footprint, pitch_z: float) -> dict[str, float]:
    """The margin each axis of a per-axis window adds, so the cells at either end are drawn whole.

    One cell footprint across the beam and one layer pitch along depth; in the
    local frame, whose rotation tilts a cell's footprint into depth (and its
    depth into the transverse axes), the larger of the two on every axis.
    """
    transverse = float(max(footprint[0], footprint[1]))
    if kind == KIND_LOCAL:
        every = max(transverse, float(pitch_z))
        return {"x": every, "y": every, "z": every}
    return {"x": transverse, "y": transverse, "z": float(pitch_z)}


def _window_per_axis(coords: dict[str, np.ndarray], energy: np.ndarray, centred: tuple[str, ...],
                     pads: dict[str, float]) -> tuple[dict[str, float], dict[str, float]]:
    """One half-width per coordinate, and each coordinate's window centre.

    :func:`_window`'s rule taken axis by axis: each coordinate's
    energy-weighted 0.1st-99.9th percentile range of cell centres - half the
    range about its snapped centre, or the larger excursion from the origin
    for a coordinate in ``centred`` - plus that coordinate's pad, snapped
    outward to whole ``WINDOW_SNAP_MM`` bins and never below
    ``WINDOW_MIN_HALF_MM``.
    """
    snap = WINDOW_SNAP_MM
    halves: dict[str, float] = {}
    centres: dict[str, float] = {}
    for name, values in coords.items():
        lo, hi = _weighted_range(values, energy)
        if name in centred:
            centres[name] = 0.0
            half = max(abs(lo), abs(hi))
        else:
            centres[name] = round(0.5 * (lo + hi) / snap) * snap
            half = max(hi - centres[name], centres[name] - lo)
        halves[name] = max(math.ceil((half + pads[name]) / snap - 1e-9) * snap, WINDOW_MIN_HALF_MM)
    return halves, centres


def frame_window(xyz: np.ndarray, energy: np.ndarray, kind: str, footprint,
                 pitch_z: float) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    """A frame's per-axis window: ``({axis: half}, {axis: (lo, hi)})``.

    ``xyz`` is the cells' centres in the frame ``kind`` (lab, trans, local or
    canonical); the frames centred on an origin (local, canonical) keep their
    transverse windows symmetric about it. The Event Inspector's per-axis
    rasters and the 3-D event both call this, so a box and its projections
    agree to the millimetre.
    """
    centred = ("x", "y") if kind in (KIND_LOCAL, KIND_CANONICAL) else ()
    halves, centres = _window_per_axis({a: xyz[:, i] for i, a in enumerate("xyz")}, energy, centred,
                                       window_pads(kind, footprint, pitch_z))
    return halves, {a: (centres[a] - halves[a], centres[a] + halves[a]) for a in "xyz"}


def halves_text(halves: dict[str, float], symbols: dict[str, str]) -> str:
    """'x 2,040 mm, y 2,040 mm, z 160 mm' in the frame's symbols."""
    return ", ".join(f"{symbols.get(a, a)} {halves[a]:,.0f} mm" for a in "xyz")


def _distinct(keys: np.ndarray) -> int:
    return int(np.unique(keys, axis=0).shape[0]) if keys.shape[0] else 0


def _outside(xyz: np.ndarray, energy: np.ndarray, keys: np.ndarray,
             window: dict[str, tuple[float, float]]) -> dict[str, Any]:
    """The cells (distinct lattice ``keys``) whose centres lie outside a window, and their energy."""
    inside = np.ones(xyz.shape[0], dtype=bool)
    for i, axis in enumerate("xyz"):
        lo, hi = window[axis]
        inside &= (xyz[:, i] >= lo) & (xyz[:, i] <= hi)
    total = float(energy.sum())
    out = float(energy[~inside].sum())
    return {"n_cells": _distinct(keys[~inside]), "n_cells_total": _distinct(keys),
            "energy_gev": out, "fraction": out / total if total > 0 else 0.0}


def _lattice_crop(coords: np.ndarray, index: np.ndarray, lo: float, hi: float) -> tuple[int, int]:
    """Index range ``[i0, i1)`` of the populated cells whose centres lie in ``[lo, hi]``.

    Tight on the populated cells inside the window, so the raster never
    carries empty rows of cells; at least one cell, the nearest to the window
    centre, when none is populated inside it.
    """
    inside = (coords[index] >= lo) & (coords[index] <= hi) if index.size else np.zeros(0, dtype=bool)
    if inside.any():
        return int(index[inside].min()), int(index[inside].max()) + 1
    nearest = int(np.clip(np.searchsorted(coords, 0.5 * (lo + hi)), 0, coords.size - 1))
    return nearest, nearest + 1


def _grid_edges(lo: float, hi: float, pitch: float, data_lo: float, data_hi: float, margin: float) -> np.ndarray:
    """Uniform edges of pitch ``pitch``, aligned on multiples of the pitch, over the populated part of a window.

    The window ``[lo, hi]`` bounds the raster; within it the raster covers the
    data's own extent plus ``margin`` (a footprint, so every box or rotated
    sub-deposit of a cell inside the extent lands on the raster). Each end
    snaps outward to a whole bin unless that would pass the window, where it
    snaps inward, so the raster never runs past the axes it is drawn on (a bin
    the window edge cuts is outside, and its energy is counted as outside).
    The window is snapped to the 20 mm starting pitch (``_window``), so at
    that pitch its edges are bin edges and nothing is cut.
    """
    a = max(lo, data_lo - margin)
    b = min(hi, data_hi + margin)
    if not b > a:
        a, b = lo, hi
    a = math.floor(a / pitch + 1e-9) * pitch
    b = math.ceil(b / pitch - 1e-9) * pitch
    if a < lo - 1e-9:
        a += pitch
    if b > hi + 1e-9:
        b -= pitch
    if not b > a:
        # A window narrower than one bin: the one bin about its centre.
        a = math.floor(0.5 * (lo + hi) / pitch) * pitch
        b = a + pitch
    n = max(1, int(round((b - a) / pitch)))
    return a + pitch * np.arange(n + 1, dtype=np.float64)


def _ordinal(value: float) -> str:
    """0.1 -> '0.1st', 99.9 -> '99.9th'."""
    text = f"{value:g}"
    last = text[-1]
    teen = len(text) > 1 and text[-2] == "1" and "." not in text[-2:]
    suffix = "th" if teen else {"1": "st", "2": "nd", "3": "rd"}.get(last, "th")
    return text + suffix


def window_percentiles_text() -> str:
    """The event window's percentiles as a reader writes them: '0.1st–99.9th'."""
    return f"{_ordinal(WINDOW_PERCENTILES[0])}–{_ordinal(WINDOW_PERCENTILES[1])}"


def _outside_sentence(outside: dict[str, dict[str, Any]]) -> str:
    """What each frame's window leaves out, in cells and energy, as one sentence."""
    names = {"lab": "detector", KIND_TRANS: "translated", KIND_LOCAL: "local"}
    if all(o["n_cells"] == 0 for o in outside.values()):
        n = next(iter(outside.values()))["n_cells_total"]
        return f"All {n:,} cells lie inside it in every frame."
    parts = [f"{o['n_cells']:,} of {o['n_cells_total']:,} cells ({o['energy_gev']:.3g} GeV, "
             f"{100.0 * o['fraction']:.2g}%) in the {names[k]} frame" for k, o in outside.items()]
    return "Outside it, counted and not drawn: " + "; ".join(parts) + "."


# ---------------------------------------------------------- accumulation --


def _lab_panels(rows: ShowerRows, record: ExperimentRecord, windows: dict[str, tuple[float, float]]):
    """Native-lattice crops: energy per cell, projected over the whole depth."""
    lat = record.lattice
    index = {"x": rows.ix, "y": rows.iy, "z": rows.iz}
    crops = {}
    for axis in "xyz":
        a = lat.axis(axis)
        i0, i1 = _lattice_crop(a.coords, index[axis], *windows[axis])
        crops[axis] = (i0, i1, a.edges[i0:i1 + 1])
    inside = np.ones(rows.n, dtype=bool)
    for axis in "xyz":
        i0, i1, _ = crops[axis]
        inside &= (index[axis] >= i0) & (index[axis] < i1)
    panels = {}
    for name in PANELS:
        row_axis, col_axis = _PANEL_AXES[name]
        r0, r1, r_edges = crops[row_axis]
        c0, c1, c_edges = crops[col_axis]
        matrix = np.zeros((r1 - r0, c1 - c0))
        if inside.any():
            np.add.at(matrix, (index[row_axis][inside] - r0, index[col_axis][inside] - c0), rows.energy[inside])
        panels[name] = (matrix, r_edges, c_edges, float(rows.energy[~inside].sum()))
    extents = {axis: [float(crops[axis][2][0]), float(crops[axis][2][-1])] for axis in "xyz"}
    return panels, extents


def _trans_panels(xyz: np.ndarray, energy: np.ndarray, footprint, pitch_z: float,
                  windows: dict[str, tuple[float, float]], pitch: float, n_layers: int):
    """Exact box overlap on a uniform grid; depth is the shower's own layers."""
    wx, wy = footprint
    margin = max(wx, wy)
    x, y, z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    x_edges = _grid_edges(*windows["x"], pitch, float(x.min()), float(x.max()), margin)
    y_edges = _grid_edges(*windows["y"], pitch, float(y.min()), float(y.max()), margin)
    # Own-shower layers inside the depth window and the detector, edges half a pitch either side.
    layer = np.rint(z / pitch_z).astype(np.int64)
    k0 = max(0, int(math.floor(windows["z"][0] / pitch_z + 0.5)), int(layer.min()))
    k1 = min(int(n_layers), int(math.ceil(windows["z"][1] / pitch_z + 0.5)), int(layer.max()) + 1)
    k1 = max(k0 + 1, k1)
    z_edges = (np.arange(k0, k1 + 1, dtype=np.float64) - 0.5) * pitch_z
    inside = ((x - wx / 2 >= x_edges[0]) & (x + wx / 2 <= x_edges[-1])
              & (y - wy / 2 >= y_edges[0]) & (y + wy / 2 <= y_edges[-1])
              & (layer >= k0) & (layer < k1))
    ox = footprint_mod.box_overlap_1d(x, energy, wx, x_edges, inside)
    oy = footprint_mod.box_overlap_1d(y, energy, wy, y_edges, inside)
    xy = np.einsum("h,hy,hx->yx", energy, oy, ox)
    xz = np.zeros((x_edges.size - 1, k1 - k0))
    yz = np.zeros((y_edges.size - 1, k1 - k0))
    if inside.any():
        cols = layer[inside] - k0
        np.add.at(xz.T, cols, energy[inside, None] * ox[inside])
        np.add.at(yz.T, cols, energy[inside, None] * oy[inside])
    outside = float(energy[~inside].sum())
    return {
        "xy": (xy, y_edges, x_edges, outside),
        "xz": (xz, x_edges, z_edges, outside),
        "yz": (yz, y_edges, z_edges, outside),
    }, {"x": [float(x_edges[0]), float(x_edges[-1])], "y": [float(y_edges[0]), float(y_edges[-1])],
        "z": [float(z_edges[0]), float(z_edges[-1])]}


def _local_panels(xyz: np.ndarray, energy: np.ndarray, rotation: np.ndarray, footprint, pitch_z: float,
                  windows: dict[str, tuple[float, float]], pitch: float, k: int, k_z: int):
    """Rotated sub-deposits binned on a uniform grid, depth at the layer pitch."""
    margin = max(footprint[0], footprint[1], pitch_z)
    x_edges = _grid_edges(*windows["x"], pitch, float(xyz[:, 0].min()), float(xyz[:, 0].max()), margin)
    y_edges = _grid_edges(*windows["y"], pitch, float(xyz[:, 1].min()), float(xyz[:, 1].max()), margin)
    z_edges = _grid_edges(*windows["z"], pitch_z, float(xyz[:, 2].min()), float(xyz[:, 2].max()), margin)
    points, weights = footprint_mod.rotated_subdeposits(
        xyz, rotation, energy, (footprint[0], footprint[1], pitch_z), k, k_z)
    cube, outside = footprint_mod.bin_uniform(points, weights, (x_edges, y_edges, z_edges))
    return {
        "xy": (cube.sum(axis=2).T, y_edges, x_edges, outside),
        "xz": (cube.sum(axis=1), x_edges, z_edges, outside),
        "yz": (cube.sum(axis=0), y_edges, z_edges, outside),
    }, {"x": [float(x_edges[0]), float(x_edges[-1])], "y": [float(y_edges[0]), float(y_edges[-1])],
        "z": [float(z_edges[0]), float(z_edges[-1])]}


# ---------------------------------------------------------------- marks --


def _marks(kind: str, origin: np.ndarray, direction: np.ndarray, theta: float, z0: float) -> list[dict[str, Any]]:
    """The notebook's overlays, as 3-D lines and points in this frame's coordinates."""
    o = [float(v) for v in origin]
    d = [float(v) for v in direction]
    marks: list[dict[str, Any]] = [
        {"type": "line", "style": "forward", "origin": o, "direction": d, "panels": None,
         "name": "Incident direction (forward)",
         "tooltip": "Incident direction (forward) from the shower origin, along (θ, φ)"},
        {"type": "line", "style": "backward", "origin": o, "direction": [-v for v in d], "panels": None,
         "name": "Extrapolated backward",
         "tooltip": "Incident direction extrapolated backward, upstream of the origin"},
    ]
    if kind == KIND_LOCAL:
        # The plane z = z0 of the first layer maps to z' = tan(theta) x' for every y'.
        marks.append({"type": "line", "style": "plane", "origin": [0.0, 0.0, 0.0],
                      "direction": [1.0, 0.0, math.tan(theta)], "panels": ["xz"],
                      "name": "1st layer plane",
                      "tooltip": "The plane of the shower's first layer, z = z₀, which the rotation "
                                 "tilts to w = tan θ · u; it has no image on the other panels"})
    else:
        marks.append({"type": "plane", "style": "plane", "axis": "z", "at": float(z0), "panels": ["xz", "yz"],
                      "name": "1st layer plane (z = z₀)",
                      "tooltip": "The plane of the shower's first populated layer, z = z₀"})
    marks.append({"type": "point", "style": "origin", "at": o, "panels": None,
                  "name": "Shower origin (1st layer centre of mass)",
                  "tooltip": "Shower origin P₀: the energy-weighted centroid of the first populated layer"})
    return marks


# ------------------------------------------------------------- the figure --


def _encode(matrix: np.ndarray, r_edges: np.ndarray, c_edges: np.ndarray, name: str, native: bool,
            symbols: dict[str, str], floor: float, top: float, outside: float, total: float) -> dict[str, Any]:
    """One panel as an areal density on the shared ramp."""
    row_axis, col_axis = _PANEL_AXES[name]
    area = np.outer(np.diff(r_edges), np.diff(c_edges))
    dens = np.divide(matrix, area, out=np.zeros_like(matrix), where=area > 0)
    positive = dens[dens > 0]
    vmin = math.log10(floor) if floor > 0 else -9.0
    vmax = math.log10(top) if top > 0 else vmin + 1.0
    if not vmax > vmin:
        vmax = vmin + 1.0
    scale = scale_mod.ColorScale(
        scale=scale_mod.SCALE_LOG, vmin=vmin, vmax=vmax, unit=UNIT,
        mode=scale_mod.MODE_PERCENTILE, locked=True, global_vmax=float(top) if top > 0 else None,
        n_below=int((positive < floor).sum()) if positive.size else 0,
        n_above=int((positive > top).sum()) if positive.size else 0,
        n_empty=int(dens.size - positive.size),
    )
    payload = matrix_encode.encode_matrix(
        dens, scale, row_edges=r_edges, col_edges=c_edges, row_axis=row_axis, col_axis=col_axis,
        panel=name, native=native, symbols=symbols,
    )
    payload["total"] = float(matrix.sum())
    payload["total_energy_all_gev"] = float(total)
    payload["energy_outside_window_gev"] = float(outside)
    payload["energy_fraction_outside_window"] = round(outside / total, 8) if total > 0 else 0.0
    payload["kernel"] = "none"
    payload["n_events"] = 1
    payload["rho_unit"] = UNIT
    payload["rho_peak"] = float(dens.max()) if dens.size else 0.0
    payload["bin_area_mm2"] = [float(area.min()), float(area.max())] if area.size else [0.0, 0.0]
    return payload


def check_window(window: str) -> None:
    """Refuse a window rule the service does not have, naming the parameter."""
    if window not in WINDOW_MODES:
        raise ValidationError(f"window must be one of {', '.join(WINDOW_MODES)}; got {window!r}.",
                              field="window")


_FRAME_NAMES = {"lab": "detector", KIND_TRANS: "translated", KIND_LOCAL: "local"}


def _window_block(half: float, halves: dict[str, dict[str, float]] | None,
                  window_outside: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """``window``: the rule, its numbers and what it leaves out.

    The shared block is the one Page 1 has always been served (the golden
    snapshot pins it); the per-axis block adds ``mode`` and each frame's
    ``half_mm_axes``, and ``half_mm`` is then the largest of them.
    """
    if halves is None:
        return {
            "half_mm": half, "percentiles": list(WINDOW_PERCENTILES), "min_half_mm": WINDOW_MIN_HALF_MM,
            "rule": typographic(
                f"One half-width for every panel of this event: the widest energy-weighted "
                f"{window_percentiles_text()} percentile range of its cells over "
                f"x, y, z and u, v, w (u and v about the shower's own axis), plus one cell footprint so the "
                f"cells at either end are drawn whole, never below {WINDOW_MIN_HALF_MM:.0f} mm and snapped "
                f"outward to {WINDOW_SNAP_MM:.0f} mm ({half:.0f} mm here); lattice panels snap it outward to "
                "whole cells, grid panels to whole bins; depth is cropped to the event, which the ensemble "
                "frames never do. "
                + _outside_sentence(window_outside)
            ),
        }
    per_frame = "; ".join(f"{_FRAME_NAMES[kind]} {halves_text(halves[kind], SYMBOLS[kind])}"
                          for kind in FRAMES)
    return {
        "mode": WINDOW_PER_AXIS,
        "half_mm": half, "half_mm_axes": {kind: dict(halves[kind]) for kind in FRAMES},
        "percentiles": list(WINDOW_PERCENTILES), "min_half_mm": WINDOW_MIN_HALF_MM,
        "rule": typographic(
            f"Per-axis half-widths for every panel of this event: each axis's own energy-weighted "
            f"{window_percentiles_text()} percentile range of its cells (u and v about the shower's own "
            "axis), plus one cell footprint across the beam and one layer pitch along depth (the larger "
            "of the two on every local axis, which the rotation tilts into depth) so the cells at either "
            f"end are drawn whole, never below {WINDOW_MIN_HALF_MM:.0f} mm and snapped outward to "
            f"{WINDOW_SNAP_MM:.0f} mm - here {per_frame}. Every panel stays 1:1, sized from its two "
            "millimetre spans and letterboxed; lattice panels snap the window outward to whole cells, "
            "grid panels to whole bins; depth is cropped to the event, which the ensemble frames never "
            "do. "
            + _outside_sentence(window_outside)
        ),
    }


def _file_coordinates_sentence(record: ExperimentRecord) -> str:
    """The note's opening for ``coordinates=file``: whose per-shower columns are read.

    A v1 file carries the producer's own ``x/y_trans`` and ``x/y/z_local``. A
    v2 file carries none (``InputSchema.frames_rebuilt``): calosrv rebuilds
    them at ingest (``ingest/frames.py``, identical to ``tools/pack_hits.py``),
    and saying "the file's own" there would credit the producer with columns
    the file does not hold. The v1 wording is kept byte for byte.
    """
    schema = record.schema
    if schema is not None and schema.frames_rebuilt:
        return ("Coordinates: calosrv's rebuild at ingest of x/y_trans and x/y/z_local from x, y, z, P₀ and "
                "(θ, φ) (the file carries none); ")
    return "Coordinates: the file's own x/y_trans and x/y/z_local; "


def inspect(
    con: duckdb.DuckDBPyConnection,
    record: ExperimentRecord,
    spec: FilterSpec,
    event_number: int,
    shower: str = "a",
    source: str = frame_sql.SOURCE_FILE,
    footprint: tuple[float, float] | None = None,
    limit: int | None = None,
    window: str = WINDOW_SHARED,
    particle: particle_mod.ParticleSpec | None = None,
) -> dict[str, Any]:
    """The nine-panel figure of one shower of one event, budgeted under the contract.

    ``shower`` must be one of the experiment's: ``b`` is refused (422,
    ``field=shower``) where there is one shower per event. ``window`` is the
    window rule: ``shared`` (one half-width for every panel, the default) or
    ``per_axis`` (one per axis of each frame, :func:`frame_window`).
    ``particle`` is the particle filter: ``event.candidates`` says whether the
    event is one of the pickers' candidates, and ``event.prev`` / ``event.next``
    walk the candidates (``query/particle.py``). The event block is part of
    the body the budget measures. Under the experiment basis (``spec`` is
    ``filters.unbounded``) ``in_selection`` is true for every event of the
    experiment and ``event.candidates`` carries ``"basis": "experiment"``;
    nothing else moves.
    """
    assert record.lattice is not None and record.frame_bounds is not None
    if shower not in SHOWERS:
        raise ValidationError(f"shower must be a or b; got {shower!r}.", field="shower")
    selected = showers_mod.of(record, shower)[0]
    two = len(showers_mod.of(record)) == 2
    if source not in frame_sql.SOURCES:
        raise ValidationError(f"coordinates must be one of {', '.join(frame_sql.SOURCES)}; got {source!r}.",
                              field="coordinates")
    check_window(window)
    started = time.perf_counter()
    limit = density.RESPONSE_LIMIT if limit is None else int(limit)
    lat = record.lattice
    pitch_z = float(record.frame_bounds.layer_pitch_mm)
    fp = footprint or frame_mod.footprint_from_lattice(lat)

    particle = particle_mod.INACTIVE if particle is None else particle
    event = _event_row(con, record, event_number)
    member = particle_mod.membership(con, record, spec, particle, event_number)
    rows = _rows(con, record, event_number, shower, pitch_z)
    p0 = np.array([event[ddl.p0_column(shower, axis)] for axis in "xyz"], dtype=np.float64)
    theta, phi = event[selected.theta], event[selected.phi]
    # Two showers are told apart by letter; a single shower is named as such.
    label = SHOWERS[shower] if two else selected.label
    if rows.n == 0 or any(v is None for v in (theta, phi, *p0)):
        raise NotFoundError(
            f"Event {event_number} has no hit attributed to "
            + (f"shower {label}" if two else "its shower")
            + ("" if rows.n else ", so no entry point P0 and no frame") + "."
        )
    theta, phi = float(theta), float(phi)
    direction = frame_mod.unit_direction(theta, phi)
    rotation = frame_mod.rotation_matrix(theta, phi)

    # The two per-shower motions, applied here to the cells, and the file's columns beside them.
    translated = frame_mod.per_shower_translated(p0).apply(rows.lab)
    local = frame_mod.per_shower_local(p0, theta, phi).apply(rows.lab)
    residual = float(max(np.abs(translated - rows.file_trans).max(), np.abs(local - rows.file_local).max()))
    if source == frame_sql.SOURCE_FILE:
        trans_xyz, local_xyz = rows.file_trans, rows.file_local
    else:
        trans_xyz, local_xyz = translated, local

    frame_xyz = {"lab": rows.lab, KIND_TRANS: trans_xyz, KIND_LOCAL: local_xyz}
    halves: dict[str, dict[str, float]] | None = None
    if window == WINDOW_PER_AXIS:
        # One half-width per axis of each frame (frame_window), local u and v centred on the origin.
        halves, windows = {}, {}
        for kind, xyz in frame_xyz.items():
            halves[kind], windows[kind] = frame_window(xyz, rows.energy, kind, fp, pitch_z)
        half = max(h for frame_halves in halves.values() for h in frame_halves.values())
    else:
        # One window for every panel of the event: the energy-weighted 0.1st-99.9th percentile of
        # the cells over all six coordinates, local u and v centred on the origin.
        half, centre = _window(
            {"x": rows.lab[:, 0], "y": rows.lab[:, 1], "z": rows.lab[:, 2],
             "tx": trans_xyz[:, 0], "ty": trans_xyz[:, 1], "tz": trans_xyz[:, 2],
             "u": local_xyz[:, 0], "v": local_xyz[:, 1], "w": local_xyz[:, 2]},
            rows.energy, centred=("u", "v"), pad=max(fp[0], fp[1], pitch_z))
        windows = {
            "lab": {a: (centre[a] - half, centre[a] + half) for a in "xyz"},
            KIND_TRANS: {a: (centre[f"t{a}"] - half, centre[f"t{a}"] + half) for a in "xyz"},
            KIND_LOCAL: {a: (centre[k] - half, centre[k] + half) for a, k in zip("xyz", "uvw")},
        }
    keys = np.column_stack([rows.ix, rows.iy, rows.iz])
    window_outside = {kind: _outside(xyz, rows.energy, keys, windows[kind]) for kind, xyz in frame_xyz.items()}
    k = frame_mod.minimum_gapless_subsample(max(fp), START_PITCH_MM)
    k = max(frame_mod.MIN_SUBSAMPLE, min(frame_mod.MAX_SUBSAMPLE, k))
    k_z = frame_mod.LOCAL_K_Z
    tilt = shape.principal_axis(local_xyz, rows.energy)
    total = float(rows.energy.sum())

    lab_panels, lab_extent = _lab_panels(rows, record, windows["lab"])
    # The detector layer planes in each frame, for any partition into layer
    # groups the client draws (``query/layer_profile.py``): every cell counts.
    full_planes = {
        kind: layer_profile.layer_planes(kind, record, iz=rows.iz, kt=rows.kt, energy=rows.energy,
                                         p0_z=float(p0[2]), theta=theta, phi=phi)
        for kind in FRAMES
    }
    # What `build` ships: the full blocks until the budget below trims them.
    planes = full_planes

    def build(pitch: float, notes: list[str]) -> dict[str, Any]:
        trans_panels, trans_extent = _trans_panels(trans_xyz, rows.energy, fp, pitch_z, windows[KIND_TRANS], pitch,
                                                   record.frame_bounds.n_layers_trans)
        local_panels, local_extent = _local_panels(local_xyz, rows.energy, rotation, fp, pitch_z,
                                                   windows[KIND_LOCAL], pitch, k, k_z)
        raw = {"lab": lab_panels, KIND_TRANS: trans_panels, KIND_LOCAL: local_panels}
        extents = {"lab": lab_extent, KIND_TRANS: trans_extent, KIND_LOCAL: local_extent}
        # One ramp for all nine: the notebook's floor on the lattice cells, the top over every bin.
        densities = []
        for name in PANELS:
            matrix, r_edges, c_edges, _ = lab_panels[name]
            area = np.outer(np.diff(r_edges), np.diff(c_edges))
            d = matrix[area > 0] / area[area > 0]
            densities.append(d[d > 0])
        lab_positive = np.concatenate(densities) if densities else np.zeros(0)
        floor = float(np.percentile(lab_positive, FLOOR_PERCENTILE)) if lab_positive.size else 0.0
        top = 0.0
        for kind in FRAMES:
            for name in PANELS:
                matrix, r_edges, c_edges, _ = raw[kind][name]
                area = np.outer(np.diff(r_edges), np.diff(c_edges))
                if matrix.size:
                    top = max(top, float((matrix / np.where(area > 0, area, 1.0)).max()))
        frames: dict[str, Any] = {}
        n_below = 0
        for kind in FRAMES:
            panels = {}
            for name in PANELS:
                matrix, r_edges, c_edges, outside = raw[kind][name]
                panels[name] = _encode(matrix, r_edges, c_edges, name, kind == "lab", SYMBOLS[kind],
                                       floor, top, outside, total)
                n_below += panels[name]["scale"]["clipped_low"]
            origin = p0 if kind == "lab" else np.zeros(3)
            frame_direction = direction if kind != KIND_LOCAL else np.array([0.0, 0.0, 1.0])
            frames[kind] = {
                "kind": kind,
                "title": TITLES[kind],
                "symbols": SYMBOLS[kind],
                # The axes span the window; the rasters cover `raster`, the populated part.
                "window": {axis: [float(v) for v in windows[kind][axis]] for axis in "xyz"},
                "raster": extents[kind],
                "half_mm": half if halves is None else max(halves[kind].values()),
                # Per-axis windows only: the half-width of each axis (the shared rule has one).
                **({} if halves is None else {"half_mm_axes": dict(halves[kind])}),
                # The cells whose centres lie outside this frame's window, counted, not drawn.
                "outside_window": window_outside[kind],
                "panels": panels,
                # The first layer is z = z0 in the laboratory and delta z = 0 once P0 is subtracted.
                "marks": _marks(kind, origin, frame_direction, theta, 0.0 if kind == KIND_TRANS else float(p0[2])),
                "depth": (
                    {"policy": "native_layers", "pitch_mm": pitch_z, "note": "the detector's own sampling layers, cropped to the event"}
                    if kind == "lab" else
                    {"policy": "native_layers", "pitch_mm": pitch_z, "note": "the shower's own sampling layers counted from its first, cropped to the event"}
                    if kind == KIND_TRANS else
                    {"policy": "uniform_bins", "pitch_mm": pitch_z, "note": "uniform bins of the layer pitch along w, cropped to the event, never smoothed"}
                ),
                "splat": (
                    {"regime": "native_lattice", "pitch_mm": None}
                    if kind == "lab" else
                    {"regime": "box_overlap", "pitch_mm": pitch, "k": None, "k_z": None}
                    if kind == KIND_TRANS else
                    {"regime": "subdeposit3d", "pitch_mm": pitch, "k": k, "k_z": k_z}
                ),
                "layer_planes": planes[kind],
            }
        return {
            "frames": frames,
            "scale": {
                "unit": UNIT, "floor": floor, "top": top, "vmin": frames["lab"]["panels"]["xy"]["scale"]["vmin"],
                "vmax": frames["lab"]["panels"]["xy"]["scale"]["vmax"],
                "floor_percentile": FLOOR_PERCENTILE, "n_below": n_below,
                # Exponents in the floor and the top take the typographic minus.
                "rule": typographic(
                    f"One logarithmic ramp for every panel of this event: projected energy surface density in GeV per mm², "
                    f"from the {FLOOR_PERCENTILE:g}st percentile of this shower's positive lattice-cell densities "
                    f"({floor:.3g}) to its brightest bin ({top:.3g}); {n_below} bins below the floor are drawn at "
                    "the lowest colour."
                ),
            },
            "grid": {"pitch_mm": pitch, "notes": list(notes)},
        }

    momentum = event[selected.momentum]
    # The event block, the pickers' candidates included, is measured with the panels.
    event_block = {
        "event_number": int(event_number),
        "in_selection": member["in_selection"],
        "prev": member["prev"],
        "next": member["next"],
        "n_hits": int(event["n_hits"] or 0),
        "d": event["d"],
        "e1": event["e1"],
        "e2": event["e2"],
        "overlap": event["ovl"],
        "shower": {
            "key": shower, "label": label, "n_hits": rows.n, "energy_gev": total,
            "momentum_gev": momentum,
            "theta": theta, "phi": phi,
            "theta_deg": math.degrees(theta), "phi_deg": math.degrees(phi),
            "p0": [float(v) for v in p0], "first_layer_z": float(p0[2]),
            "direction": [float(v) for v in direction],
            "principal_axis": tilt,
        },
        "candidates": particle_mod.event_candidates(particle, member, particle_mod.basis_of(spec)),
    }

    def measured(pitch: float, notes: list[str]) -> dict[str, Any]:
        return {**build(pitch, notes), "event": event_block}

    notes: list[str] = []
    pitch = START_PITCH_MM
    # Coarsen up front when a wide window would make a grid panel enormous.
    while pitch < MAX_PITCH_MM and 2.0 * half / pitch > MAX_BINS_PER_AXIS:
        pitch *= 2.0
    if pitch > START_PITCH_MM:
        notes.append(f"The {START_PITCH_MM:.0f} mm accumulation grids were coarsened to {pitch:.0f} mm "
                     f"because the window ({half:.0f} mm half-width) would hold more than "
                     f"{MAX_BINS_PER_AXIS} bins per axis.")

    body = None
    start_pitch = pitch
    trimmed = False
    for _attempt in range(6):
        if trimmed:
            # Keep the blocks trimmed, and say whether the grids moved too.
            planes, _ = layer_profile.trim_layer_planes(full_planes, coarsened=pitch > start_pitch)
        body = measured(pitch, notes)
        size = density.budget_size(body)
        if size >= limit and not trimmed:
            # The layer blocks yield before the grids (brief §9.1): trim them
            # and measure the same pitch again before coarsening.
            planes, trimmed = layer_profile.trim_layer_planes(full_planes)
            if trimmed:
                body = measured(pitch, notes)
                size = density.budget_size(body)
        if size < limit or pitch >= MAX_PITCH_MM:
            break
        notes.append(f"Grids coarsened from {pitch:.0f} mm to {2 * pitch:.0f} mm to keep the response under the "
                     f"{limit:,}-byte contract ({size:,} bytes at {pitch:.0f} mm); the lattice panels have no "
                     "coarser form and are served as measured.")
        pitch *= 2.0
    assert body is not None
    if size >= limit:
        # Out of coarser grids with the panels still over: the step notes above
        # say what was tried, and this one says it did not suffice.
        body["grid"]["notes"].append(
            f"The response is still {size:,} bytes at {pitch:.0f} mm and is served as it is.")

    body.update({
        "coordinates": {
            "source": source,
            "residual_max_mm": residual,
            "tolerance_mm": shower_frames.COORDINATE_TOLERANCE_MM,
            "within_tolerance": bool(residual <= shower_frames.COORDINATE_TOLERANCE_MM),
            "note": typographic(
                (_file_coordinates_sentence(record) if source == frame_sql.SOURCE_FILE
                 else "Coordinates: recomputed from the laboratory lattice by the stated SE(3) motions; ")
                + "the motions (P₀ subtracted, then R(θ, φ) applied) were also applied to every cell here, and "
                f"the two differ by at most {residual:.3g} mm"
                + (" (within" if residual <= shower_frames.COORDINATE_TOLERANCE_MM else " (above")
                + f" the {shower_frames.COORDINATE_TOLERANCE_MM:g} mm tolerance)."
            ),
        },
        "window": _window_block(half, halves, window_outside),
        "footprint_mm": [float(fp[0]), float(fp[1]), pitch_z],
        "elapsed_ms": (time.perf_counter() - started) * 1000.0,
    })
    return body
