"""The deck's figure style and the readouts' identity (plan §4).

**Style.** Tamás's ``v3_figures.py``: DejaVu Sans; ink ``#0b0b0b``, secondary ink ``#52514e``, grid ``#ecebe6`` on y
only, face ``#fcfcfb``, spines ``#c3c2b7``; titles at the left; constrained layout; the legend outside at the bottom,
with no frame. Type is scaled up from his report sizes for projection: ticks 11 pt, labels and legend 12 pt, titles
13 pt (:data:`MIN_PT` is the smallest any text may be).

**Identity.** Every figure draws a readout in one colour and marker:

================  =====================  ============  ==========================================================
series            colour                 marker        why
================  =====================  ============  ==========================================================
60 layers         ``#2a78d6`` blue       circle        Tamás's (4.4:1 on white)
hw#1              ``#d95f02`` orange     square        ColorBrewer Dark2 (3.8:1)
ePIC 7            ``#1b9e77`` green      diamond       Dark2 (3.4:1)
energy sum ÷ SF   ``#3d3d3d`` dark grey  dot, dashed   the sum's physics calibration (10.6:1), :data:`SF_STYLE`
================  =====================  ============  ==========================================================

The networks' series are labelled with their method, "network, 60 layers" (:func:`network_label`), and the sum says
"(no ML)" (Novitzky's question of 2026-12-12: which curves are networks). Tamás's calibrated sum (:data:`SUM_STYLE`)
is in the numbers only: no figure draws it since Martin's decision of 2026-12-13.

Tamás's grey ``#a3a29b`` (2.5:1) and green ``#1baf7a`` (2.8:1) are below CLAUDE.md's 3:1 and are replaced. The
reference curves (:data:`LITERATURE`) are ink, dotted, with no markers, and labelled at their right end
(:func:`draw_literature`): the dashboard's print colours for its π± and e± curves sit 8.8 (brown against hw#1,
protanopia) and 12.2 (purple against 60 layers, deuteranopia) CIEDE2000 from a neighbour. The figures' closest pair is
ink against the sampling-fraction sum's dark grey (14.9, dotted against dashed); among the series it is hw#1 against
ePIC 7 under protanopia (18.8, told apart by marker), and ink is at least 41.1 from every readout.
``tests/test_style.py`` measures the pairs again under normal vision, deuteranopia and protanopia
(``ai4eic/colour.py``).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.text  # noqa: E402,F401
import matplotlib.ticker  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

INK, INK2, GRID, FACE, SPINE = "#0b0b0b", "#52514e", "#ecebe6", "#fcfcfb", "#c3c2b7"
#: The light wash of the training-range edge and other reserved zones.
WASH = "#ecebe6"

TICK_PT, LABEL_PT, LEGEND_PT, TITLE_PT = 11, 12, 12, 13
#: No text below this (CLAUDE.md legibility; ``check_min_text`` enforces it).
MIN_PT = 11

#: Figure sizes (inches) for a 16:9 slide.
FULL = (12.5, 4.6)
HALF = (6.2, 4.6)
F6_SIZE = (12.5, 6.2)
F7_SIZE = (12.5, 4.2)
F7_GRID_SIZE = (12.5, 8.0)
#: F1: contained and leaking side by side, for slide 6's left half (its box is nearly square).
F1_SIZE = (6.2, 6.0)
DPI = 300
FORMATS = ("pdf", "svg", "png")

#: Markers of different series are dodged by this much along p (GeV/c); fits use the exact positions.
DODGE_GEV = 0.6

TRAINING_EDGE_LABEL = "training-range edge (not fitted)"
MINUS = "−"


@dataclass(frozen=True)
class SeriesStyle:
    key: str
    label: str
    colour: str
    marker: str | None
    linestyle: str

    def line_kw(self, **extra) -> dict:
        kw = {"color": self.colour, "linestyle": self.linestyle, "label": self.label}
        if self.marker:
            kw.update(marker=self.marker, markersize=6.5 if self.marker != "D" else 5.8,
                      markeredgecolor=self.colour, markerfacecolor=self.colour)
        kw.update(extra)
        return kw


READOUT_STYLE: dict[str, SeriesStyle] = {
    "60": SeriesStyle("60", "60 layers", "#2a78d6", "o", "-"),
    "hw1": SeriesStyle("hw1", "hw#1 (13 ch)", "#d95f02", "s", "-"),
    "epic7": SeriesStyle("epic7", "ePIC 7 ch", "#1b9e77", "D", "-"),
}
#: Tamás's calibrated energy sum (his ``evis`` rule, cross-fitted), as slide 6's right side and table use it: its
#: label names it in the numbers; no figure draws it (Martin, 2026-12-13).
SUM_STYLE = SeriesStyle("sum", "energy sum, Tamás's calibration (no ML)", "#666666", "o", "none")
#: The energy sum divided by the sampling fraction (``stats.SamplingFraction``): every figure's no-ML baseline.
SF_STYLE = SeriesStyle("sf", "energy sum ÷ sampling fraction (no ML)", "#3d3d3d", "o", "--")
#: F7's classical polar angle (``classical_theta``): the no-ML grey, told from the energy sum by its marker (the two
#: never share a panel).
LW_STYLE = SeriesStyle("lw", "log-weighted centroid θ (no ML)", "#3d3d3d", "v", "none")
NETWORK_PREFIX = "network, "


def network_label(readout: str) -> str:
    """A readout's network series as the deck labels it: "network, 60 layers"."""
    return NETWORK_PREFIX + READOUT_STYLE[readout].label


@dataclass(frozen=True)
class Literature:
    key: str
    label: str
    a: float        # stochastic term, fraction × √GeV
    b: float        # constant term, fraction
    equation: str   # as the source figure's legend prints it

    def sigma_over_e(self, e_gev):
        import numpy as np
        e = np.asarray(e_gev, dtype=float)
        return np.sqrt(self.a ** 2 / e + self.b ** 2)


#: The reference curves (the code keeps the name "literature" from the ECCE curves they replace). Transcribed from the
#: legend of Martin's figure "σ/E összehasonlítás részecskénként" (σ/E per particle; filled and solid: the first seed,
#: open and dashed: the second), its first seed's fits "π± S1: 38.9/√E ⊕ 6.0 %" and "e± S1: 21.4/√E ⊕ 4.2 %"; no
#: uncertainty reported. They replace the ECCE dual-readout curves 27.2/√E ⊕ 1.0 and 14.0/√E ⊕ 0.4 everywhere in the
#: deck (Martin, 2026-12-13).
LITERATURE: dict[str, Literature] = {
    "pi": Literature("pi", "π±", 0.389, 0.060, "σ/E = 38.9/√E ⊕ 6.0"),
    "e": Literature("e", "e±", 0.214, 0.042, "σ/E = 21.4/√E ⊕ 4.2"),
}
SPECIES_LITERATURE = {"proton": "pi", "pion": "pi", "electron": "e"}
#: A species with no curve of its own names the curve that stands in for it (Novitzky, 2026-12-12, slide 22).
LITERATURE_STAND_IN = {"proton": "hadron reference: π±\n(no proton curve given)"}


def literature_of(species: str) -> Literature:
    """The reference curve a species' figures are drawn against."""
    return LITERATURE[SPECIES_LITERATURE[species]]
LITERATURE_STYLE = SeriesStyle("literature", "literature", INK, None, ":")
SPECIES_LABEL = {"proton": "proton", "pion": "pion", "electron": "electron"}


def figure_colours(*, with_sum: bool = True, with_literature: bool = True) -> list[str]:
    """The colours that share a figure: the readouts, the sampling-fraction sum, the reference curves' ink."""
    cs = [s.colour for s in READOUT_STYLE.values()]
    if with_sum:
        cs.append(SF_STYLE.colour)
    if with_literature:
        cs.append(LITERATURE_STYLE.colour)
    return cs


# ------------------------------------------------------------------------------------------------- rcParams --

def rc() -> dict:
    return {
        "font.family": "DejaVu Sans",
        "font.size": LABEL_PT,
        "axes.titlesize": TITLE_PT,
        "axes.titlelocation": "left",
        "axes.titlecolor": INK,
        "axes.labelsize": LABEL_PT,
        "axes.labelcolor": INK2,
        "axes.edgecolor": SPINE,
        "axes.facecolor": FACE,
        "axes.grid": True,
        "axes.grid.axis": "y",
        "axes.axisbelow": True,
        "axes.unicode_minus": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "xtick.labelsize": TICK_PT,
        "ytick.labelsize": TICK_PT,
        "xtick.color": INK2,
        "ytick.color": INK2,
        "legend.fontsize": LEGEND_PT,
        "legend.frameon": False,
        "figure.titlesize": TITLE_PT,
        "figure.facecolor": FACE,
        "savefig.facecolor": FACE,
        "text.color": INK,
        "lines.linewidth": 1.7,
        "lines.markersize": 6.0,
        "errorbar.capsize": 3.0,
        "pdf.fonttype": 42,
        "svg.hashsalt": "ai4eic-2026",
        "path.simplify": False,
    }


def apply() -> None:
    matplotlib.rcParams.update(rc())


def new_figure(size=FULL, nrows: int = 1, ncols: int = 1, **kw):
    """A constrained-layout figure in the deck's style; ``axes`` as plt.subplots returns them."""
    apply()
    fig, axes = plt.subplots(nrows, ncols, figsize=size, layout="constrained", **kw)
    return fig, axes


def suptitle(fig, text: str) -> None:
    fig.suptitle(text, x=0.01, ha="left", fontsize=TITLE_PT, color=INK)


def subtitle(fig, text: str) -> matplotlib.text.Text:
    """A smaller INK2 line under the suptitle (set by :func:`suptitle` first); call it after every other artist.

    Constrained layout reserves room for the suptitle alone, so the line is placed under it and the layout's rect is
    lowered by the line, counting the suptitle's own reservation once (the engine keeps it under the rect's top).
    """
    sub = fig.text(0.01, 0.0, text, ha="left", va="top", fontsize=LEGEND_PT, color=INK2)
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    sup = fig._suptitle.get_window_extent(r)
    h = sub.get_window_extent(r).height
    line = h / (text.count("\n") + 1)          # the gaps scale with one line, whatever the line count
    fh = fig.bbox.height
    sub.set_y((sup.y0 - 0.35 * line) / fh)
    engine = fig.get_layout_engine()
    reserved = fig._suptitle.get_tightbbox(r).height + 2.0 * engine.get()["h_pad"] * fig.dpi
    axes_top = sup.y0 - 0.35 * line - h - 0.5 * line
    engine.set(rect=(0.0, 0.0, 1.0, min(1.0, (axes_top + reserved) / fh)))
    fig.canvas.draw()
    return sub


def legend_below(fig, handles: Sequence, labels: Sequence[str], ncol: int | None = None) -> None:
    fig.legend(handles, labels, loc="outside lower center", ncol=ncol or len(labels), frameon=False,
               fontsize=LEGEND_PT)


def training_edge(ax, lo: float = 70.0, hi: float = 80.0) -> None:
    """Shade the training range's edge (never fitted, never summarised)."""
    ax.axvspan(lo, hi, color=WASH, alpha=0.9, lw=0, zorder=0)


def training_edge_handle() -> Patch:
    return Patch(facecolor=WASH, edgecolor="none", label=TRAINING_EDGE_LABEL)


def literature_handle(lit: Literature, species: str | None = None) -> Line2D:
    """The curve's legend entry; a species drawn against another's curve says which one stands in."""
    stand_in = LITERATURE_STAND_IN.get(species or "")
    label = f"{lit.label} {lit.equation}" if stand_in is None else f"{stand_in}\n{lit.equation}"
    return Line2D([], [], color=INK, linestyle=":", linewidth=1.6, label=label)


def draw_literature(ax, lit: Literature, e_lo: float, e_hi: float, *, percent: bool = True, label_end: bool = True,
                    n: int = 200):
    """The curve, ink and dotted, over [e_lo, e_hi], labelled at its right end with species and equation.

    Returns the drawn (x, y), so the caller can mark where it leaves the top (:func:`mark_curve_clipped`).
    """
    import numpy as np
    e = np.linspace(e_lo, e_hi, n)
    y = lit.sigma_over_e(e) * (100.0 if percent else 1.0)
    ax.plot(e, y, color=INK, linestyle=":", linewidth=1.6, zorder=2)
    if label_end:
        ax.annotate(f"{lit.label}  {lit.equation}", (e[-1], y[-1]), xytext=(-4, 6), textcoords="offset points",
                    ha="right", va="bottom", fontsize=TICK_PT, color=INK)
    return e, y


def dodge(i: int, n: int) -> float:
    """The p offset of series i of n, centred on 0."""
    return (i - (n - 1) / 2.0) * DODGE_GEV


def num(v: float | None, nd: int = 2, unit: str = "") -> str:
    """A number for text, with U+2212 for its sign; an en dash for a missing one."""
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "–"
    if round(v, nd) == 0:
        v = 0.0                 # never "−0.0": a value that rounds to zero carries no sign
    s = f"{v:.{nd}f}".replace("-", MINUS)
    return f"{s}{unit}"


def d_label(lo: float, hi: float | None) -> str:
    """A separation class: "D 20–50 mm", "D ≥ 500 mm", "D < 100 mm" (from 0), "any D" (from 0, unbounded)."""
    if hi is None or not math.isfinite(hi):
        return "any D" if lo <= 0 else f"D ≥ {lo:g} mm"
    if lo <= 0:
        return f"D < {hi:g} mm"
    return f"D {lo:g}–{hi:g} mm"


TOP_MANTISSAS: tuple[float, ...] = (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0)


def nice_top(peak: float) -> float:
    """calosrv's ``performance_bins.nice_top``: the smallest m × 10^k (m in TOP_MANTISSAS) at or above ``peak``."""
    if not (peak > 0 and math.isfinite(peak)):
        return 1.0
    exponent = math.floor(math.log10(peak))
    for k in (exponent, exponent + 1):
        for m in TOP_MANTISSAS:
            top = round(m * 10.0 ** k, max(0, 1 - k))
            if top >= peak * (1 - 1e-12):
                return top
    return peak


def ratio_top(peak: float) -> float:
    """A ratio panel's top: ``nice_top`` of its largest drawn whisker, and always above 1, so the panel's y = 1 rule
    lies inside it rather than on its frame (1.2 when every whisker ends at or below 1)."""
    top = nice_top(max(peak, 1.0))
    return top if top > 1.0 else nice_top(1.0 + 1e-9)


def mark_clipped(ax, x: Iterable[float], top: float, colour: str) -> int:
    """A caret at the top edge for each point beyond the range (its true value goes to numbers.json)."""
    xs = list(x)
    if xs:
        ax.plot(xs, [top] * len(xs), linestyle="none", marker="^", markersize=7, color=colour, clip_on=False,
                zorder=5)
    return len(xs)


def curve_clipped(x, y, top: float) -> dict | None:
    """Where a drawn curve rises above ``top``: None when it stays inside, else where it meets the top edge and its
    true peak. ``edge_x`` holds the crossings, interpolated linearly between the curve's samples (the peak's x when
    the whole curve lies above)."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    over = np.isfinite(y) & (y > top * (1 + 1e-9))
    if not over.any():
        return None
    edges = []
    for i in np.flatnonzero(over[1:] != over[:-1]):
        y0, y1 = y[i], y[i + 1]
        if not (np.isfinite(y0) and np.isfinite(y1)):
            # beside an undefined sample: the crossing is the sample above the top
            edges.append(float(x[i + 1] if over[i + 1] else x[i]))
            continue
        f = (top - y0) / (y1 - y0) if y1 != y0 else 0.5
        edges.append(float(x[i] + f * (x[i + 1] - x[i])))
    k = int(np.nanargmax(np.where(np.isfinite(y), y, -np.inf)))
    if not edges:
        edges = [float(x[k])]
    return {"edge_x": edges, "peak": float(y[k]), "x_peak": float(x[k]), "x_over": [float(x[over][0]),
                                                                                    float(x[over][-1])]}


def mark_curve_clipped(ax, x, y, top: float, colour: str) -> dict | None:
    """A caret where a drawn curve leaves the top edge, as for a clipped point; returns :func:`curve_clipped`."""
    info = curve_clipped(x, y, top)
    if info is not None:
        mark_clipped(ax, info["edge_x"], top, colour)
    return info


# --------------------------------------------------------------------------------------------------- output --

LOG = logging.getLogger("ai4eic.style")

#: The layout problems of every figure :func:`save` wrote in this process, by stem: overlapping or clipped text.
#: Each is also logged as a warning, so a run on real data names any figure whose labels collide.
LAYOUT_REPORT: dict[str, list[str]] = {}

#: Two texts overlap when their boxes share more than this many points in both directions (1 px at 100 dpi).
OVERLAP_TOLERANCE_PT = 0.72

#: The resolutions the saved files are laid out at: matplotlib lays a PDF or an SVG out at 72 dpi and the PNG at
#: :data:`DPI`. :func:`save` checks the layout at each.
CHECK_DPIS = (72, DPI)


def _drawn_texts(fig) -> list[tuple[matplotlib.text.Text, str]]:
    """The texts a reader sees: figure and axes texts, labels, titles, legends, table cells, and the tick labels of
    ticks inside each axis' view interval (matplotlib keeps label objects for ticks it does not draw)."""
    out: list[tuple[matplotlib.text.Text, str]] = []
    seen: set[int] = set()

    def add(t, kind: str) -> None:
        # The suptitle is also one of fig.texts: each text counts once.
        if t is not None and id(t) not in seen and t.get_visible() and t.get_text().strip():
            seen.add(id(t))
            out.append((t, kind))

    for name in ("_suptitle", "_supxlabel", "_supylabel"):
        add(getattr(fig, name, None), "figure title")
    for t in fig.texts:
        add(t, "figure text")
    for leg in fig.legends:
        for t in leg.get_texts():
            add(t, "legend")
        add(leg.get_title(), "legend title")
    for ax in fig.axes:
        if not ax.get_visible():
            continue
        for t in (ax.title, getattr(ax, "_left_title", None), getattr(ax, "_right_title", None)):
            add(t, "title")
        for t in ax.texts:
            add(t, "text")
        leg = ax.get_legend()
        if leg is not None:
            for t in leg.get_texts():
                add(t, "legend")
        for tab in ax.tables:
            for cell in tab.get_celld().values():
                add(cell.get_text(), "table cell")
        if not ax.axison:
            continue
        add(ax.xaxis.label, "x label")
        add(ax.yaxis.label, "y label")
        for axis in (ax.xaxis, ax.yaxis):
            # Compared in the axis' own scale (log10 on a log axis), with a tolerance relative to the span: one
            # relative to the largest value let a log axis reaching 10¹⁰ count a 10⁻² tick as drawn.
            to_scale = axis.get_transform().transform
            with np.errstate(divide="ignore", invalid="ignore"):
                lo, hi = sorted(np.asarray(to_scale(np.asarray(axis.get_view_interval(), float))).ravel())
            eps = 1e-9 * max(hi - lo, np.finfo(float).tiny)
            for tick in axis.get_major_ticks()[:len(axis.get_majorticklocs())]:
                loc = tick.get_loc()
                if loc is None:
                    continue
                with np.errstate(divide="ignore", invalid="ignore"):
                    s = float(np.asarray(to_scale(np.asarray([loc], float))).ravel()[0])
                if not (np.isfinite(s) and lo - eps <= s <= hi + eps):
                    continue
                add(tick.label1, "tick")
                add(tick.label2, "tick")
    return out


def layout_problems(fig) -> list[str]:
    """Every pair of drawn texts whose boxes overlap, and every text that leaves the canvas.

    The figure is drawn twice first: constrained layout makes room for a new text only on the draw after it sees it,
    so one draw can report what the saved figure no longer has.
    """
    fig.canvas.draw()
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    boxes = [(t, kind, t.get_window_extent(r)) for t, kind in _drawn_texts(fig)]
    canvas = fig.bbox
    tol = OVERLAP_TOLERANCE_PT * fig.dpi / 72.0
    out = []
    for t, kind, b in boxes:
        if b.x0 < canvas.x0 - tol or b.y0 < canvas.y0 - tol or b.x1 > canvas.x1 + tol or b.y1 > canvas.y1 + tol:
            out.append(f"{kind} {t.get_text()!r} leaves the canvas")
    for i in range(len(boxes)):
        ti, ki, a = boxes[i]
        for j in range(i + 1, len(boxes)):
            tj, kj, b = boxes[j]
            if min(a.x1, b.x1) - max(a.x0, b.x0) > tol and min(a.y1, b.y1) - max(a.y0, b.y0) > tol:
                out.append(f"{ki} {ti.get_text()!r} overlaps {kj} {tj.get_text()!r}")
    return out


def layout_problems_at(fig, dpis: Sequence[float] = CHECK_DPIS) -> list[str]:
    """:func:`layout_problems` at each resolution in ``dpis``, each message naming the ones it was found at.

    The figure's own dpi is restored. A check at the screen's 100 dpi alone judged a layout none of the files has.
    """
    original = fig.dpi
    found: dict[str, list[float]] = {}
    try:
        for dpi in dpis:
            fig.set_dpi(dpi)
            for msg in layout_problems(fig):
                found.setdefault(msg, []).append(dpi)
    finally:
        fig.set_dpi(original)
    return [f"{msg} (at {' and '.join(f'{d:g}' for d in ds)} dpi)" for msg, ds in found.items()]


def freeze_ticks(fig) -> list[tuple]:
    """Fix every axis whose tick count follows its length at the ticks it draws now; what it replaced.

    matplotlib's automatic locators choose how many ticks to draw from the axis length, and constrained layout sets
    the length from the tick labels. Near a threshold the two alternate from one draw to the next. On F1's top panel
    the ticks went from 2 apart, with the label '12' at the axis end, to 2.5 apart, with the wider '10.0', so each
    saved file was laid out for one set and drawn with the other: a label ran off the canvas in the PNG only. Fixed
    ticks let the layout settle. Call it once every artist is in place; :func:`save` does. A figure that measures its
    own layout while it is built (F6's headroom) freezes before measuring and gives the result to :func:`thaw_ticks`
    before it changes a range.
    """
    fig.canvas.draw()
    replaced = []
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            locator = axis.get_major_locator()
            if isinstance(locator, (matplotlib.ticker.MaxNLocator, matplotlib.ticker.LogLocator)):
                axis.set_major_locator(matplotlib.ticker.FixedLocator(axis.get_majorticklocs()))
                replaced.append((axis, locator))
    fig.canvas.draw()
    return replaced


def thaw_ticks(replaced: Sequence[tuple]) -> None:
    """Give back the locators :func:`freeze_ticks` replaced, so a changed range gets ticks of its own."""
    for axis, locator in replaced:
        axis.set_major_locator(locator)


def save(fig, out_dir: Path | str, stem: str) -> list[Path]:
    """Write ``stem`` as PDF, SVG and a 300-dpi PNG; the files carry no date, so a rerun is byte-stable.

    The ticks are fixed first (:func:`freeze_ticks`), then the layout is checked at the resolutions the files are
    laid out at (:func:`layout_problems_at`): problems are logged and kept in :data:`LAYOUT_REPORT`.
    """
    freeze_ticks(fig)
    problems = layout_problems_at(fig)
    LAYOUT_REPORT[stem] = problems
    for msg in problems:
        LOG.warning("%s: %s", stem, msg)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for fmt in FORMATS:
        p = out / f"{stem}.{fmt}"
        meta = {"pdf": {"CreationDate": None, "ModDate": None}, "svg": {"Date": None}, "png": {}}[fmt]
        fig.savefig(p, dpi=DPI, metadata=meta or None)
        paths.append(p)
    plt.close(fig)
    return paths


def check_min_text(fig, min_pt: float = MIN_PT) -> list[str]:
    """Every visible, non-empty text of the figure below ``min_pt`` (draws the figure first, so ticks exist)."""
    fig.canvas.draw()
    small = []
    for t in fig.findobj(matplotlib.text.Text):
        if not t.get_visible() or not t.get_text().strip():
            continue
        if t.get_fontsize() < min_pt - 1e-9:
            small.append(f"{t.get_text()!r} at {t.get_fontsize():g} pt")
    return small


#: The label column's text inset, as a fraction of its width (matplotlib's 0.1, which the short columns keep, gave a
#: long label a wide margin).
TABLE_CELL_PAD = 0.03


def terms_table(rows: Sequence[Sequence[str]], columns: Sequence[str], out_dir: Path | str, stem: str,
                title: str | None = None) -> list[Path]:
    """A companion table image of fitted terms, at the figures' type sizes, for a slide to place beside its plot."""
    apply()
    n = len(rows)
    width = max(4.5, 1.55 * len(columns))
    fig = plt.figure(figsize=(width, 0.3 * (n + 1) + (0.45 if title else 0.15)), layout="constrained")
    ax = fig.add_subplot()
    ax.axis("off")
    tab = ax.table(cellText=[list(r) for r in rows], colLabels=list(columns), loc="upper left", cellLoc="left",
                   colLoc="left", edges="horizontal")
    tab.auto_set_font_size(False)
    tab.set_fontsize(TICK_PT)
    tab.scale(1.0, 1.45)
    # Every column as wide as its widest cell, the figure widened to hold them (a long series label ran into the
    # next column at a fixed width).
    tab.auto_set_column_width(list(range(len(columns))))
    for (r, c), cell in tab.get_celld().items():
        if c == 0:
            cell.PAD = TABLE_CELL_PAD
        cell.set_edgecolor(SPINE)
        cell.get_text().set_color(INK if r else INK2)
        cell.set_facecolor(FACE)
    if title:
        ax.set_title(title, fontsize=LABEL_PT, color=INK, loc="left")
    for _ in range(4):
        fig.canvas.draw()
        r = fig.canvas.get_renderer()
        need = max(tab.get_window_extent(r).width, ax.title.get_window_extent(r).width if title else 0.0) / fig.dpi
        have = ax.get_window_extent(r).width / fig.dpi
        if abs(need - have) <= 0.02:
            break
        fig.set_size_inches(fig.get_size_inches()[0] + (need - have) + 0.01, fig.get_size_inches()[1])
    return save(fig, out_dir, stem)
