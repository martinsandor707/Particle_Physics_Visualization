"""F8: where the summed readouts' networks look, in the shower's own frame, against their channel boundaries.

Martin, 2026-12-12, after the meeting with Novitzky: separate figures for a single particle and for an A/B pair, of
the energy-weighted Grad-CAM and Shap-CAM, in the dashboard's Local frame (``f8_local``), with the channel boundaries
of hw#1 (13 channels, the data-driven layout) and ePIC 7 (7 channels, the traditional layout) on the u–w (depth)
view: how each readout adds the 60 layers together is what these figures show first.

Martin, 2026-12-13: the 60-layer network's column, which carried both readouts' boundaries, is left out (too
convoluted), and so is the transverse u–v view. The hw#1 and ePIC 7 networks are separate models from the 60-layer
one, each trained on its own summed channels: their maps differ because summing the layers moved their attention,
which the deck says under every F8 figure (``deck/build_deck.py``, ``F8_NOTE``).

Figures per species, from the ``--f8-bin`` 10-GeV/c momentum bin (40–50 by default; ``f8_select`` chose the showers
from the aggregates alone, and ``extract_extra.py`` extracted their hits):

- ``f8_<sp>_single_<net>_xz`` (net: energy, angle): the mean over the bin's single showers that are contained, in
  the θ window and start in the detector's first layer; rows Grad-CAM × E and Shap-CAM × E, columns the hw#1 and
  ePIC 7 networks, each column with its own readout's channel boundaries. Every member's seams lie in the same
  planes; they are drawn at the window's centre θ, and each member's own lie within the offset the subtitle states;
- ``f8_<sp>_single_<net>_event_xz``: the same for one shower, the bin's most typical; seams exact;
- ``f8_<sp>_pair_xz``: one pair, both showers whole in the frame shower's Local frame (one rigid motion, so the seams
  are exact for both), the segmentation network's maps, each shower's true axis drawn.

Encodings. Grad-CAM × E ≥ 0 on a log colour over :data:`DECADES` decades below the row's peak, viridis. Shap-CAM × E
is signed: a signed log ±(10⁻³ … 1) of the row's peak |value| on PuOr (orange negative, purple positive), the
dashboard's rule. A row shares one scale over its two readouts, so equal colours are equal values; bins below 10⁻³
of the peak are transparent and counted. Every panel is 1:1 in millimetres: 20-mm bins of 4 × 4 × 2 rotated
sub-deposits per cell (``f8_local``), accumulated on a grid that holds the 0.1st–99.9th percentile of every drawn
quantity and drawn in a window cropped from it. The window holds the 1st–99th percentile of the energy and of every
map's |CAM| × E along each axis, plus one cell footprint across and one layer along the depth; u symmetric about
the frame's origin for a single shower (a pair's u follows its two showers), w at least from the calorimeter's
front face to its back face along the axis. Where that depth would draw panels shorter than :data:`MIN_PANEL_H` at
the deck's width beside the legend (the electrons' short, narrow showers), w ends instead where both summed readouts'
channels close past the 99th percentile (:func:`depth_end`), and the subtitle says so. The window is then widened to
hold every bin within one decade of its row's peak (:data:`HOLD_REL`), and snapped out to 20 mm. What lies beyond it
is counted: the energy, and the bins above the colour floor with the largest of them relative to the row's peak. The
comb statistic is measured on the uncropped deposit raster.

**P₀ is the dashboard's anchor, not the true entry point.** For a hadron the first layer holds about 0.1% of the
shower's energy, so its energy centroid can sit far from the true axis (pions of the default bin: median 27 mm, more
than 100 mm for 13%); the shower is then drawn off the w axis, by a shift along its layer planes, so every hit keeps
its channel. The numbers give the offsets; the pair figure draws each shower's true axis, through its true centroid.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
from matplotlib import cm, colors, patheffects
from matplotlib.lines import Line2D

from . import aggregates, containment, f8_local, f8_select, numbers, schema, style

LOG = logging.getLogger("ai4eic.fig_f8")

SLIDE = "F8"
#: The columns: the summed readouts' networks (Martin, 2026-12-13: the 60-layer network's column is left out).
READOUTS = ("hw1", "epic7")
NCOL = len(READOUTS)
SINGLE_NETWORKS = ("energy", "angle")
FIELDS = ("gradcam", "shapcam")
DEFAULT_BIN_GEV = f8_select.DEFAULT_BIN_GEV
#: The colour floor: decades below the row's peak |value|.
DECADES = 3.0
WINDOW_PROBS = (0.01, 0.99)
ACCUM_PROBS = (0.001, 0.999)
#: The window always holds every bin at or above this fraction of its row's peak |value|.
HOLD_REL = 0.1
#: Figure geometry (inches): the deck's width, the tallest figure a slide holds, the room around the panels, and the
#: legend's column at their right (Martin's 2026-12-13 two columns left a third of the deck's width to it).
FIG_W, FIG_H_MAX = 12.5, 6.9
ROOM_W, ROOM_H = 2.55, 2.35
LEGEND_W = 3.7
#: The shortest panel the row labels and colour bars fit beside (inches); a u–w window spanning the calorimeter's whole
#: depth that would draw shorter panels at the deck's width ends instead at the channel holding the shower's end.
MIN_PANEL_H = 1.1
MIN_ASPECT = MIN_PANEL_H / ((FIG_W - ROOM_W - LEGEND_W) / NCOL)
#: The narrowest figure ``fit_figure`` shrinks to (inches), a guard: the room and the legend, and columns as wide as
#: the shortest panel is tall; narrower panels letterbox in them. (The F8 panels' aspect never reaches it: it needs
#: panels over twice as tall as wide.)
MIN_FIG_W = ROOM_W + LEGEND_W + NCOL * MIN_PANEL_H
#: A legend entry longer than this (characters) is broken after its first ": " or ", ".
LEGEND_WRAP = 34
#: The least distance between two colour-bar tick labels (inches): an 11-pt label's height and a little air.
TICK_GAP_IN = 0.18
#: Which readouts' seams each column draws: its own.
SEAMS_ON = {"hw1": ("hw1",), "epic7": ("epic7",)}
SEAM_STYLE = {"hw1": {"color": style.READOUT_STYLE["hw1"].colour, "linestyle": (0, (3.6, 1.6)), "linewidth": 1.25},
              "epic7": {"color": style.READOUT_STYLE["epic7"].colour, "linestyle": "-", "linewidth": 1.25}}
FACE_STYLE = {"color": style.INK, "linestyle": "-", "linewidth": 1.0}
AXIS_STYLE = {"color": style.INK, "linestyle": (0, (1.2, 1.5)), "linewidth": 1.4}
#: A thin white casing under every line, so it reads over the dark and the light end of either ramp.
CASING = [patheffects.withStroke(linewidth=2.7, foreground="white")]
TEXT_CASING = [patheffects.withStroke(linewidth=3.0, foreground="white")]
#: Column titles: each readout's network, as F1 and F7 name it.
COLUMN_TITLE = {r: style.network_label(r) for r in READOUTS}
SEAM_LABEL = {"hw1": "hw#1 channel boundary: 13 channels, data-driven layout",
              "epic7": "ePIC 7 channel boundary: 7 channels, traditional layout"}
FACE_LABEL = "calorimeter front and back faces"
FACE_LABEL_FRONT = "calorimeter front face"
AXIS_LABEL_PAIR = "each shower's true axis, from the front face"
#: Average width of a 12-pt character (inches), to wrap the subtitle to the figure; of a 13-pt one, for the title.
SUBTITLE_CHAR_IN = 0.092
TITLE_CHAR_IN = 0.1
NETWORK_LABEL = {"energy": "energy network", "angle": "angle network", "segmentation": "segmentation network"}
FIELD_LABEL = {"gradcam": "Grad-CAM × E", "shapcam": "Shap-CAM × E"}
SYMBOL = {"proton": "p", "pion": "π", "electron": "e"}
AXIS_NAME = {0: "u", 1: "v", 2: "w"}
AXIS_LABEL = {0: "u [mm]", 2: "depth w [mm]"}
CMAP = {"gradcam": "viridis", "shapcam": "PuOr"}


class NoPair(ValueError):
    """No pair of the species meets F8's pick rule: the pair figure is left out and said to be."""


def readout_edges(r: str) -> np.ndarray:
    """A readout's channel edges in layer ordinals, 0 … 60."""
    return np.concatenate([[0], np.cumsum(schema.READOUTS[r])])


# ------------------------------------------------------------------------------------------------ windows --

def union_quantiles(values: np.ndarray, weights: list[np.ndarray], probs) -> tuple[float, float]:
    """The smallest lower and the largest upper weighted quantile of ``values`` over several non-negative weights."""
    order = np.argsort(values, kind="stable")
    v = values[order]
    lo, hi = np.inf, -np.inf
    for w in weights:
        c = np.cumsum(np.asarray(w, dtype=np.float64)[order])
        if c[-1] <= 0:
            continue
        q = np.interp(np.asarray(probs, dtype=np.float64), c / c[-1], v)
        lo, hi = min(lo, float(q[0])), max(hi, float(q[1]))
    if not np.isfinite(lo):
        raise ValueError("union_quantiles: every weight is zero")
    return lo, hi


def _axis_range(values: np.ndarray, weights: list[np.ndarray], probs, pad: float,
                symmetric: bool) -> tuple[float, float]:
    lo, hi = union_quantiles(values, weights, probs)
    lo, hi = lo - pad, hi + pad
    if symmetric:
        half = max(abs(lo), abs(hi))
        lo, hi = -half, half
    return lo, hi


def depth_end(s: float, layer_z: np.ndarray, z_ref: float) -> float:
    """The depth (mm below ``z_ref`` along the layer normal) where the channel holding depth ``s`` ends, in whichever
    summed readout ends it later; at most the back face."""
    back = f8_local.faces(layer_z, z_ref)[1]
    end = s
    for r in READOUTS:
        seams = f8_local.seam_depths(layer_z, readout_edges(r), z_ref)
        later = seams[seams >= s]
        end = max(end, float(later[0]) if later.size else back)
    return min(end, back)


def window_grid(local: np.ndarray, weights: list[np.ndarray], view: str, theta: float, layer_z: np.ndarray,
                z_ref: float, *, probs=WINDOW_PROBS, symmetric: bool = True, crop_depth: bool = True,
                contain: f8_local.Grid | None = None) -> f8_local.Grid:
    """The u–w grid (module docstring) from the hits' Local-frame centres and non-negative weights (the energy and
    every map's |value|); ``crop_depth``: a window too wide for :data:`MIN_ASPECT` ends at the channel holding the
    upper quantile (:func:`depth_end`) instead of the back face; ``contain``: a grid it must hold (the display
    window, for the accumulation grid). ``view`` must be "xz": the u–v view was dropped (Martin, 2026-12-13)."""
    if view != "xz":
        raise ValueError(f"view {view!r}: F8 draws the u–w view (xz) only")
    pad = max(f8_local.FOOTPRINT_MM)
    axes = (0, 2)
    u = _axis_range(local[:, 0], weights, probs, pad, symmetric)
    q = union_quantiles(local[:, 2], weights, probs)
    pitch = float(layer_z[1] - layer_z[0])
    c = math.cos(theta)
    front, back = (s / c for s in f8_local.faces(layer_z, z_ref))
    w = (min(q[0], front) - pitch, max(q[1], back) + pitch)
    if crop_depth and (u[1] - u[0]) / (w[1] - w[0]) < MIN_ASPECT:
        w = (w[0], max(q[1], depth_end(q[1] * c, layer_z, z_ref) / c) + pitch)
    ranges = [u, w]
    if contain is not None:
        ranges = [(min(lo, float(contain.edges[i][0])), max(hi, float(contain.edges[i][-1])))
                  for i, (lo, hi) in enumerate(ranges)]
    edges = []
    for lo, hi in ranges:
        a, b = f8_local.snap_out(lo, hi)
        edges.append(np.arange(a, b + 0.5 * f8_local.BIN_MM, f8_local.BIN_MM))
    return f8_local.Grid(axes, (edges[0], edges[1]))


def hold(win: f8_local.Grid, acc: f8_local.Grid, strong: np.ndarray,
         symmetric_axes: tuple[bool, bool]) -> f8_local.Grid:
    """``win`` widened, on ``acc``'s bins, to hold every bin of ``acc`` flagged in ``strong``; an axis flagged in
    ``symmetric_axes`` stays symmetric about 0."""
    if not strong.any():
        return win
    edges = []
    for a in (0, 1):
        idx = np.flatnonzero(strong.any(axis=1 - a))
        lo = min(float(win.edges[a][0]), float(acc.edges[a][idx[0]]))
        hi = max(float(win.edges[a][-1]), float(acc.edges[a][idx[-1] + 1]))
        if symmetric_axes[a]:
            half = max(abs(lo), abs(hi))
            lo, hi = -half, half
        lo, hi = max(lo, float(acc.edges[a][0])), min(hi, float(acc.edges[a][-1]))
        edges.append(np.arange(lo, hi + 0.5 * f8_local.BIN_MM, f8_local.BIN_MM))
    return f8_local.Grid(win.axes, (edges[0], edges[1]))


# ------------------------------------------------------------------------------------------------- scenes --

@dataclass
class Scene:
    """What one figure draws: per (field, readout) a raster in the display window (per shower for a mean)."""

    kind: str                  # "single" (the mean of an ensemble), "event" (one shower), "pair"
    view: str                  # "xz" (u–w), the one view F8 draws
    network: str
    species: str
    grid: f8_local.Grid        # the display window
    maps: dict                 # (field, readout) -> raster in the window
    peaks: dict                # field -> the row's peak |value| (accumulation grid, all readouts)
    beyond: dict               # (field, readout) -> {"bins": above the floor beyond the window, "max_rel": largest}
    n: int                     # showers averaged (1 for an event or a pair)
    theta: float               # rad: the θ the seams are drawn at
    z_ref: float               # mm: the z of the frame's origin (P₀)
    layer_z: np.ndarray
    energy_outside: float      # share of the energy beyond the window
    info: dict = field(default_factory=dict)
    axes_lines: list = field(default_factory=list)     # pair: [(label, (u, w) entry, (du, dw) direction)]


def _weights(h: f8_local.Hits, network: str, idx: np.ndarray) -> dict:
    """Per hit of ``idx``: the energy, every (field, readout) CAM × energy of ``network``, and |Shap-CAM| × energy."""
    e = h.energy[idx]
    out = {"energy": e}
    for f in FIELDS:
        for r in READOUTS:
            out[(f, r)] = h.columns[f"{network}_{f}__{r}"][idx] * e
    for r in READOUTS:
        out[("abs_shapcam", r)] = np.abs(out[("shapcam", r)])
    return out


def _scene(kind: str, view: str, network: str, species: str, h: f8_local.Hits, idx: np.ndarray,
           motion: f8_local.Motion, n: int, theta: float, z_ref: float, layer_z: np.ndarray, *,
           symmetric: bool = True, info: dict | None = None) -> Scene:
    from calosrv.query import stagger

    xyz = h.xyz[idx]
    local = motion.apply(xyz)
    pitch = float(layer_z[1] - layer_z[0])
    weights = _weights(h, network, idx)
    span = [weights["energy"]] + [np.abs(w) for k, w in weights.items() if k != "energy"]
    win = window_grid(local, span, view, theta, layer_z, z_ref, symmetric=symmetric)
    acc = window_grid(local, span, view, theta, layer_z, z_ref, probs=ACCUM_PROBS, symmetric=symmetric,
                      crop_depth=False, contain=win)
    sp = f8_local.splat(xyz, motion, weights, acc, layer_pitch=pitch)
    peaks = {f: max(float(np.max(np.abs(sp.maps[(f, r)]))) / n for r in READOUTS) for f in FIELDS}
    strong = np.zeros(acc.shape, dtype=bool)
    for f in FIELDS:
        for r in READOUTS:
            if peaks[f] > 0:
                strong |= np.abs(sp.maps[(f, r)] / n) >= HOLD_REL * peaks[f]
    held = hold(win, acc, strong, (symmetric, False))
    widened = held.shape != win.shape
    win = held
    crop = acc.crop(win)
    inside = np.zeros(acc.shape, dtype=bool)
    inside[crop] = True
    floor = 10.0 ** (-DECADES)
    maps, beyond = {}, {}
    for f in FIELDS:
        for r in READOUTS:
            full = sp.maps[(f, r)] / n
            maps[(f, r)] = full[crop]
            rel = np.abs(full[~inside]) / peaks[f] if peaks[f] > 0 else np.zeros(0)
            beyond[(f, r)] = {"bins": int(np.count_nonzero(rel >= floor)),
                              "max_rel": float(rel.max()) if rel.size else 0.0,
                              "outside_grid": sp.outside[(f, r)] / n,
                              "outside_grid_abs": (sp.outside[("abs_shapcam", r)] / n) if f == "shapcam" else None}
    dep = sp.maps["energy"]
    e_tot = sp.total["energy"]
    energy_outside = (e_tot - float(dep[crop].sum())) / e_tot if e_tot > 0 else float("nan")
    comb = {f"along_{AXIS_NAME[acc.axes[1]]}": stagger.intensity_lag1(dep),
            f"along_{AXIS_NAME[acc.axes[0]]}": stagger.intensity_lag1(dep.T)}
    inf = dict(info or {})
    back = f8_local.faces(layer_z, z_ref)[1]
    back_w = back / math.cos(theta)
    end = float(win.edges[1][-1])
    # cropped: the window ends short of the full depth (which ends a pitch past the back face); the back face is
    # drawn wherever its slanted line enters the window, which a cropped window can still allow
    shallowest = float(f8_local.seam_w(back, theta, [win.edges[0][0], win.edges[0][-1]]).min())
    inf["depth"] = {"back_face_w_mm": back_w, "window_end_w_mm": end, "cropped": bool(end < back_w + pitch),
                    "back_face_drawn": bool(shallowest < end)}
    inf.update(k=sp.k, k_z=sp.k_z, bin_mm=f8_local.BIN_MM, comb_lag1=comb, widened_to_hold=widened,
               energy_outside_accumulation=sp.outside["energy"] / e_tot if e_tot > 0 else None,
               window={AXIS_NAME[win.axes[i]]: [float(win.edges[i][0]), float(win.edges[i][-1])] for i in (0, 1)},
               accumulation={AXIS_NAME[acc.axes[i]]: [float(acc.edges[i][0]), float(acc.edges[i][-1])]
                             for i in (0, 1)})
    return Scene(kind, view, network, species, win, maps, peaks, beyond, n, theta, z_ref, np.asarray(layer_z),
                 energy_outside, inf)


# ------------------------------------------------------------------------------------------------ contexts --

@dataclass
class SingleContext:
    sp: aggregates.Species
    sel: f8_select.Selection
    hits: f8_local.Hits
    p0: np.ndarray
    first: np.ndarray            # per shower: its first populated layer's ordinal
    members: np.ndarray          # shower indices (in ``hits``) of the ensemble: selected, first layer 0
    pick: int                    # shower index of the one-event figure
    layer_z: np.ndarray
    info: dict
    p0_offset: np.ndarray        # per shower (in ``hits``): |P₀ − true entry point| in (x, y), mm; NaN if unselected


@dataclass
class PairContext:
    sp: aggregates.Species
    sel: f8_select.Selection
    hits: f8_local.Hits
    p0: np.ndarray
    event: int
    frame: int                   # shower index (in ``hits``) of the frame shower
    partner: int
    layer_z: np.ndarray
    info: dict
    centroid: dict               # shower index -> its true 3-D centroid (detector frame, mm)


def selection(sp: aggregates.Species, bin_gev: float = DEFAULT_BIN_GEV) -> f8_select.Selection:
    """F8's showers, chosen again from the aggregates and checked against the events ``extract_extra.py`` extracted."""
    lo = f8_select.bin_low(bin_gev)
    face = containment.face_for(sp.root.parent)
    sel = f8_select.select(sp, f8_select.contained_slots(sp, face), p_lo=lo)
    path = Path(sp.root) / "f8_events.parquet"
    if not path.is_file():
        raise FileNotFoundError(f"{path}: missing (run extract_extra.py for {sp.name})")
    ext = pq.read_table(path).to_pydict()
    want = f8_select.events_table(sp, sel)
    a = set(zip(want["event_number"].tolist(), want["origin"].tolist(), want["kind"].tolist()))
    b = set(zip(ext["event_number"], ext["origin"], ext["kind"]))
    if a != b:
        raise ValueError(f"{sp.name}: the F8 selection of {lo:g}-{lo + f8_select.P_BIN_WIDTH_GEV:g} GeV/c differs from "
                         f"the extracted events ({len(a - b)} not extracted, {len(b - a)} extracted but not chosen): "
                         "re-run select_f8.py and extract_extra.py with this bin. With the same bin, the face that "
                         f"decides containment differs: this run's has {face.n_cells:,} cells ({face.source}); "
                         "select_f8.py's selection_info.json records the one it used")
    return sel


def _slot_keys(sp: aggregates.Species, slots: np.ndarray) -> np.ndarray:
    slots = np.asarray(slots, dtype=np.int64)
    return np.asarray(sp.slots["event"], dtype=np.int64)[slots] * 2 + slots % 2


def entry_offsets(sp: aggregates.Species, h: f8_local.Hits, p0: np.ndarray, slots: np.ndarray) -> np.ndarray:
    """Per shower of ``h``: the (x, y) distance (mm) from its P₀ to its true entry point (the true centroid
    back-projected along the true direction to the first layer, calosrv's ``entry_anchor``); NaN for a shower whose
    slot is not in ``slots``."""
    ex, ey = f8_select.entry_points(sp)
    keys = _slot_keys(sp, slots)
    out = np.full(h.n_showers, np.nan)
    pos = np.searchsorted(h.key, keys)
    ok = (pos < h.key.size) & (h.key[np.minimum(pos, h.key.size - 1)] == keys)
    out[pos[ok]] = np.hypot(p0[pos[ok], 0] - ex[slots[ok]], p0[pos[ok], 1] - ey[slots[ok]])
    return out


def _offset_summary(d: np.ndarray) -> dict:
    d = d[np.isfinite(d)]
    if d.size == 0:
        return {}
    return {"n": int(d.size), "median_mm": float(np.median(d)), "p90_mm": float(np.percentile(d, 90)),
            "max_mm": float(d.max()), "share_over_50mm": float(np.mean(d > 50)),
            "share_over_100mm": float(np.mean(d > 100))}


def _index_of(h: f8_local.Hits, key: int) -> int:
    i = int(np.searchsorted(h.key, key))
    if i >= h.key.size or h.key[i] != key:
        raise ValueError(f"shower {key // 2}{'AB'[key % 2]} is not in the F8 file")
    return i


def single_context(sp: aggregates.Species, sel: f8_select.Selection) -> SingleContext:
    path = Path(sp.root) / "f8_singles.parquet"
    if not path.is_file():
        raise FileNotFoundError(f"{path}: missing (run extract_extra.py for {sp.name})")
    cols = [f"{net}_{f}__{r}" for net in SINGLE_NETWORKS for f in FIELDS for r in READOUTS]
    h = f8_local.read_hits(path, cols)
    want = np.unique(_slot_keys(sp, sel.singles))
    in_sel = np.isin(h.key, want)
    if np.count_nonzero(in_sel) != want.size:
        raise ValueError(f"{sp.name}: {want.size - np.count_nonzero(in_sel)} selected single showers have no hit "
                         f"with a positive energy in {path.name}")
    p0, zmin = f8_local.entry_points(h)
    lz = containment.layer_z(sp.meta)
    first = f8_local.first_layer(zmin, lz)
    members = np.flatnonzero(in_sel & (first == 0))
    if members.size == 0:
        raise ValueError(f"{sp.name}: no selected single shower starts in the first layer")
    pick_key = int(_slot_keys(sp, sel.single_picks[:1])[0])
    pick = _index_of(h, pick_key)
    th = np.degrees(h.theta[members])
    counts = np.unique(first[in_sel], return_counts=True)
    offset = entry_offsets(sp, h, p0, np.asarray(sel.singles, dtype=np.int64))
    info = {"n_selected": int(want.size), "n_members": int(members.size),
            "dropped_first_layer_not_0": int(np.count_nonzero(in_sel & (first != 0))),
            "first_layer_counts": {int(k): int(v) for k, v in zip(*counts)},
            "theta_deg_members": [float(th.min()), float(th.max())],
            "p_bin_gev": list(sel.p_bin), "theta_window_deg": list(sel.theta_window_deg),
            "theta_c_deg": sel.theta_c_deg, "rows_dropped": h.dropped_rows,
            "p0_offset_members": _offset_summary(offset[members]),
            "pick": {"event": pick_key // 2, "shower": "AB"[pick_key % 2], "p": float(h.p[pick]),
                     "theta_deg": float(np.degrees(h.theta[pick])), "first_layer": int(first[pick]),
                     "p0_offset_mm": float(offset[pick]), "rule": sel.info["singles"]["pick_rule"]}}
    return SingleContext(sp, sel, h, p0, first, members, pick, lz, info, offset)


def pair_context(sp: aggregates.Species, sel: f8_select.Selection) -> PairContext:
    path = Path(sp.root) / "f8_pairs.parquet"
    if not path.is_file():
        raise FileNotFoundError(f"{path}: missing (run extract_extra.py for {sp.name})")
    if sel.pair_picks.size == 0:
        raise NoPair(f"{sp.name}: no pair meets F8's pick rule ({sel.info['pairs']['pick_rule']}; "
                     f"{sel.info['pairs']['in_class']} pairs in the class)")
    cols = [f"segmentation_{f}__{r}" for f in FIELDS for r in READOUTS]
    h = f8_local.read_hits(path, cols)
    pair = int(sel.pair_picks[0])
    event = int(sp.pairs["event"][pair])
    frame_slot = int(sel.pair_frame[int(np.searchsorted(sel.pairs, pair))])
    if frame_slot // 2 != pair:
        raise ValueError(f"{sp.name}: the frame shower of pair {pair} is slot {frame_slot}")
    frame = _index_of(h, event * 2 + frame_slot % 2)
    partner = _index_of(h, event * 2 + 1 - frame_slot % 2)
    p0, _ = f8_local.entry_points(h)
    slots = np.array([frame_slot, frame_slot ^ 1], dtype=np.int64)
    offset = entry_offsets(sp, h, p0, slots)
    ex, ey = f8_select.entry_points(sp)
    centroid = {s: np.array([sp.slot(c)[k] for c in ("c_true_x", "c_true_y", "c_true_z")], dtype=np.float64)
                for s, k in ((frame, slots[0]), (partner, slots[1]))}
    info = {"event": event, "frame_shower": "AB"[frame_slot % 2], "partner_shower": "AB"[1 - frame_slot % 2],
            "p_frame": float(h.p[frame]), "p_partner": float(h.p[partner]),
            "theta_frame_deg": float(np.degrees(h.theta[frame])),
            "theta_partner_deg": float(np.degrees(h.theta[partner])),
            "entry_separation_mm": float(np.hypot(ex[slots[0]] - ex[slots[1]], ey[slots[0]] - ey[slots[1]])),
            "p0_offset_frame_mm": float(offset[frame]), "p0_offset_partner_mm": float(offset[partner]),
            "rule": sel.info["pairs"]["pick_rule"], "rows_dropped": h.dropped_rows}
    return PairContext(sp, sel, h, p0, event, frame, partner, containment.layer_z(sp.meta), info, centroid)


def single_scene(ctx: SingleContext, network: str, view: str, *, event: bool = False) -> Scene:
    h = ctx.hits
    if event:
        s = ctx.pick
        idx = np.flatnonzero(h.inv == s)
        return _scene("event", view, network, ctx.sp.name, h, idx, f8_local.frame_of_shower(h, ctx.p0, s), 1,
                      float(h.theta[s]), float(ctx.p0[s, 2]), ctx.layer_z, info=dict(ctx.info["pick"]))
    idx = np.flatnonzero(np.isin(h.inv, ctx.members))
    theta_c = math.radians(ctx.sel.theta_c_deg)
    z0 = float(ctx.layer_z[0])
    sc = _scene("single", view, network, ctx.sp.name, h, idx, f8_local.own_frames(h, ctx.p0, idx),
                int(ctx.members.size), theta_c, z0, ctx.layer_z, info={"n": int(ctx.members.size)})
    # every member's P₀ is at the first layer's z, so the members' seams differ by their θ alone
    s_all = np.concatenate([f8_local.seam_depths(ctx.layer_z, readout_edges(r), z0) for r in READOUTS]
                           + [np.asarray(f8_local.faces(ctx.layer_z, z0))])
    th = h.theta[ctx.members]
    half = max(abs(float(sc.grid.edges[0][0])), abs(float(sc.grid.edges[0][-1])))
    sc.info["seam_offset_mm"] = f8_local.seam_spread(s_all, float(th.min()), float(th.max()), theta_c, half)
    sc.info["z_p0_spread_mm"] = float(np.ptp(ctx.p0[ctx.members, 2]))
    return sc


def pair_scene(ctx: PairContext) -> Scene:
    from calosrv.grid import frame as fr

    h = ctx.hits
    idx = np.flatnonzero((h.inv == ctx.frame) | (h.inv == ctx.partner))
    motion = f8_local.frame_of_shower(h, ctx.p0, ctx.frame)
    sc = _scene("pair", "xz", "segmentation", ctx.sp.name, h, idx, motion, 1, float(h.theta[ctx.frame]),
                float(ctx.p0[ctx.frame, 2]), ctx.layer_z, symmetric=False, info=dict(ctx.info))
    z_front = f8_local.faces(ctx.layer_z, 0.0)[0]                 # the front face's detector z
    for s, name in ((ctx.frame, ctx.info["frame_shower"]), (ctx.partner, ctx.info["partner_shower"])):
        d_det = fr.unit_direction(h.theta[s], h.phi[s])
        c = ctx.centroid[s]
        entry = c + (z_front - c[2]) / d_det[2] * d_det          # the true axis at the front face
        start = motion.apply(entry[None, :])[0]
        d = motion.r @ d_det
        sc.axes_lines.append((name, (float(start[0]), float(start[2])), (float(d[0]), float(d[2]))))
    return sc


# ------------------------------------------------------------------------------------------------ drawing --

def relative(v: np.ndarray, peak: float, f: str) -> tuple[np.ma.MaskedArray, int]:
    """The raster as drawn: Grad-CAM × E relative to the peak; Shap-CAM × E as the signed log position
    t = sign · (log10(|v|/peak) + DECADES)/DECADES in [−1, 1]. Masked below 10^−DECADES of the peak |value| (and, for
    Grad-CAM, at or below 0); returns the count of non-zero bins so left out."""
    floor = 10.0 ** (-DECADES)
    if peak <= 0:
        return np.ma.masked_all(v.shape), int(np.count_nonzero(v))
    rel = v / peak
    small = np.abs(rel) < floor
    if f == "gradcam":
        hide = small | (rel <= 0)
        return np.ma.masked_where(hide, rel), int(np.count_nonzero(hide & (v != 0)))
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.sign(rel) * (np.log10(np.abs(rel)) + DECADES) / DECADES
    return np.ma.masked_where(small, t), int(np.count_nonzero(small & (v != 0)))


def _norm(f: str):
    return colors.LogNorm(10.0 ** (-DECADES), 1.0) if f == "gradcam" else colors.Normalize(-1.0, 1.0)


def _draw_raster(ax, scene: Scene, f: str, r: str) -> int:
    data, left_out = relative(scene.maps[(f, r)], scene.peaks[f], f)
    ax.imshow(data, origin="lower", extent=scene.grid.extent, cmap=CMAP[f], norm=_norm(f), interpolation="nearest",
              aspect="equal", zorder=1)
    return left_out


def _seam_lines(ax, scene: Scene, readouts) -> dict:
    """The readouts' channel boundaries and the two faces on a u–w panel (u up, w across)."""
    us = np.array([float(scene.grid.edges[0][0]), float(scene.grid.edges[0][-1])])
    drawn = {"faces": 0}
    for s in f8_local.faces(scene.layer_z, scene.z_ref):
        ax.plot(f8_local.seam_w(s, scene.theta, us), us, zorder=4, path_effects=CASING, **FACE_STYLE)
        drawn["faces"] += 1
    for r in readouts:
        seams = f8_local.seam_depths(scene.layer_z, readout_edges(r), scene.z_ref)
        for s in seams:
            ax.plot(f8_local.seam_w(s, scene.theta, us), us, zorder=5, path_effects=CASING, **SEAM_STYLE[r])
        drawn[r] = int(seams.size)
    return drawn


def _axis_lines(ax, scene: Scene) -> None:
    """Each shower's true axis, labelled at the right edge: the upper line's label above it, the lower's below."""
    w0, w1 = float(scene.grid.edges[1][0]), float(scene.grid.edges[1][-1])
    u0, u1 = float(scene.grid.edges[0][0]), float(scene.grid.edges[0][-1])
    ends = []
    for name, (u, w), (du, dw) in scene.axes_lines:
        if dw <= 0:
            continue
        t = np.array([max(0.0, (w0 - w) / dw), (w1 - w) / dw])
        ax.plot(w + t * dw, u + t * du, zorder=6, path_effects=CASING, **AXIS_STYLE)
        ends.append((float(np.clip(u + t[1] * du, u0, u1)), name))
    ends.sort()
    for i, (ue, name) in enumerate(ends):
        above = i == len(ends) - 1
        ax.annotate(f"shower {name}", (w1, ue), xytext=(-4, 3 if above else -3), textcoords="offset points",
                    ha="right", va="bottom" if above else "top", fontsize=style.TICK_PT, color=style.INK, zorder=7,
                    path_effects=TEXT_CASING)


def _colorbar(fig, axes_row, f: str):
    sm = cm.ScalarMappable(norm=_norm(f), cmap=CMAP[f])
    cb = fig.colorbar(sm, ax=list(axes_row), location="right", fraction=0.03, pad=0.015, aspect=14)
    cb.minorticks_off()
    cb.ax.tick_params(labelsize=style.TICK_PT)
    cb.set_label("relative to peak", fontsize=style.TICK_PT)
    colorbar_ticks(cb, f, np.inf)
    return cb


def colorbar_ticks(cb, f: str, height_in: float) -> None:
    """Every decade where the bar is tall enough for :data:`TICK_GAP_IN` between its labels; else the ends (and, for
    Shap-CAM, the floor between them)."""
    d = int(DECADES)
    if f == "gradcam":
        exps = list(range(d, -1, -1)) if height_in / d >= TICK_GAP_IN else [d, 0]
        ticks = [10.0 ** -k for k in exps]
        labels = [f"{t:g}" for t in ticks]
    else:
        ks = list(range(-d, d + 1)) if height_in / (2 * d) >= TICK_GAP_IN else [-d, 0, d]
        ticks = [k / DECADES for k in ks]
        labels = [(style.MINUS if k < 0 else "") + f"{10.0 ** (abs(k) - d):g}" for k in ks]
        labels[ks.index(0)] = "±" + labels[ks.index(0)]
    cb.set_ticks(ticks)
    cb.set_ticklabels(labels)


def _mev(gev: float) -> str:
    v = gev * 1e3
    return f"{v:.3g} MeV" if v >= 0.01 else f"{v:.2g} MeV"


def figure_size(grid: f8_local.Grid) -> tuple[float, float]:
    """The figure's first size from the panels' aspect: the deck's width, at most :data:`FIG_H_MAX` tall."""
    aspect = grid.span(0) / grid.span(1)
    pw = (FIG_W - ROOM_W - LEGEND_W) / NCOL
    ph = pw * aspect
    if 2.0 * ph + ROOM_H > FIG_H_MAX:
        ph = (FIG_H_MAX - ROOM_H) / 2.0
        pw = ph / aspect
    return round(NCOL * pw + ROOM_W + LEGEND_W, 2), round(2.0 * ph + ROOM_H, 2)


def build(scene: Scene, *, title: str, subtitle: str):
    """Rows Grad-CAM × E and Shap-CAM × E, columns the summed readouts' networks; returns (figure, record)."""
    fig, axes = style.new_figure(figure_size(scene.grid), nrows=2, ncols=NCOL, sharex=True, sharey=True,
                                 squeeze=False)
    record = {"left_out": {}, "seams": {}}
    bars = []
    vert, horiz = scene.grid.axes
    for row, f in enumerate(FIELDS):
        for col, r in enumerate(READOUTS):
            ax = axes[row, col]
            record["left_out"][f"{f}:{r}"] = _draw_raster(ax, scene, f, r)
            record["seams"][f"{f}:{r}"] = _seam_lines(ax, scene, SEAMS_ON[r])
            _axis_lines(ax, scene)
            ax.set_xlim(scene.grid.edges[1][0], scene.grid.edges[1][-1])
            ax.set_ylim(scene.grid.edges[0][0], scene.grid.edges[0][-1])
            ax.set_aspect("equal")
            ax.grid(False)
            if row == 0:
                ax.set_title(COLUMN_TITLE[r], fontsize=style.LABEL_PT)
            if row == len(FIELDS) - 1:
                ax.set_xlabel(AXIS_LABEL[horiz])
            if col == 0:
                ax.set_ylabel(f"{FIELD_LABEL[f]}\n{AXIS_LABEL[vert]}")
        bars.append((_colorbar(fig, axes[row, :], f), f))
    style.suptitle(fig, title)
    aspect = scene.grid.span(0) / scene.grid.span(1)
    _legend(fig, scene)
    fit_figure(fig, axes, aspect, title, subtitle)
    fig.canvas.draw()
    for cb, f in bars:
        colorbar_ticks(cb, f, cb.ax.get_position().height * fig.get_figheight())
    return fig, record


def fit_figure(fig, axes, aspect: float, title: str, subtitle: str, *, iterations: int = 20,
               tol_in: float = 0.005, settle: int = 2):
    """Size the figure to its 1:1 panels, then place the subtitle (returned): the height grows (to
    :data:`FIG_H_MAX`) until the panels fill their columns, else the width shrinks to them (to :data:`MIN_FIG_W`);
    the title and the subtitle are wrapped to the width and placed again after every change, since they move the
    panels, and the column titles take two lines once one is wider than its panel.

    Constrained layout measures a panel's labels where its fixed-aspect box was drawn last, so a box narrower than
    its slot leaves the next layout a stale margin: the layout is drawn ``settle`` more times at every size, the
    height steps by the slope it is measured to have, and once a height that is too short and one that is tall
    enough bracket the fit, a step is taken only well inside the bracket and it is bisected otherwise, ending on the
    tall one, where the boxes fill their columns and every horizontal margin is measured where it is drawn. A height
    measured too short at or above the tall one voids it (the layout's history, not the height, decided it), and a
    bracketed fit ends only on a height measured tall enough."""
    engine = fig.get_layout_engine()
    slope, last = 0.5, None                       # d(slot height)/d(figure height): two rows, until measured
    lo = hi = None                                # at this width: a height found too short, and one tall enough
    split = False                                 # the column titles on two lines, once (never back: no flip-flop)
    for i in range(iterations):
        fig._suptitle.set_text(wrap(title, fig.get_figwidth(), TITLE_CHAR_IN))
        sub = style.subtitle(fig, wrap(subtitle, fig.get_figwidth()))
        for _ in range(settle):
            fig.canvas.draw()
        w, h = fig.get_size_inches()
        if not split and i < iterations - 1 and _titles_too_wide(fig, axes):
            split = True
            for c, r in enumerate(READOUTS):
                axes[0, c].set_title(column_title(r, two_lines=True), fontsize=style.LABEL_PT)
            lo = hi = last = None                 # taller titles: the heights found so far no longer bracket it
            sub.remove()
            engine.set(rect=(0.0, 0.0, 1.0, 1.0))
            continue
        cell = axes[0, 0].get_position(original=True)
        cw, ch = cell.width * w, cell.height * h
        if last is not None and abs(last[0] - w) < 1e-9 and abs(h - last[1]) > 1e-6:
            slope = min(1.0, max(0.2, (ch - last[2]) / (h - last[1])))
        last = (w, h, ch)
        tall = ch >= cw * aspect
        if not tall:
            lo = h if lo is None else max(lo, h)
            if hi is not None and hi <= lo:
                hi = None                         # found tall enough there from another layout: not a bracket
        else:
            hi = h if hi is None else min(hi, h)
        # never a height the room alone would fill: a guard against a step through zero
        new_w, new_h = w, max(ROOM_H, h + (cw * aspect - ch) / slope)
        if new_h > FIG_H_MAX:
            ch2 = ch + slope * (FIG_H_MAX - h)
            new_w, new_h = max(MIN_FIG_W, w - NCOL * (cw - ch2 / aspect)), FIG_H_MAX
        if new_w != w:
            lo = hi = None                        # a new width: the heights found so far no longer bracket it
        elif lo is not None and hi is not None:
            # a step that lands near either end shrinks the bracket too little (the layout's hysteresis can leave a
            # jump, not a root, between them): it is bisected instead, so the bracket always halves
            margin = 0.1 * (hi - lo)
            new_h = hi if hi - lo < tol_in else new_h if lo + margin < new_h < hi - margin else 0.5 * (lo + hi)
        # once bracketed, end on the tall side, measured tall enough, where the boxes fill their columns
        at_hi = lo is None or hi is None or (tall and h >= hi - 1e-9)
        if at_hi and abs(new_h - h) < tol_in and abs(new_w - w) < tol_in:
            return sub
        if i == iterations - 1:
            LOG.warning("fit_figure: no fit within %d iterations at %.3f × %.3f in (panel %.3f × %.3f in, aspect "
                        "%.3f)", iterations, w, h, cw, ch, aspect)
            return sub
        sub.remove()
        engine.set(rect=(0.0, 0.0, 1.0, 1.0))
        fig.set_size_inches(new_w, new_h)
    return sub


def _titles_too_wide(fig, axes) -> bool:
    """Whether a column title is wider than its panel (as last drawn), so that it would meet its neighbour. The deck's
    style sets a title at the left (``axes.titlelocation``), not in ``ax.title``: every title position is measured."""
    r = fig.canvas.get_renderer()
    tol = style.OVERLAP_TOLERANCE_PT * fig.dpi / 72.0
    return any(t is not None and t.get_text() and t.get_window_extent(r).width > ax.get_window_extent(r).width + tol
               for ax in axes[0, :]
               for t in (ax.title, getattr(ax, "_left_title", None), getattr(ax, "_right_title", None)))


def column_title(readout: str, *, two_lines: bool = False) -> str:
    """A column's title, its network named as F1 and F7 name it; on two lines after its first ", " if asked."""
    head, sep, tail = COLUMN_TITLE[readout].partition(", ")
    return f"{head},\n{tail}" if two_lines and sep else COLUMN_TITLE[readout]


def legend_label(text: str) -> str:
    """A legend entry for the column at the panels' right: one longer than :data:`LEGEND_WRAP` characters is
    broken after its first ": " or ", "."""
    if len(text) <= LEGEND_WRAP:
        return text
    for sep in (": ", ", "):
        head, found, tail = text.partition(sep)
        if found:
            return f"{head}{found.rstrip()}\n{tail}"
    return text


def wrap(text: str, width_in: float, char_in: float = SUBTITLE_CHAR_IN) -> str:
    """``text`` wrapped to a figure ``width_in`` wide at the subtitle's size, or at ``char_in`` inches a character
    (paragraphs split on newlines)."""
    import textwrap

    chars = max(40, int((width_in - 0.25) / char_in))
    return "\n".join(textwrap.fill(par, chars, break_on_hyphens=False) for par in text.split("\n"))


def _legend(fig, scene: Scene) -> None:
    handles, labels = [], []
    for r in READOUTS:
        handles.append(Line2D([], [], path_effects=CASING, **SEAM_STYLE[r]))
        labels.append(SEAM_LABEL[r])
    handles.append(Line2D([], [], path_effects=CASING, **FACE_STYLE))
    labels.append(FACE_LABEL if scene.info.get("depth", {}).get("back_face_drawn", True) else FACE_LABEL_FRONT)
    if scene.axes_lines:
        handles.append(Line2D([], [], path_effects=CASING, **AXIS_STYLE))
        labels.append(AXIS_LABEL_PAIR)
    fig.legend(handles, [legend_label(t) for t in labels], loc="outside right center", ncol=1, frameon=False,
               fontsize=style.LEGEND_PT)


# ------------------------------------------------------------------------------------------------- texts --

def _view_name(view: str) -> str:
    if view != "xz":
        raise ValueError(f"view {view!r}: F8 draws the u–w view (xz) only")
    return "u–w"


def colour_note(scene: Scene) -> str:
    """The subtitle's last sentences: what the colours are relative to, and the crop of the depth if any."""
    per = "per 20-mm bin and shower" if scene.kind == "single" else "per 20-mm bin"
    note = (f"Each row is relative to its peak {per} ({FIELD_LABEL['gradcam']} {_mev(scene.peaks['gradcam'])}, "
            f"|{FIELD_LABEL['shapcam']}| {_mev(scene.peaks['shapcam'])}); blank below 10⁻³ of it.")
    d = scene.info.get("depth", {})
    if d.get("cropped"):
        note = (f"Drawn until both readouts' channels close past 99% of the energy and of each map (the back face is "
                f"at w = {d['back_face_w_mm']:.0f} mm); {100.0 * scene.energy_outside:.1f}% of the energy lies outside "
                f"the window. " + note)
    return note


def single_title(scene: Scene) -> str:
    what = "one shower" if scene.kind == "event" else f"mean of {scene.n} showers"
    return (f"Single {SYMBOL[scene.species]}: where the {NETWORK_LABEL[scene.network]} looks, "
            f"Local frame ({_view_name(scene.view)}), {what}")


def single_subtitle(scene: Scene, ctx: SingleContext) -> str:
    lo, hi = ctx.sel.p_bin
    t0, t1 = ctx.sel.theta_window_deg
    frame = "the energy centroid of its first layer, and rotated so its direction is +w."
    if scene.kind == "single":
        first = (f"Contained showers of p {lo:g}–{hi:g} GeV/c and θ {t0:g}–{t1:g}° whose first hit is in the first "
                 f"layer. Local frame: each shower moved to P₀, {frame}")
    else:
        p = ctx.info["pick"]
        first = (f"Event {p['event']}, shower {p['shower']}: p = {p['p']:.1f} GeV/c, θ = {p['theta_deg']:.2f}°, the "
                 f"most typical contained shower of {lo:g}–{hi:g} GeV/c and θ {t0:g}–{t1:g}°. Local frame: moved to "
                 f"P₀, {frame}")
    if scene.kind == "single":
        second = (f"Layer planes tilt by θ in this frame: boundaries drawn at "
                  f"θ = {math.degrees(scene.theta):.0f}°, each shower's own within "
                  f"{scene.info['seam_offset_mm']:.0f} mm.")
    else:
        second = "Layer planes tilt by θ in this frame; the boundaries are this shower's own."
    return f"{first} {second} {colour_note(scene)}"


def pair_title(scene: Scene) -> str:
    return (f"Two {SYMBOL[scene.species]}: where the segmentation network looks, Local frame of shower "
            f"{scene.info['frame_shower']} (u–w), one pair")


def pair_subtitle(scene: Scene) -> str:
    i = scene.info
    f, o = i["frame_shower"], i["partner_shower"]
    return (f"Event {i['event']}: shower {f} p = {i['p_frame']:.1f} GeV/c, θ = {i['theta_frame_deg']:.2f}°; shower {o} "
            f"p = {i['p_partner']:.1f} GeV/c, θ = {i['theta_partner_deg']:.2f}°; true entry points "
            f"{i['entry_separation_mm']:.0f} mm apart. Local frame of shower {f}: both showers moved by one motion to "
            f"{f}'s P₀, the energy centroid of its first layer, and rotated so {f}'s direction is +w, so the layer "
            f"boundaries are exact for both. {colour_note(scene)}")


# ------------------------------------------------------------------------------------------------ numbers --

def add_numbers(nb: numbers.Numbers, scene: Scene, record: dict, stem: str) -> None:
    sp = scene.species
    base = f"f8.{stem}"
    nb.add(SLIDE, f"{base}.n", f"{stem}: showers averaged", scene.n,
           definition="the single showers the maps are the mean of (1 for one shower or one pair).",
           info=_jsonable(scene.info), species=sp)
    for f in FIELDS:
        nb.add(SLIDE, f"{base}.peak.{f}", f"{stem}: {FIELD_LABEL[f]} row peak |value| per bin", scene.peaks[f] * 1e3,
               unit=" MeV", definition="the largest |Σ CAM · E| of a 20 × 20 mm bin over the row's readouts (hw#1 "
               "and ePIC 7; per shower for a mean); the row's colours are relative to it.", species=sp)
        for r in READOUTS:
            b = scene.beyond[(f, r)]
            nb.add(SLIDE, f"{base}.not_drawn.{f}.{r}", f"{stem}: {FIELD_LABEL[f]}, {r}: bins below the floor",
                   record["left_out"][f"{f}:{r}"],
                   definition="non-zero bins of the window below 10⁻³ of the row's peak |value| (Grad-CAM: or ≤ 0), "
                              "left transparent.", species=sp, readout=r)
            nb.add(SLIDE, f"{base}.beyond.{f}.{r}", f"{stem}: {FIELD_LABEL[f]}, {r}: drawn bins beyond the window",
                   b["bins"], definition="bins of the accumulation grid outside the drawn window at or above the "
                   "floor; max_rel the largest of them relative to the row's peak.", max_rel=b["max_rel"],
                   outside_grid=b["outside_grid"], outside_grid_abs=b["outside_grid_abs"], species=sp, readout=r)
    nb.add(SLIDE, f"{base}.energy_outside", f"{stem}: energy beyond the window", scene.energy_outside, unit="%",
           scale=100.0, definition="share of the deposited energy outside the drawn window, after splatting.",
           species=sp)
    comb = scene.info["comb_lag1"]
    nb.add(SLIDE, f"{base}.comb", f"{stem}: comb statistic of the deposit raster", None,
           definition="lag-1 autocorrelation of the detrended energy profiles of the uncropped 20-mm deposit raster "
                      "along each axis (calosrv stagger.intensity_lag1): the summed profile and the brightest row; "
                      "a comb reads below −0.10.",
           note="; ".join(f"{k}: " + ", ".join(f"{n} {_signed(v)}" for n, v in d.items()) for k, d in comb.items()),
           comb=comb, species=sp)


def _signed(v) -> str:
    return "–" if v is None else f"{v:+.2f}".replace("-", style.MINUS)


def _jsonable(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "comb_lag1"}


# ---------------------------------------------------------------------------------------------------- make --

def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers, bin_gev: float = DEFAULT_BIN_GEV) -> list[Path]:
    out = Path(out_dir)
    sel = selection(sp, bin_gev)
    paths: list[Path] = []
    sctx = single_context(sp, sel)
    for net in SINGLE_NETWORKS:
        for event in (False, True):
            sc = single_scene(sctx, net, "xz", event=event)
            fig, rec = build(sc, title=single_title(sc), subtitle=single_subtitle(sc, sctx))
            stem = f"f8_{sp.name}_single_{net}{'_event' if event else ''}_xz"
            paths += style.save(fig, out, stem)
            add_numbers(nb, sc, rec, stem)
            LOG.info("%s: %s", stem, {k: v for k, v in sc.info.items() if k in ("seam_offset_mm", "window")})
    stem = f"f8_{sp.name}_pair_xz"
    try:
        pctx = pair_context(sp, sel)
    except NoPair as exc:
        LOG.warning("%s: no pair figure: %s", stem, exc)
        nb.unavailable(SLIDE, f"f8.{stem}.n", f"{stem}: not drawn", str(exc))
        pctx = None
    if pctx is not None:
        sc = pair_scene(pctx)
        fig, rec = build(sc, title=pair_title(sc), subtitle=pair_subtitle(sc))
        paths += style.save(fig, out, stem)
        add_numbers(nb, sc, rec, stem)
    nb.add(SLIDE, f"f8.{sp.name}.selection", f"{sp.name}: F8's single showers", sctx.info["n_members"],
           definition=("single showers of the momentum bin, contained, in the θ window (f8_select), whose first "
                       "populated layer is the detector's first, so every one has its seams in the same planes "
                       "below its P₀."), singles=sctx.info, pair=pctx.info if pctx else None, selection=sel.info,
           species=sp.name)
    return paths
