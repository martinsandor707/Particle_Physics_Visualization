"""F8: where along depth a shower's energy lies, and where the networks' attention lies.

Issue #6 asks for a plot that highlights "the middle of the shower for good energy and its edge for good position".
"Good" is the baseline, the simulated truth. The middle and the edge are read along depth Z (Martin, 2026-12-11):

- **the middle**, for energy: the layers holding the central half of the shower's energy (``accum_attention.band_masks``:
  a layer whose energy midpoint lies in [0.25, 0.75]);
- **the end**, the edge along Z, for position: the layers holding its last quarter (midpoint above 0.75).

Bands are whole layers, so a band holds near 50% or 25% of the energy, not exactly that, and every figure prints the
share it holds. Martin asked for two versions, truth only and attention, and for each map in the two projections the
dashboard's depth panels draw: X–Z and Y–Z, absolute frame, Z = z − 3649 mm horizontal, 1:1.

- ``f8_truth_{xz,yz}_<species>``: one shower's true energy, with the middle marked in (a) and the end in (b). Under
  each map is the shower's energy share per layer, with the band shaded.
- ``f8_attention_{xz,yz}_<species>``: the same shower's Shap-CAM map from the energy network (a) and the angle network
  (b), each with its band from the truth. Under each map are the shower's per-layer shares of the energy and of the
  network's attention: Shap-CAM φ⁺ and φ⁻ as shares of Σ|φ|, and Grad-CAM.
- ``f8_bands_<species>``: over every shower of the species, per 10-GeV/c bin, the enrichment of each network's
  attention in the band, ⟨attention share in the band⟩ / ⟨energy share of the same layers⟩. A value of 1 means the
  attention follows the energy. Each value has its 95% interval: the delete-one-group jackknife over 32 groups of
  showers, Student-t.

**The shower** is one of the bin's seeded random examples (``extract.py --examples``, 8 by default): the one whose energy
profile is closest to the bin's mean profile (the smallest L1 distance between the per-layer shares). It is therefore
a typical shower of the bin, not a hand-picked one. The rule and the distance are in numbers.md.

**The maps** follow the dashboard's single-event rules:

- each cell's value is spread over its footprint (48.27 mm in x, 48.6 mm in y, calosrv ``grid/frame.py``) onto 10-mm
  display bins by area overlap, one bin per layer along Z, so the irregular lattice leaves no comb;
- the transverse window is the Models page's per-axis event window (``query/event_inspector.py``
  ``_window_per_axis``): the energy-weighted 0.1st–99.9th percentile of the cell centres, padded by one footprint,
  snapped outward to 20 mm, never below ±150 mm;
- nothing is drawn below 10⁻³ of the map's peak |value|, and the count is reported;
- the energy map uses the dashboard's light-screen ramp for a white card (``palette.js`` ``viridis_light``, through
  its log transfer t^1.85, fading in over 0.8 decade above the floor);
- the signed Shap-CAM map uses its light PuOr arms (orange negative, purple positive), each map relative to its own
  peak |value|.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from . import stats, style
from .accum_attention import band_masks

LOG = logging.getLogger("ai4eic.fig_f8")

SLIDE = "F8"
READOUT = "60"
READOUTS = ("60", "hw1", "epic7")
DEFAULT_BIN_GEV = 40.0
#: The cell footprint (mm): the pitch between adjacent cells of one row (x) or one column (y); calosrv grid/frame.py.
FOOTPRINT_MM = {"x": 48.27, "y": 48.6}
DISPLAY_BIN_MM = 10.0
WINDOW_PERCENTILES = (0.1, 99.9)
WINDOW_SNAP_MM = 20.0
WINDOW_MIN_HALF_MM = 150.0
Z_SNAP_MM = 20.0
#: Nothing is drawn below this many decades under a map's peak |value| (the dashboard's display floor).
FLOOR_DECADES = 3.0
LIGHT_FIELD_GAMMA = 1.85
LIGHT_FIELD_FADE_DECADES = 0.8
BAND_INDEX = {"front": 0, "middle": 1, "end": 2}
BAND_TEXT = {"middle": "the central 50% of the energy", "end": "the last 25% of the energy"}
#: (network, band) of each column: energy reads the middle, position (the angle network) the end.
COLUMNS = (("energy", "middle"), ("angle", "end"))
QUANTITY = {"energy": "Energy", "angle": "Position"}
NETWORK_LABEL = {"energy": "energy network", "angle": "angle network", "segmentation": "segmentation network"}
#: The bins pooled for the per-readout numbers: 0–70 GeV/c, the training-range edge left out.
POOLED_BINS = tuple(range(7))
#: The map row is sized this much taller than the window needs, so 1:1 never cuts the window.
MAP_SLACK = 1.03
#: The widest map: its transverse span is at most this share of its Z span, so a figure stays under about 7 in and
#: fits a 16:9 slide. The Z axis grows to the detector's depth first; only then is a wider window cut (and said so).
MAX_MAP_RATIO = 0.55
PROFILE_H_IN = 1.7
BAND_FACE_STYLE = {"color": style.INK, "linestyle": (0, (4, 3)), "linewidth": 1.1}
#: The band in the profile row: a pale gold wash; in the truth version its energy is filled in gold.
BAND_WASH, BAND_FILL = "#f4e6b8", "#d6a21e"

# The dashboard's light-screen ramps (calosrv/static/js/palette.js), sRGB 0-255.
VIRIDIS_LIGHT_ANCHORS = ((232, 246, 243), (178, 226, 226), (102, 194, 164), (29, 145, 192), (34, 94, 168),
                         (8, 29, 88))
WHITE = (255, 255, 255)
ARM_NEG_LIGHT = ((0.0, WHITE), (0.038, (254, 224, 182)), (0.082, (253, 184, 99)), (0.149, (224, 130, 20)),
                 (1 / 6, (211, 118, 16)), (0.529, (179, 88, 6)), (1.0, (127, 59, 8)))
ARM_POS_LIGHT = ((0.0, WHITE), (0.051, (216, 218, 235)), (0.115, (178, 171, 210)), (1 / 6, (146, 135, 185)),
                 (0.402, (128, 115, 172)), (1.0, (96, 59, 145)))

#: Profile marks: the energy (truth) is a grey fill, Shap-CAM's parts the light PuOr's ends, Grad-CAM ink and dashed.
ENERGY_FILL, ENERGY_EDGE = "#d9d8d2", style.INK2
POS_COLOUR, NEG_COLOUR = "#603b91", "#b35806"
GRAD_STYLE = {"color": style.INK, "linewidth": 1.6, "linestyle": (0, (1, 1.4))}
#: The networks in the enrichment figure: ink circles and Dark2 magenta squares (neither is a readout's colour).
NETWORK_STYLE = {"energy": (style.INK, "o"), "angle": ("#e7298a", "s")}
#: The enrichment figure's measures: Shap-CAM |φ| filled and solid, Grad-CAM open and dotted (as in the profiles).
MEASURE_STYLE = {"abs_shap": ("Shap-CAM |φ|", "-", True), "grad": ("Grad-CAM", ":", False)}

Z_AXIS_LABEL = f"Z = z {style.MINUS} 3649 — depth [mm]"


# ------------------------------------------------------------------------------------------------- colours --

_D65 = np.array([0.95047, 1.0, 1.08883])
_RGB_TO_XYZ = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
_XYZ_TO_RGB = np.array([[3.2406, -1.5372, -0.4986], [-0.9689, 1.8758, 0.0415], [0.0557, -0.2040, 1.0570]])


def _linear(c: np.ndarray) -> np.ndarray:
    v = c / 255.0
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def _encode(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return 255.0 * np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


def to_lab(rgb) -> np.ndarray:
    """CIELAB (D65) of (n, 3) sRGB triples in 0–255, as palette.js ``toLab``."""
    xyz = _linear(np.atleast_2d(np.asarray(rgb, dtype=np.float64))) @ _RGB_TO_XYZ.T / _D65
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], axis=1)


def from_lab(lab) -> np.ndarray:
    """(n, 3) sRGB in 0–255 of CIELAB (D65) triples."""
    lab = np.atleast_2d(np.asarray(lab, dtype=np.float64))
    fy = (lab[:, 0] + 16) / 116
    f = np.stack([fy + lab[:, 1] / 500, fy, fy - lab[:, 2] / 200], axis=1)
    xyz = np.where(f ** 3 > 0.008856, f ** 3, (f - 16 / 116) / 7.787) * _D65
    return _encode(xyz @ _XYZ_TO_RGB.T)


def lab_table(anchors, n: int = 256) -> np.ndarray:
    """(n, 3) sRGB in [0, 1]: evenly spaced anchors interpolated in CIELAB (palette.js ``buildLabTable``)."""
    labs = to_lab(anchors)
    seg = len(anchors) - 1
    t = np.arange(n) / (n - 1) * seg
    i = np.minimum(seg - 1, np.floor(t).astype(int))
    return from_lab(labs[i] + (labs[i + 1] - labs[i]) * (t - i)[:, None]) / 255.0


VIRIDIS_LIGHT = lab_table(VIRIDIS_LIGHT_ANCHORS)


def arm_colour(arm, p) -> np.ndarray:
    """(n, 3) sRGB in [0, 1] at arm positions p of positioned anchors, linear in sRGB (palette.js ``armColour``)."""
    p = np.clip(np.asarray(p, dtype=np.float64), 0.0, 1.0)
    pos = np.array([a[0] for a in arm])
    cols = np.array([a[1] for a in arm], dtype=np.float64)
    i = np.clip(np.searchsorted(pos, p, side="right") - 1, 0, len(arm) - 2)
    p0, p1 = pos[i], pos[i + 1]
    f = np.clip((p - p0) / np.where(p1 > p0, p1 - p0, 1.0), 0.0, 1.0)[:, None]
    return (cols[i] + (cols[i + 1] - cols[i]) * f) / 255.0


def _decades(v: np.ndarray, peak: float) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.log10(np.abs(v) / peak)


def energy_rgba(v, peak: float) -> np.ndarray:
    """RGBA of non-negative values on the light field ramp, 10⁻³ … 1 of ``peak``; transparent below the floor."""
    v = np.asarray(v, dtype=np.float64)
    out = np.zeros(v.shape + (4,))
    if not peak > 0:
        return out
    dec = _decades(v, peak)
    on = np.isfinite(dec) & (dec >= -FLOOR_DECADES) & (v > 0)
    t = np.clip(dec[on] / FLOOR_DECADES + 1.0, 0.0, 1.0)
    out[on, :3] = VIRIDIS_LIGHT[np.rint(255 * t ** LIGHT_FIELD_GAMMA).astype(int)]
    out[on, 3] = np.clip((dec[on] + FLOOR_DECADES) / LIGHT_FIELD_FADE_DECADES, 0.0, 1.0)
    return out


def signed_rgba(v, peak: float) -> np.ndarray:
    """RGBA of signed values on the light PuOr arms, ±(10⁻³ … 1) of ``peak`` on a log scale; transparent below."""
    v = np.asarray(v, dtype=np.float64)
    out = np.zeros(v.shape + (4,))
    if not peak > 0:
        return out
    dec = _decades(v, peak)
    on = np.isfinite(dec) & (dec >= -FLOOR_DECADES)
    p = np.clip(dec / FLOOR_DECADES + 1.0, 0.0, 1.0)
    for mask, arm in ((on & (v > 0), ARM_POS_LIGHT), (on & (v < 0), ARM_NEG_LIGHT)):
        if mask.any():
            out[mask, :3] = arm_colour(arm, p[mask])
            out[mask, 3] = 1.0
    return out


# ------------------------------------------------------------------------------------------------- shower --

@dataclass
class Shower:
    """One example shower: its cells (one row per cell), their map values, and how it was chosen."""

    index: int
    bin: int
    p: float
    theta: float
    event: int
    origin: int
    x: np.ndarray
    y: np.ndarray
    energy: np.ndarray
    layer: np.ndarray
    maps: dict
    n_layers: int
    distance: float
    n_candidates: int

    def per_layer(self, values) -> np.ndarray:
        return np.bincount(self.layer, weights=np.asarray(values, dtype=np.float64),
                           minlength=self.n_layers)[:self.n_layers]

    @property
    def e_layer(self) -> np.ndarray:
        return self.per_layer(self.energy)


def mean_profile(A: dict, b: int) -> np.ndarray | None:
    """The bin's mean energy share per layer (each shower's own shares, averaged); None for an empty bin."""
    n = float(A["g_n"][b].sum())
    return A["g_e_layer"][b].sum(axis=0) / n if n > 0 else None


def bin_of(A: dict, p_gev: float) -> int:
    edges = np.asarray(A["p_bin_edges_gev"], dtype=np.float64)
    return int(np.clip(np.searchsorted(edges, p_gev, side="right") - 1, 0, edges.size - 2))


def pick_shower(A: dict, b: int) -> Shower | None:
    """The bin's example whose energy profile is closest (L1) to the bin's mean profile; None without one."""
    if "ex_bin" not in A:
        return None
    cand = np.flatnonzero(np.asarray(A["ex_bin"]) == b)
    prof = mean_profile(A, b)
    if cand.size == 0 or prof is None:
        return None
    L = int(np.asarray(A["layer_front_mm"]).size)
    idx = np.asarray(A["ex_index"])
    layer = np.asarray(A["ex_row_layer"]).astype(np.int64)
    energy = np.asarray(A["ex_row_energy"], dtype=np.float64)
    dist = []
    for i in cand:
        m = idx == i
        e = np.bincount(layer[m], weights=energy[m], minlength=L)[:L]
        dist.append(float(np.abs(e / e.sum() - prof).sum()))
    k = int(np.argmin(dist))
    i = int(cand[k])
    m = idx == i
    maps = {key[len("ex_row_"):]: np.asarray(A[key])[m] for key in A if key.startswith("ex_row_") and "__" in key}
    return Shower(index=i, bin=b, p=float(A["ex_p"][i]), theta=float(A["ex_theta"][i]), event=int(A["ex_event"][i]),
                  origin=int(A["ex_origin"][i]), x=np.asarray(A["ex_row_x"], dtype=np.float64)[m],
                  y=np.asarray(A["ex_row_y"], dtype=np.float64)[m], energy=energy[m], layer=layer[m], maps=maps,
                  n_layers=L, distance=dist[k], n_candidates=int(cand.size))


@dataclass
class Band:
    name: str
    layers: np.ndarray          # the band's layer ordinals, the empty layers beyond the shower left out
    z_lo: float                 # its front face, Z (mm)
    z_hi: float                 # its back face
    energy_share: float


def bands_of(e_layer: np.ndarray, front_mm: np.ndarray, pitch: float) -> dict[str, Band]:
    """The shower's front, middle and end bands in whole layers (``accum_attention.band_masks``).

    ``band_masks`` puts the empty layers before the shower in its front band and those after it in its end band; they
    hold no energy and no attention, so the drawn band stops at the shower's first and last populated layers.
    """
    hit = np.flatnonzero(e_layer > 0)
    if hit.size == 0:
        return {name: Band(name, np.zeros(0, dtype=np.int64), math.nan, math.nan, 0.0) for name in BAND_INDEX}
    m = band_masks(e_layer[None])[0]
    tot = float(e_layer.sum())
    out = {}
    for name, j in BAND_INDEX.items():
        ls = np.flatnonzero(m[:, j])
        ls = ls[(ls >= hit.min()) & (ls <= hit.max())]
        if ls.size == 0:
            out[name] = Band(name, ls, math.nan, math.nan, 0.0)
            continue
        out[name] = Band(name, ls, float(front_mm[ls[0]]), float(front_mm[ls[-1]] + pitch),
                         float(e_layer[ls].sum() / tot))
    return out


# --------------------------------------------------------------------------------------------- projection --

def weighted_range(values, weights) -> tuple[float, float]:
    """The cell positions holding the weighted 0.1st and 99.9th percentiles (calosrv ``_weighted_range``)."""
    v = np.asarray(values, dtype=np.float64)
    if v.size == 0:
        return 0.0, 0.0
    w = np.clip(np.asarray(weights, dtype=np.float64), 0.0, None)
    total = float(w.sum())
    if not total > 0:
        return float(v.min()), float(v.max())
    order = np.argsort(v, kind="stable")
    v, cum = v[order], np.cumsum(w[order])
    i0 = int(np.searchsorted(cum, total * WINDOW_PERCENTILES[0] / 100.0, side="right"))
    i1 = int(np.searchsorted(cum, total * WINDOW_PERCENTILES[1] / 100.0, side="left"))
    i0 = min(max(i0, 0), v.size - 1)
    i1 = min(max(i1, i0), v.size - 1)
    return float(v[i0]), float(v[i1])


def window(values, weights, pad: float) -> tuple[float, float]:
    """(centre, half-width) of one transverse axis: calosrv's per-axis event window (``_window_per_axis``)."""
    lo, hi = weighted_range(values, weights)
    snap = WINDOW_SNAP_MM
    c = round(0.5 * (lo + hi) / snap) * snap
    half = max(hi - c, c - lo)
    return float(c), float(max(math.ceil((half + pad) / snap - 1e-9) * snap, WINDOW_MIN_HALF_MM))


def splat(t, width: float, layer, values, lo: float, step: float, n: int, n_layers: int) -> np.ndarray:
    """(n_layers, n): each value spread uniformly over [t − width/2, t + width/2] onto the bins
    [lo + k·step, lo + (k + 1)·step) by area overlap. What falls outside the bins is dropped; the caller counts it."""
    t = np.asarray(t, dtype=np.float64)
    v = np.asarray(values, dtype=np.float64)
    layer = np.asarray(layer, dtype=np.int64)
    a = (t - 0.5 * width - lo) / step
    z = (t + 0.5 * width - lo) / step
    k0 = np.floor(a).astype(np.int64)
    out = np.zeros((n_layers, n))
    for j in range(int(math.ceil(width / step)) + 2):
        k = k0 + j
        frac = np.clip(np.minimum(z, k + 1) - np.maximum(a, k), 0.0, None) * (step / width)
        ok = (frac > 0) & (k >= 0) & (k < n)
        np.add.at(out, (layer[ok], k[ok]), v[ok] * frac[ok])
    return out


@dataclass
class Projection:
    axis: str                   # "x" or "y": the transverse axis drawn
    centre: float
    half: float
    image: np.ndarray           # (n_layers, n): the value per display bin
    outside: float              # share of Σ|value| beyond the window

    @property
    def lo(self) -> float:
        return self.centre - self.half

    @property
    def hi(self) -> float:
        return self.centre + self.half

    @property
    def peak(self) -> float:
        return float(np.abs(self.image).max(initial=0.0))

    def below_floor(self) -> tuple[int, float]:
        """Bins with a value under the display floor, and their share of Σ|bin value| in the window."""
        a = np.abs(self.image)
        if not self.peak > 0:
            return 0, 0.0
        m = (a > 0) & (a < self.peak * 10 ** -FLOOR_DECADES)
        return int(m.sum()), float(a[m].sum() / a.sum())


def weighted_median(values, weights) -> float:
    v = np.asarray(values, dtype=np.float64)
    order = np.argsort(v, kind="stable")
    cum = np.cumsum(np.clip(np.asarray(weights, dtype=np.float64)[order], 0.0, None))
    return float(v[order][min(int(np.searchsorted(cum, 0.5 * cum[-1])), v.size - 1)])


@dataclass
class Window:
    """The drawn transverse window, and the one calosrv's per-axis rule gives (they differ only when it is cut)."""

    axis: str
    centre: float
    half: float
    rule_centre: float
    rule_half: float

    @property
    def cut(self) -> bool:
        return self.half < self.rule_half


def _coordinate(sh: Shower, axis: str) -> np.ndarray:
    return sh.x if axis == "x" else sh.y


def rule_window(sh: Shower, axis: str) -> tuple[float, float]:
    """calosrv's per-axis event window of the shower's energy along ``axis``: (centre, half-width)."""
    return window(_coordinate(sh, axis), sh.energy, max(FOOTPRINT_MM.values()))


def z_extent(sh: Shower, front: np.ndarray, pitch: float) -> float:
    """The Z axis end: one pitch past the shower's last populated layer, and long enough for its wider transverse
    window at MAX_MAP_RATIO, but never past the detector; snapped up to 20 mm. One end for both projections."""
    det = math.ceil((front[-1] + pitch) / Z_SNAP_MM) * Z_SNAP_MM
    last = float(front[int(np.flatnonzero(sh.e_layer > 0).max())] + pitch)
    widest = max(rule_window(sh, a)[1] for a in ("x", "y"))
    return float(min(det, math.ceil(max(last + pitch, 2 * widest / MAX_MAP_RATIO) / Z_SNAP_MM - 1e-9) * Z_SNAP_MM))


def map_window(sh: Shower, axis: str, z_end: float) -> Window:
    """calosrv's window, cut to MAX_MAP_RATIO × the Z span (snapped inward to 20 mm, never below ±150 mm) only where
    even the detector's depth cannot hold it; a cut window is centred on the shower's energy-weighted median."""
    rc, rh = rule_window(sh, axis)
    limit = MAX_MAP_RATIO * z_end / 2.0
    if rh <= limit + 1e-9 or rh <= WINDOW_MIN_HALF_MM:
        return Window(axis, rc, rh, rc, rh)
    half = max(WINDOW_MIN_HALF_MM, math.floor(limit / WINDOW_SNAP_MM + 1e-9) * WINDOW_SNAP_MM)
    centre = round(weighted_median(_coordinate(sh, axis), sh.energy) / WINDOW_SNAP_MM) * WINDOW_SNAP_MM
    return Window(axis, float(centre), float(half), rc, rh)


def project(sh: Shower, win: Window, values) -> Projection:
    n = int(round(2 * win.half / DISPLAY_BIN_MM))
    args = (_coordinate(sh, win.axis), FOOTPRINT_MM[win.axis], sh.layer)
    lo = win.centre - win.half
    img = splat(*args, values, lo, DISPLAY_BIN_MM, n, sh.n_layers)
    tot = float(np.abs(values).sum())
    kept = float(splat(*args, np.abs(values), lo, DISPLAY_BIN_MM, n, sh.n_layers).sum())
    return Projection(win.axis, win.centre, win.half, img, max(0.0, 1.0 - kept / tot) if tot > 0 else 0.0)


# ------------------------------------------------------------------------------------------------- drawing --

def _depth(A: dict) -> tuple[np.ndarray, float]:
    """Each layer's front face (Z, mm) and the pitch."""
    return np.asarray(A["layer_front_mm"], dtype=np.float64), float(A["layer_pitch_mm"])


def _figure():
    """Two map columns over two profile rows, and a colour-bar column beside the maps."""
    style.apply()
    fig = plt.figure(figsize=(style.FULL[0], 6.0), layout="constrained")
    gs = fig.add_gridspec(2, 3, width_ratios=[1.0, 1.0, 0.035], height_ratios=[1.6, PROFILE_H_IN])
    m0 = fig.add_subplot(gs[0, 0])
    maps = [m0, fig.add_subplot(gs[0, 1], sharex=m0)]
    profs = [fig.add_subplot(gs[1, 0], sharex=m0), fig.add_subplot(gs[1, 1], sharex=m0)]
    return fig, gs, maps, profs, fig.add_subplot(gs[0, 2])


def _draw_map(ax, proj: Projection, rgba: np.ndarray, front: np.ndarray, pitch: float, z_end: float,
              band: Band) -> None:
    # The image's extent sets the transverse data limits and leaves them free: 1:1 with Z shared needs them to give
    # way (the figure's map row is then sized so they only ever grow, never cut the window).
    ax.imshow(np.transpose(rgba, (1, 0, 2)), origin="lower", interpolation="nearest", aspect="auto",
              extent=(front[0], front[-1] + pitch, proj.lo, proj.hi), zorder=1)
    ax.grid(False)
    ax.set_xlim(0.0, z_end)
    ax.set_aspect("equal", adjustable="datalim")
    ax.set_ylabel(f"{proj.axis.upper()} [mm]")
    ax.tick_params(labelbottom=False)
    if band.layers.size:
        for zf in (band.z_lo, band.z_hi):
            ax.axvline(zf, zorder=3, **BAND_FACE_STYLE)


def _colourbar_frame(cax, label: str) -> None:
    cax.set_xticks([])
    cax.yaxis.tick_right()
    cax.yaxis.set_label_position("right")
    cax.set_ylabel(label)
    cax.grid(False)
    for s in cax.spines.values():
        s.set_edgecolor(style.SPINE)


def _energy_colourbar(cax, peak: float) -> None:
    """The light field ramp on a log axis from the floor to the peak, with the map's own alphas."""
    lo = peak * 10 ** -FLOOR_DECADES
    edges = np.logspace(math.log10(lo), math.log10(peak), 257)
    rgba = energy_rgba(np.sqrt(edges[:-1] * edges[1:]), peak)
    cax.pcolormesh([0.0, 1.0], edges, rgba[:, None, :], shading="flat")
    cax.set_yscale("log")
    cax.set_ylim(lo, peak)
    _colourbar_frame(cax, "GeV per bin")


# ±10⁻³, the floor, is left unlabelled: its two labels would touch across the narrow gap about 0.
_SIGNED_TICKS = (-1.0, -1e-1, -1e-2, 1e-2, 1e-1, 1.0)
_SIGNED_LABELS = (f"{style.MINUS}1", f"{style.MINUS}10⁻¹", f"{style.MINUS}10⁻²", "10⁻²", "10⁻¹", "1")


def _signed_colourbar(cax) -> None:
    """Relative to each map's peak |φ|: −1 … −10⁻³ orange, 10⁻³ … 1 purple, one symmetric log axis; the gap about 0
    is not drawn."""
    lo = 10 ** -FLOOR_DECADES
    pos = np.logspace(math.log10(lo), 0.0, 129)
    edges = np.r_[-pos[::-1], pos]
    mid = 0.5 * (edges[:-1] + edges[1:])          # the cell spanning (−10⁻³, 10⁻³) has mid 0: transparent
    cax.pcolormesh([0.0, 1.0], edges, signed_rgba(mid, 1.0)[:, None, :], shading="flat")
    cax.set_yscale("symlog", linthresh=lo, linscale=0.25)
    cax.set_ylim(-1.0, 1.0)
    cax.yaxis.set_major_locator(mticker.FixedLocator(_SIGNED_TICKS))
    cax.yaxis.set_major_formatter(mticker.FixedFormatter(_SIGNED_LABELS))
    cax.yaxis.set_minor_locator(mticker.NullLocator())
    _colourbar_frame(cax, "φ ÷ peak |φ|")


def _profile_axes(ax, band: Band, top: float, text: str) -> None:
    """The band's wash and faces, the axes, and the band's shares as a right-aligned title above the plot, where no
    mark can sit under it. A band that holds no whole layer (the end of a shower whose last layer holds half its energy
    or more) draws nothing, and the title says so."""
    if band.layers.size:
        ax.axvspan(band.z_lo, band.z_hi, color=BAND_WASH, lw=0, zorder=0)
        for zf in (band.z_lo, band.z_hi):
            ax.axvline(zf, zorder=1, **BAND_FACE_STYLE)
    ax.set_ylim(0.0, top)
    ax.set_ylabel("share per layer (%)")
    ax.set_xlabel(Z_AXIS_LABEL)
    ax.set_title(text, loc="right", fontsize=style.TICK_PT, color=style.INK)


def _band_title(band: Band, shares: str) -> str:
    """A profile's title: the band's shares, or that no layer lies in it."""
    if band.layers.size == 0:
        return f"{band.name}: holds no whole layer"
    return f"{band.name}: {shares}"


def _share_text(v: float) -> str:
    """A share for a caption: one decimal from 1%, two significant digits below."""
    return f"{100 * v:.1f}%" if v >= 0.01 else f"{100 * v:.2g}%"


def _finish(fig, gs, maps, profs, ratio: float, sub_text: str) -> None:
    """Add the subtitle and size the map row so its 1:1 boxes show the whole window (``ratio`` = window height ÷ Z
    span), keeping the profile row's height. The subtitle is placed again after every resize."""
    sub = None
    for _ in range(6):
        if sub is not None:
            sub.remove()
            fig.get_layout_engine().set(rect=(0.0, 0.0, 1.0, 1.0))
        sub = style.subtitle(fig, sub_text)           # draws the figure
        W, H = fig.get_size_inches()
        pm, pp = maps[0].get_position(), profs[0].get_position()
        box_w, box_h, prof_h = pm.width * W, pm.height * H, pp.height * H
        want = box_w * ratio * MAP_SLACK
        if want <= box_h * (1 + 1e-6) and box_h <= want * 1.06:
            return
        gs.set_height_ratios([want, prof_h])
        fig.set_size_inches(W, H + want - box_h)
    LOG.warning("the maps' row did not settle; the window may be cut")


def _pct(v: float | None) -> str:
    """A share in a title; None (a map that is zero on every cell, whose share is undefined) says so."""
    return "none (zero map)" if v is None else f"{100 * v:.0f}%"


def _title(sh: Shower, species: str, axis: str, what: str) -> str:
    return (f"One {style.SPECIES_LABEL.get(species, species)} shower of {sh.p:.1f} GeV/c "
            f"(θ = {math.degrees(sh.theta):.1f}°), {axis.upper()}{style.MINUS}Z projection, absolute frame: {what}")


def _example_text(sh: Shower) -> str:
    return (f"event {sh.event}, shower {'AB'[sh.origin]}, p = {sh.p:.2f} GeV/c, θ = {math.degrees(sh.theta):.2f}°; "
            f"of the bin's {sh.n_candidates} seeded random examples, the one whose energy profile is closest to the "
            f"bin's mean profile (L1 distance {sh.distance:.3f})")


def _window_text(proj: Projection, win: Window) -> str:
    n_floor, share_floor = proj.below_floor()
    rule = ("calosrv's per-axis event window: the energy-weighted 0.1st–99.9th percentile of the cell centres, padded "
            "by one footprint, snapped outward to 20 mm, at least ± 150 mm")
    if win.cut:
        where = (f"Window {proj.axis} = {style.num(win.centre, 0)} ± {win.half:.0f} mm: {rule}, gives "
                 f"{style.num(win.rule_centre, 0)} ± {win.rule_half:.0f} mm, cut to ± {win.half:.0f} mm about the "
                 f"energy-weighted median so that the map fits a slide (its transverse span at most {MAX_MAP_RATIO:g} "
                 "of its Z span, the Z axis already at the detector's depth)")
    else:
        where = f"Window {proj.axis} = {style.num(win.centre, 0)} ± {win.half:.0f} mm ({rule})"
    return (f"{where}; {100 * proj.outside:.2f}% of Σ|value| lies beyond it. Each cell spread over its "
            f"{FOOTPRINT_MM[proj.axis]:g} mm footprint onto {DISPLAY_BIN_MM:.0f} mm bins by area overlap, one bin per "
            f"layer. {n_floor} bins under 10⁻³ of the peak |value| are not drawn ({100 * share_floor:.3f}% of the "
            "window's Σ|bin value|).")


def _bands_text(bands: dict[str, Band]) -> str:
    return "; ".join(f"{b.name} Z = {b.z_lo:.0f}–{b.z_hi:.0f} mm, {_pct(b.energy_share)} of the energy"
                     for b in bands.values() if b.layers.size)


def _band_handle(label: str) -> Patch:
    """The band in a legend: its wash, bounded by its dashed faces."""
    return Patch(facecolor=BAND_WASH, edgecolor=BAND_FACE_STYLE["color"], linestyle=BAND_FACE_STYLE["linestyle"],
                 linewidth=BAND_FACE_STYLE["linewidth"], label=label)


@dataclass
class Layout:
    """What both versions of one projection share: the depth, the Z axis end, the window and the bands."""

    front: np.ndarray
    pitch: float
    z_end: float
    win: Window
    bands: dict

    @property
    def edges(self) -> np.ndarray:
        return np.r_[self.front, self.front[-1] + self.pitch]


def layout(sp, sh: Shower, axis: str) -> Layout:
    front, pitch = _depth(sp.attention)
    z_end = z_extent(sh, front, pitch)
    return Layout(front, pitch, z_end, map_window(sh, axis, z_end), bands_of(sh.e_layer, front, pitch))


def _cut_text(win: Window) -> str:
    return f" (cut to ±{win.half:.0f} mm in {win.axis.upper()})" if win.cut else ""


def make_truth(sp, sh: Shower, axis: str, out_dir: Path, nb) -> list[Path]:
    lay = layout(sp, sh, axis)
    e_layer = sh.e_layer
    proj = project(sh, lay.win, sh.energy)
    rgba = energy_rgba(proj.image, proj.peak)
    fig, gs, maps, profs, cax = _figure()
    share = 100.0 * e_layer / e_layer.sum()
    top = style.nice_top(1.1 * share.max())
    for k, (net, band_name) in enumerate(COLUMNS):
        band = lay.bands[band_name]
        _draw_map(maps[k], proj, rgba, lay.front, lay.pitch, lay.z_end, band)
        maps[k].set_title(f"({'ab'[k]}) {QUANTITY[net]}: the {band_name} of the shower")
        p = profs[k]
        in_band = np.zeros_like(share)
        in_band[band.layers] = share[band.layers]
        p.stairs(share, lay.edges, fill=True, color=ENERGY_FILL, zorder=2)
        p.stairs(in_band, lay.edges, fill=True, color=BAND_FILL, zorder=2)
        p.stairs(share, lay.edges, color=ENERGY_EDGE, linewidth=1.0, zorder=3)
        _profile_axes(p, band, top, _band_title(band, f"{_pct(band.energy_share)} of the energy"))
    maps[1].set_ylabel("")
    _energy_colourbar(cax, proj.peak)
    handles = [Patch(facecolor=ENERGY_FILL, edgecolor=ENERGY_EDGE, label="energy share per layer"),
               Patch(facecolor=BAND_FILL, edgecolor=ENERGY_EDGE, label="the same, in the band"),
               _band_handle("the band: whole layers, from the true energy")]
    style.legend_below(fig, handles, [h.get_label() for h in handles])
    style.suptitle(fig, _title(sh, sp.name, axis, "its true energy"))
    other = "Y" if axis == "x" else "X"
    _finish(fig, gs, maps, profs, 2 * lay.win.half / lay.z_end,
            f"Energy summed over {other} in {DISPLAY_BIN_MM:.0f} mm × {lay.pitch:g} mm bins, log scale from 10⁻³ of the "
            f"peak; {_share_text(proj.outside)} of it lies beyond the window{_cut_text(lay.win)}.")
    stem = f"f8_truth_{axis}z_{sp.name}"
    nb.add(SLIDE, f"{stem}.outside", f"{stem}: energy beyond the map's window", proj.outside, unit="%", scale=100.0,
           n=1, definition=f"True energy, {axis.upper()}{style.MINUS}Z projection of one shower ({_example_text(sh)}). "
                           f"{_window_text(proj, lay.win)} Z axis 0–{lay.z_end:.0f} mm. Bands (whole layers): "
                           f"{_bands_text(lay.bands)}.",
           window_centre_mm=lay.win.centre, window_half_mm=lay.win.half, window_cut=lay.win.cut,
           rule_window_centre_mm=lay.win.rule_centre, rule_window_half_mm=lay.win.rule_half, z_end_mm=lay.z_end)
    return style.save(fig, out_dir, stem)


def attention_shares(sh: Shower, net: str) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    """The shower's per-layer shares (%) of the network's Shap-CAM φ⁺ and φ⁻ (each of Σ|φ|) and of its Grad-CAM.

    A map that is zero on every cell has no shares: None, never drawn as 0. Grad-CAM, rectified, can be; the extractor
    leaves such a shower out of that measure's enrichment in the same way.
    """
    phi = np.asarray(sh.maps[f"{net}_shapcam__{READOUT}"], dtype=np.float64)
    grad = np.asarray(sh.maps[f"{net}_gradcam__{READOUT}"], dtype=np.float64)
    pos, neg, g = sh.per_layer(np.maximum(phi, 0.0)), sh.per_layer(np.maximum(-phi, 0.0)), sh.per_layer(grad)
    absum, gsum = pos.sum() + neg.sum(), g.sum()
    shap = (100.0 * pos / absum, 100.0 * neg / absum) if absum > 0 else (None, None)
    return shap + (100.0 * g / gsum if gsum > 0 else None,)


def make_attention(sp, sh: Shower, axis: str, out_dir: Path, nb) -> list[Path]:
    lay = layout(sp, sh, axis)
    e_layer = sh.e_layer
    fig, gs, maps, profs, cax = _figure()
    e_share = 100.0 * e_layer / e_layer.sum()
    stem = f"f8_attention_{axis}z_{sp.name}"
    curves = [attention_shares(sh, net) for net, _ in COLUMNS]
    top = style.nice_top(1.1 * max([float(e_share.max())] + [float(np.max(c_)) for cs in curves for c_ in cs
                                                             if c_ is not None]))
    for k, (net, band_name) in enumerate(COLUMNS):
        band = lay.bands[band_name]
        phi = np.asarray(sh.maps[f"{net}_shapcam__{READOUT}"], dtype=np.float64)
        proj = project(sh, lay.win, phi)
        _draw_map(maps[k], proj, signed_rgba(proj.image, proj.peak), lay.front, lay.pitch, lay.z_end, band)
        maps[k].set_title(f"({'ab'[k]}) {NETWORK_LABEL[net].capitalize()}: the {band_name}")
        sh_pos, sh_neg, sh_g = curves[k]
        p = profs[k]
        p.stairs(e_share, lay.edges, fill=True, color=ENERGY_FILL, zorder=2)
        p.stairs(e_share, lay.edges, color=ENERGY_EDGE, linewidth=1.0, zorder=3)
        if sh_pos is not None:
            p.stairs(sh_pos, lay.edges, color=POS_COLOUR, linewidth=1.6, zorder=4)
            p.stairs(sh_neg, lay.edges, color=NEG_COLOUR, linewidth=1.6, zorder=4)
        if sh_g is not None:
            p.stairs(sh_g, lay.edges, zorder=5, **GRAD_STYLE)
        a_band = None if sh_pos is None else float(sh_pos[band.layers].sum() + sh_neg[band.layers].sum()) / 100.0
        g_band = None if sh_g is None else float(sh_g[band.layers].sum()) / 100.0
        _profile_axes(p, band, top, _band_title(band, f"energy {_pct(band.energy_share)}, |φ| {_pct(a_band)}, "
                                                      f"Grad-CAM {_pct(g_band)}"))
        outside_label = f"{stem}: {NETWORK_LABEL[net]} Σ|φ| beyond the map's window"
        if sh_pos is None:
            nb.unavailable(SLIDE, f"{stem}.{net}.outside", outside_label,
                           f"the 60-layer {NETWORK_LABEL[net]}'s Shap-CAM is zero on every cell of the shower")
        else:
            nb.add(SLIDE, f"{stem}.{net}.outside", outside_label, proj.outside, unit="%", scale=100.0, n=1,
                   definition=f"Shap-CAM of the 60-layer {NETWORK_LABEL[net]}, {axis.upper()}{style.MINUS}Z "
                              f"projection of one shower ({_example_text(sh)}), summed over the other transverse axis "
                              f"and divided by the map's peak |φ|. {_window_text(proj, lay.win)} Z axis "
                              f"0–{lay.z_end:.0f} mm.",
                   window_centre_mm=lay.win.centre, window_half_mm=lay.win.half, window_cut=lay.win.cut)
        if axis == "x" and (band.layers.size == 0 or a_band is None):
            nb.unavailable(SLIDE, f"f8.example.{sp.name}.{net}.{band_name}",
                           f"{sp.name} example shower: share of the {NETWORK_LABEL[net]}'s Σ|φ| in its {band_name}",
                           f"no layer of the shower ({_example_text(sh)}) has its energy midpoint in "
                           f"{BAND_TEXT[band_name]}" if band.layers.size == 0 else
                           f"the 60-layer {NETWORK_LABEL[net]}'s Shap-CAM is zero on every cell of the shower "
                           f"({_example_text(sh)})")
        elif axis == "x":                           # the shares do not depend on the projection: recorded once
            nb.add(SLIDE, f"f8.example.{sp.name}.{net}.{band_name}",
                   f"{sp.name} example shower: share of the {NETWORK_LABEL[net]}'s Σ|φ| in its {band_name}", a_band,
                   unit="%", scale=100.0, n=1,
                   definition=f"One shower ({_example_text(sh)}). Its {band_name} band (whole layers by energy "
                              f"midpoint, {BAND_TEXT[band_name]}) holds {_pct(band.energy_share)} of its energy, "
                              f"{_pct(a_band)} of the 60-layer {NETWORK_LABEL[net]}'s Shap-CAM Σ|φ| and "
                              + (f"{_pct(g_band)} of its Grad-CAM" if g_band is not None else
                                 "none of its Grad-CAM, which is zero on every cell") +
                              f". One shower: no interval. Bands: {_bands_text(lay.bands)}.",
                   energy_share=band.energy_share, grad_share=g_band)
    maps[1].set_ylabel("")
    _signed_colourbar(cax)
    handles = [Patch(facecolor=ENERGY_FILL, edgecolor=ENERGY_EDGE, label="energy share (truth)"),
               Line2D([], [], color=POS_COLOUR, linewidth=1.6, label="φ⁺ share of Σ|φ|"),
               Line2D([], [], color=NEG_COLOUR, linewidth=1.6, label="φ⁻ share of Σ|φ|"),
               Line2D([], [], label="Grad-CAM share", **GRAD_STYLE),
               _band_handle("the band (truth)")]
    style.legend_below(fig, handles, [h.get_label() for h in handles])
    style.suptitle(fig, _title(sh, sp.name, axis, "where the networks look"))
    other = "Y" if axis == "x" else "X"
    _finish(fig, gs, maps, profs, 2 * lay.win.half / lay.z_end,
            f"60-layer networks' Shap-CAM summed over {other}, ÷ each map's peak |φ|: purple φ > 0, orange φ < 0"
            f"{'; window cut to ±%.0f mm in %s' % (lay.win.half, axis.upper()) if lay.win.cut else ''}.")
    return style.save(fig, out_dir, stem)


# ------------------------------------------------------------------------------------------- enrichment --

def _sums(A: dict, net: str, meas: str, band: str, bins, readout: str = READOUT):
    """Per shower group: Σ attention share in the band, Σ energy share of the same layers, and the showers."""
    j = BAND_INDEX[band]
    sl = np.atleast_1d(np.asarray(bins, dtype=np.int64))
    a = np.asarray(A[f"g_a_band__{net}__{meas}__{readout}"], dtype=np.float64)[sl, :, j].sum(axis=0)
    e = np.asarray(A[f"g_e_band_def__{net}__{meas}__{readout}"], dtype=np.float64)[sl, :, j].sum(axis=0)
    n = np.asarray(A[f"g_a_n__{net}__{meas}__{readout}"], dtype=np.int64)[sl].sum(axis=0)
    return a, e, n


def _jk_method(G: int, what: str) -> str:
    return (f"{what} over the showers, each once; delete-one-group jackknife over {G} groups of showers, Student-t 95% "
            f"interval (ν = {G - 1})")


def enrichment(A: dict, net: str, meas: str, band: str, bins, readout: str = READOUT) -> stats.Estimate:
    """⟨attention share in the band⟩ ÷ ⟨energy share of the same layers⟩ over the bins' showers, jackknifed."""
    a, e, n = _sums(A, net, meas, band, bins, readout)
    N = int(n.sum())
    method = _jk_method(a.size, "ratio of the means")
    if N == 0 or not e.sum() > 0:
        return stats.Estimate(None, n=N, method=method)
    with np.errstate(invalid="ignore", divide="ignore"):
        loo = np.where(e.sum() - e > 0, (a.sum() - a) / (e.sum() - e), np.nan)
    return stats.jackknife(float(a.sum() / e.sum()), loo, N, method=method)


def share_mean(A: dict, net: str, meas: str, band: str, bins, which: str, readout: str = READOUT) -> stats.Estimate:
    """The mean share in the band over the bins' showers: of the attention (``which='a'``) or of the energy ('e')."""
    a, e, n = _sums(A, net, meas, band, bins, readout)
    v = a if which == "a" else e
    N = int(n.sum())
    method = _jk_method(v.size, "mean")
    if N == 0:
        return stats.Estimate(None, n=0, method=method)
    with np.errstate(invalid="ignore", divide="ignore"):
        loo = np.where(N - n > 0, (v.sum() - v) / (N - n), np.nan)
    return stats.jackknife(float(v.sum() / N), loo, N, method=method)


def bin_positions(A: dict) -> np.ndarray:
    """x = 1/⟨1/√p⟩² of each bin (the dashboard's rule); NaN for an empty bin."""
    n = A["g_n"].sum(axis=1).astype(np.float64)
    s = A["g_inv_sqrt_p"].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(s > 0, (n / s) ** 2, np.nan)


def _values(n: int) -> str:
    return f"{n} value" if n == 1 else f"{n} values"


def _est_text(e: stats.Estimate) -> str:
    if e.value is None:
        return "–"
    return f"{100 * e.value:.1f}%" + (f" [{100 * e.lo:.1f}, {100 * e.hi:.1f}]%" if e.lo is not None else "")


def make_bands(sp, out_dir: Path, nb) -> list[Path]:
    A = sp.attention
    xs = bin_positions(A)
    edges = np.asarray(A["p_bin_edges_gev"], dtype=np.float64)
    fig, axes = style.new_figure(style.FULL, 1, 2, sharey=True)
    series = [(net, meas) for net in ("energy", "angle") for meas in MEASURE_STYLE]
    drawn: list[stats.Estimate] = []
    weak = no_interval = 0
    for k, (ax, band) in enumerate(zip(axes, ("middle", "end"))):
        style.training_edge(ax)
        ax.axhline(1.0, color=style.INK2, linewidth=1.0, zorder=1)
        for i, (net, meas) in enumerate(series):
            colour, marker = NETWORK_STYLE[net]
            _, ls, filled = MEASURE_STYLE[meas]
            px, py, lo, hi = [], [], [], []
            for b in range(xs.size):
                est = enrichment(A, net, meas, band, b)
                if est.value is None:
                    continue
                if not est.drawable:
                    weak += 1
                    continue
                if est.lo is None:              # N ≥ 20, but a group held all of the band's energy: no jackknife
                    no_interval += 1
                    continue
                px.append(xs[b] + style.dodge(i, len(series)))
                py.append(est.value)
                lo.append(est.value - est.lo)
                hi.append(est.hi - est.value)
                drawn.append(est)
            if px:
                ax.errorbar(px, py, yerr=[lo, hi], color=colour, marker=marker, linestyle=ls, linewidth=1.3,
                            markersize=6.5, markerfacecolor=colour if filled else style.FACE, markeredgecolor=colour,
                            capsize=3.0, zorder=3)
        ax.set_title(f"({'ab'[k]}) The {band}: {BAND_TEXT[band]}")
        ax.set_xlabel("p [GeV/c]")
        ax.set_xlim(0.0, float(edges[-1]))
    axes[0].set_ylabel("attention share ÷ energy share")
    axes[0].set_ylim(0.0, style.nice_top(1.05 * max([1.0] + [e.hi for e in drawn])))
    handles = []
    for net in ("energy", "angle"):
        colour, marker = NETWORK_STYLE[net]
        for meas, (label, ls, filled) in MEASURE_STYLE.items():
            handles.append(Line2D([], [], color=colour, marker=marker, linestyle=ls, linewidth=1.3,
                                  markerfacecolor=colour if filled else style.FACE, markeredgecolor=colour,
                                  label=f"{NETWORK_LABEL[net]}, {label}"))
    handles.append(Line2D([], [], color=style.INK2, linewidth=1.0, label="1: the attention follows the energy"))
    handles.append(Patch(facecolor=style.WASH, edgecolor="none", label="training-range edge"))
    style.legend_below(fig, handles, [h.get_label() for h in handles], ncol=3)
    style.suptitle(fig, f"Where the 60-layer networks look along depth: "
                        f"{style.SPECIES_LABEL.get(sp.name, sp.name)}s, every shower once")
    style.subtitle(fig, f"Per 10-GeV/c bin: ⟨attention share in the band⟩ ÷ ⟨energy share there⟩, 95% intervals; "
                        f"{int(A['g_n'].sum()):,} showers"
                        + (f"; {_values(weak)} with N < 20 not drawn" if weak else "")
                        + (f"; {_values(no_interval)} whose interval is undefined (one group of showers holds all "
                           "the band's energy) not drawn" if no_interval else "") + ".")
    paths = style.save(fig, out_dir, f"f8_bands_{sp.name}")
    _record_bands(nb, sp, A, xs, edges)
    return paths


def _record_enrichment(nb, sp, A: dict, net: str, meas: str, band: str, bins, readout: str, key: str,
                       what: str, **extra) -> None:
    est = enrichment(A, net, meas, band, bins, readout)
    ea = share_mean(A, net, meas, band, bins, "a", readout)
    ee = share_mean(A, net, meas, band, bins, "e", readout)
    ro = {"60": "60-layer", "hw1": "hw#1", "epic7": "ePIC 7"}.get(readout, readout)
    unit = "layers" if readout == "60" else "channels"
    nb.add(SLIDE, key, f"{sp.name} {what}: {NETWORK_LABEL[net]} ({ro}) {MEASURE_STYLE[meas][0]} in the {band}", est,
           definition=f"⟨share of the {ro} {NETWORK_LABEL[net]}'s {MEASURE_STYLE[meas][0]} in each shower's {band} "
                      f"band ({BAND_TEXT[band]}, whole {unit} by energy midpoint)⟩ ÷ ⟨share of its energy in the same "
                      f"{unit}⟩; 1: the attention follows the energy. Attention share {_est_text(ea)}, energy share "
                      f"{_est_text(ee)}.",
           attention_share=ea.as_dict(), energy_share=ee.as_dict(), readout=readout, **extra)


def _record_bands(nb, sp, A: dict, xs: np.ndarray, edges: np.ndarray) -> None:
    zq = [float(q) for q in np.asarray(A["depth_quantile_probs"], dtype=np.float64)]
    for b in range(xs.size):
        n = int(A["g_n"][b].sum())
        if n == 0:
            continue
        lo, hi = float(edges[b]), float(edges[b + 1])
        what = f"{lo:.0f}–{hi:.0f} GeV/c"
        for net in ("energy", "angle"):
            for band in ("middle", "end"):
                for meas in MEASURE_STYLE:
                    _record_enrichment(nb, sp, A, net, meas, band, b, READOUT,
                                       f"f8.enrichment.{sp.name}.{net}.{meas}.{band}.{lo:.0f}", what, p_lo=lo,
                                       p_hi=hi, x_gev=float(xs[b]))
        s, sq = A["g_zq_sum"][b].sum(axis=0), A["g_zq_sq"][b].sum(axis=0)
        mean = s / n
        sd = np.sqrt(np.maximum(sq / n - mean ** 2, 0.0) * n / max(n - 1, 1))
        nb.add(SLIDE, f"f8.depth.{sp.name}.{lo:.0f}", f"{sp.name} {what}: depth holding half the energy",
               float(mean[zq.index(0.5)]) if 0.5 in zq else None, unit=" mm", n=n,
               definition="Mean over the bin's showers of the depth Z = z − 3649 mm at which the shower's cumulative "
                          "energy reaches q (linear inside the layer): " +
                          "; ".join(f"q = {q:.2f}: {m:.0f} mm (SD {d:.0f} mm)" for q, m, d in zip(zq, mean, sd)) +
                          ". The SD is the spread of the showers, not the mean's uncertainty.",
               quantiles=zq, mean_mm=[float(v) for v in mean], sd_mm=[float(v) for v in sd])
    pooled = f"{edges[POOLED_BINS[0]]:.0f}–{edges[POOLED_BINS[-1] + 1]:.0f} GeV/c"
    for readout in READOUTS:
        for net in ("energy", "angle", "segmentation"):
            if f"g_a_band__{net}__abs_shap__{readout}" not in A:
                continue
            for band in ("middle", "end"):
                for meas in MEASURE_STYLE:
                    _record_enrichment(nb, sp, A, net, meas, band, POOLED_BINS, readout,
                                       f"f8.enrichment.{sp.name}.{readout}.{net}.{meas}.{band}.pooled", pooled)


# --------------------------------------------------------------------------------------------------- make --

def choose_shower(A: dict, bin_gev: float = DEFAULT_BIN_GEV) -> Shower | None:
    """The example shower of the bin holding ``bin_gev`` (:func:`pick_shower`), else of the nearest bin with one."""
    b = bin_of(A, bin_gev)
    order = sorted(range(A["g_n"].shape[0]), key=lambda x: (abs(x - b), x))
    return next((s for s in (pick_shower(A, bb) for bb in order) if s is not None), None)


def make(sp, out_dir, nb, *, bin_gev: float = DEFAULT_BIN_GEV) -> list[Path]:
    out_dir = Path(out_dir)
    A = sp.attention
    need = [k for k in ("g_n", "g_e_layer", "layer_front_mm", "g_a_band__energy__abs_shap__60") if k not in A]
    if need:
        raise ValueError(f"{sp.name}: attention.npz lacks F8's arrays ({', '.join(need)}); run this version of "
                         "extract.py")
    paths = make_bands(sp, out_dir, nb)
    sh = choose_shower(A, bin_gev)
    if sh is None:
        LOG.warning("%s: no example shower; the maps are not drawn", sp.name)
        nb.unavailable(SLIDE, f"f8.example.{sp.name}", f"{sp.name} example shower",
                       "the aggregates hold no example shower (extract.py --examples 0?)")
        return paths
    if sh.bin != bin_of(A, bin_gev):
        LOG.warning("%s: no example in the %g GeV/c bin; the nearest bin with one is drawn", sp.name, bin_gev)
    for axis in ("x", "y"):
        paths += make_truth(sp, sh, axis, out_dir, nb)
        paths += make_attention(sp, sh, axis, out_dir, nb)
    return paths
