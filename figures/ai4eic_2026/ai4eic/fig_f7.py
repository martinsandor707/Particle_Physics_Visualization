"""F7 (a new slide): energy, position and polar-angle resolution against the shower's own momentum.

Per species ``f7_<species>``, three panels (1 x 3); ``f7_grid``, three rows x one column per species:

- **Energy**: σ68(p̂/p − 1) in %, from the de-duplicated single showers (exactly F1's network points);
- **Position**: R68, the 68% containment radius of the transverse centroid error after the segmentation network's
  split, in mm, absolute (detector) frame, over the shower slots whose pair has D < 100 mm (a fixed band, so the D mix
  does not change with p), binned by the slot's own p. The interval is the two-way bootstrap over pairs and showers
  (``stats``: both showers of a pair are resampled together, and the showers too, since the test pairs reuse them).
  A slot whose split deposit is <= 0 has no centroid: it is left out of that readout's series and counted. A slot
  with no visible deposit (an empty shower: no true centroid) is left out of every series and counted apart;
- **Polar angle**: σ68(θ̂ − θ) in mrad, from the single showers.

Marks at the bin position 1/⟨1/√p⟩², series dodged, one capped 95% whisker per point, markers only (no lines, no
fits). A bin is drawn from N >= 20 showers (position: N_pairs >= 20); the others are counted in the record and the
numbers. Each panel's y range is from zero and set by its drawable points; in the grid each row shares one range.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D

from . import aggregates, numbers, singles, stats, style

SLIDE_ANGLE = "9"
SLIDE = "F7"
RANGES = ((0.0, 80.0), (5.0, 80.0), (5.0, 70.0))
#: Polar-angle σ68 (mrad) over 0–80 GeV/c per readout, from Tamás's v3 test table (final_test.md), on his 300,000
#: test showers per species; the draft's slide 9 rounds the 60-layer column to 1.02 / 0.86 / 0.31.
ANGLE_REFERENCE = {"proton": {"60": 1.021, "hw1": 1.197, "epic7": 1.338},
                   "pion": {"60": 0.861, "hw1": 1.025, "epic7": 1.163},
                   "electron": {"60": 0.306, "hw1": 0.331, "epic7": 0.398}}
ANGLE_REFERENCE_SOURCE = "Tamás's v3 test table (final_test.md), his 300,000 test showers"
QUANTITIES = ("energy", "position", "angle")
SCALE = {"energy": 100.0, "position": 1.0, "angle": 1.0}
#: The position panel's fixed separation band (mm), and the seed positions of the cluster bootstraps.
D_BAND = (0.0, 100.0)
OTHER_BANDS = ((100.0, 200.0), (200.0, 500.0), (500.0, np.inf))
SEED_TAG = 7
SEED_OVERALL, SEED_DEPTH = 99, 98
POSITION_PROB = 0.68
YLABEL = {"energy": "σ68(p̂/p − 1) (%)",
          "position": "R68 of the transverse\ncentroid error (mm)",
          "angle": "σ68(θ̂ − θ) (mrad)"}
EMPTY_TEXT = {"energy": "no bin reaches 20 showers", "position": "no bin reaches 20 pairs",
              "angle": "no bin reaches 20 showers"}
WHISKER_LABEL = "95% interval: exact bootstrap; position: bootstrap over pairs and showers"
MARKER_SIZE = 6.0


def _title(q: str) -> str:
    return {"energy": "Energy", "position": f"Position after the split ({style.d_label(*D_BAND)})",
            "angle": "Polar angle"}[q]


@dataclass
class Context:
    sp: aggregates.Species
    ss: singles.SingleShowers
    readouts: tuple[str, ...]
    res: dict
    angle: dict
    est: dict                 # quantity -> readout -> list[Estimate], in the quantity's own unit
    e: dict                   # quantity -> bin position (GeV/c)
    n_bins: int
    pos_slots: np.ndarray     # slot indices of the position panel
    pos_bins: np.ndarray
    pos_n_slots: np.ndarray   # (bins,) slots of the band in each bin
    pos_missing: dict = field(default_factory=dict)   # readout -> (bins,) slots without a centroid
    pos_cq: stats.ClusterQuantiles | None = None
    pos_empty: int = 0        # band slots with a finite p > 0 but no visible deposit (no true centroid)


def position_slots(sp: aggregates.Species, band=D_BAND) -> np.ndarray:
    """Slots of the separation band [lo, hi) with a finite p > 0 and a visible deposit (so a true centroid)."""
    p = sp.slot("p")
    return np.flatnonzero(sp.d_class_mask(*band) & np.isfinite(p) & (p > 0) & (sp.slot("e_vis") > 0))


def empty_slots(sp: aggregates.Species, band=D_BAND) -> int:
    """Slots of the band with a finite p > 0 but no visible deposit: no true centroid, so in no position series."""
    p = sp.slot("p")
    e = sp.slot("e_vis")
    return int(np.count_nonzero(sp.d_class_mask(*band) & np.isfinite(p) & (p > 0) & ~(e > 0)))


def centroid_error(sp: aggregates.Species, slots: np.ndarray, r: str) -> np.ndarray:
    """R = hypot(Δx, Δy) of the split centroid against the true one, mm (NaN where there is no split centroid)."""
    dx = sp.slot("c_split_x", r)[slots] - sp.slot("c_true_x")[slots]
    dy = sp.slot("c_split_y", r)[slots] - sp.slot("c_true_y")[slots]
    return np.hypot(dx, dy)


def prepare(sp: aggregates.Species) -> Context:
    ss = singles.single_showers(sp)
    readouts = tuple(sp.readouts)
    n_bins = len(stats.P_EDGES) - 1
    res = {r: ss.p_hat[r] / ss.p - 1.0 for r in readouts}
    angle = singles.angle_residuals_mrad(ss)
    est = {"energy": {}, "angle": {}, "position": {}}
    for r in readouts:
        est["energy"][r] = [x.sigma68 for x in singles.per_bin(res[r], ss.bins, n_bins, singles.SERIES_CODE[r])]
        est["angle"][r] = [x.sigma68 for x in
                           singles.per_bin(angle[r], ss.bins, n_bins, singles.SERIES_CODE["angle:" + r])]
    slots = position_slots(sp)
    p = sp.slot("p")[slots]
    bins = stats.bin_index(p, stats.P_EDGES)
    positions = stats.bin_positions(p, bins, stats.P_EDGES)
    series = [centroid_error(sp, slots, r) for r in readouts]
    cq = stats.cluster_quantiles(series, cluster=sp.pair_of_slot[slots], bins=bins, n_bins=n_bins,
                                 probs=(POSITION_PROB,), seed=(stats.SEED, SEED_TAG, 0), showers=sp.dyads(slots))
    in_bin = bins >= 0
    n_slots = np.bincount(bins[in_bin], minlength=n_bins)[:n_bins]
    missing = {}
    for i, r in enumerate(readouts):
        est["position"][r] = [cq.quantile(i, b, POSITION_PROB) for b in range(n_bins)]
        missing[r] = n_slots - cq.n[i]
    return Context(sp, ss, readouts, res, angle, est, {"energy": ss.positions.e, "angle": ss.positions.e,
                                                        "position": positions.e}, n_bins, slots, bins, n_slots,
                   missing, cq, empty_slots(sp))


# ---------------------------------------------------------------------------------------------------- drawing --

def _points(ctx: Context, q: str, r: str, i: int, n: int):
    """Dodged x, y, lo, hi (in the quantity's unit) of the drawable bins; the drawn and the not drawn bins."""
    e, s = ctx.e[q], SCALE[q]
    xs, ys, los, his, drawn, skipped = [], [], [], [], [], []
    for b, est in enumerate(ctx.est[q][r]):
        if not (est.drawable and np.isfinite(e[b]) and est.lo is not None):
            skipped.append(b)
            continue
        xs.append(e[b] + style.dodge(i, n))
        ys.append(est.value * s)
        los.append(est.lo * s)
        his.append(est.hi * s)
        drawn.append(b)
    return np.array(xs), np.array(ys), np.array(los), np.array(his), drawn, skipped


def panel_peak(ctx: Context, q: str) -> float:
    """The largest upper end among the drawable points (0 with none)."""
    n = len(ctx.readouts)
    peaks = [float(h.max()) for i, r in enumerate(ctx.readouts) if (h := _points(ctx, q, r, i, n)[3]).size]
    return max(peaks, default=0.0)


def _empty_note(ax, q: str) -> None:
    ax.text(0.5, 0.5, EMPTY_TEXT[q], transform=ax.transAxes, ha="center", va="center", fontsize=style.LABEL_PT,
            color=style.INK2)


def _position_note(ctx: Context, drawn_bins: set[int]) -> str | None:
    counts = [int(sum(ctx.pos_missing[r][b] for b in drawn_bins)) for r in ctx.readouts]
    if not any(counts):
        return None
    parts = [f"{style.READOUT_STYLE[r].label.split(' (')[0]} {c}" for r, c in zip(ctx.readouts, counts)]
    return "Showers with Ê ≤ 0 have no centroid,\nnot included:\n" + ", ".join(parts).replace("ePIC 7 ch", "ePIC 7")


def draw_panel(ax, ctx: Context, q: str, top: float | None, *, ticks: bool = True) -> dict:
    """One panel. ``top``: the y range's upper end (None: set here from the drawable points)."""
    n = len(ctx.readouts)
    rec = {"quantity": q, "series": {}, "clipped": 0, "empty": False, "note": None}
    drawn_bins: set[int] = set()
    clipped_x: dict[str, list[float]] = {}
    pts = {r: _points(ctx, q, r, i, n) for i, r in enumerate(ctx.readouts)}
    peak = max((float(p[3].max()) for p in pts.values() if p[3].size), default=0.0)
    if top is None:
        top = style.nice_top(peak) if peak > 0 else 1.0
    for i, r in enumerate(ctx.readouts):
        st = style.READOUT_STYLE[r]
        x, y, lo, hi, drawn, skipped = pts[r]
        rec["series"][r] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
        drawn_bins.update(drawn)
        if x.size:
            yerr = np.vstack([np.maximum(y - lo, 0), np.maximum(hi - y, 0)])
            ax.errorbar(x, y, yerr=yerr, fmt=st.marker, color=st.colour, markersize=MARKER_SIZE if st.marker != "D"
                        else 5.2, elinewidth=1.3, capsize=3, linestyle="none", zorder=4)
            beyond = y > top
            if beyond.any():
                clipped_x[st.colour] = list(x[beyond])
    for colour, xs in clipped_x.items():
        rec["clipped"] += style.mark_clipped(ax, xs, top, colour)
    style.training_edge(ax)
    ax.set_xlim(0, 80)
    ax.set_xticks(range(0, 81, 10))
    if not drawn_bins:
        rec["empty"] = True
        _empty_note(ax, q)
        ax.set_ylim(0, top)
        ax.set_yticks([])
    else:
        ax.set_ylim(0, top)
    if q == "position" and drawn_bins:
        note = _position_note(ctx, drawn_bins)
        rec["note"] = note
        if note:
            ax.text(0.97, 0.96, note, transform=ax.transAxes, ha="right", va="top", fontsize=style.TICK_PT,
                    color=style.INK2, zorder=6)
    rec["ylim"] = ax.get_ylim()
    rec["drawn_bins"] = sorted(drawn_bins)
    return rec


def _legend(fig) -> None:
    handles = [Line2D([], [], color=style.READOUT_STYLE[r].colour, linestyle="none", marker=style.READOUT_STYLE[r].marker,
                      markersize=MARKER_SIZE) for r in ("60", "hw1", "epic7")]
    labels = [style.READOUT_STYLE[r].label for r in ("60", "hw1", "epic7")]
    handles += [style.training_edge_handle(),
                Line2D([], [], color=style.INK2, linestyle="none", marker="|", markersize=14, markeredgewidth=1.3)]
    labels += [style.TRAINING_EDGE_LABEL, WHISKER_LABEL]
    style.legend_below(fig, handles, labels, ncol=3)


def build_species(ctx: Context):
    fig, axes = style.new_figure(style.F7_SIZE, ncols=3)
    record = {"kind": "species", "species": ctx.sp.name, "panels": {}}
    for ax, q in zip(axes, QUANTITIES):
        record["panels"][q] = draw_panel(ax, ctx, q, None)
        ax.set_title(_title(q))
        ax.set_ylabel(YLABEL[q])
        ax.set_xlabel("p [GeV/c]")
    style.suptitle(fig, f"{style.SPECIES_LABEL[ctx.sp.name]}: energy, position and polar-angle resolution "
                        "against momentum")
    _legend(fig)
    return fig, record


def build_grid(ctxs: list[Context]):
    fig, axes = style.new_figure(style.F7_GRID_SIZE, nrows=3, ncols=len(ctxs), squeeze=False)
    record = {"kind": "grid", "species": [c.sp.name for c in ctxs], "rows": {}, "panels": {}}
    for row, q in enumerate(QUANTITIES):
        peak = max(panel_peak(c, q) for c in ctxs)
        top = style.nice_top(peak) if peak > 0 else 1.0
        record["rows"][q] = {"top": top}
        for col, c in enumerate(ctxs):
            ax = axes[row, col]
            rec = draw_panel(ax, c, q, top)
            record["panels"][(q, c.sp.name)] = rec
            if row == 0:
                ax.set_title(style.SPECIES_LABEL[c.sp.name])
            if row == 2:
                ax.set_xlabel("p [GeV/c]")
            if col == 0:
                lab = YLABEL[q] + (f"\n{style.d_label(*D_BAND)}" if q == "position" else "")
                ax.set_ylabel(lab)
            elif not rec["empty"] or peak > 0:
                ax.tick_params(labelleft=False)
    style.suptitle(fig, "Energy, position and polar-angle resolution against momentum")
    _legend(fig)
    return fig, record


# ---------------------------------------------------------------------------------------------------- numbers --

def _band_r68(sp, band, code: int):
    slots = position_slots(sp, band)
    series = [centroid_error(sp, slots, r) for r in sp.readouts]
    cq = stats.cluster_quantiles(series, cluster=sp.pair_of_slot[slots], bins=np.zeros(slots.size, np.int64),
                                 n_bins=1, probs=(POSITION_PROB,), seed=(stats.SEED, SEED_TAG, code),
                                 showers=sp.dyads(slots))
    return slots, cq


def add_numbers(ctx: Context, nb: numbers.Numbers) -> None:
    sp, ss = ctx.sp, ctx.ss
    sname = sp.name
    edges = stats.P_EDGES
    # slide 9: the overall polar-angle σ68
    ang_def = "σ68 of θ̂ − θ over the de-duplicated single showers, σ68 = (q84 − q16)/2 (type-7)"
    for r in ctx.readouts:
        lab = style.READOUT_STYLE[r].label
        for lo, hi in RANGES:
            est = singles.over_range(ctx.angle[r], ss.p, lo, hi, singles.SERIES_CODE["angle:" + r])
            extra = {"species": sname, "series": r, "p_range": [lo, hi]}
            ref = ANGLE_REFERENCE.get(sname, {}).get(r) if (lo, hi) == (0.0, 80.0) else None
            if ref is not None:
                extra.update(reference=ref, reference_source=ANGLE_REFERENCE_SOURCE,
                             reference_label=f"Polar-angle σ68, {lab}",
                             difference=None if est.sigma68.value is None else est.sigma68.value - ref)
            nb.add(SLIDE_ANGLE, f"f7.angle.sigma68.{sname}.{r}.{lo:g}-{hi:g}",
                   f"{sname} {lab} polar-angle σ68, {lo:g}–{hi:g} GeV/c", est.sigma68, unit=" mrad",
                   definition=ang_def + f", {lo:g} ≤ p ≤ {hi:g} GeV/c.", **extra)
    # slide F7: R68 over all p, D < 100 mm
    slots, cq = _band_r68(sp, D_BAND, SEED_OVERALL)
    r_def = ("R68: the 68% quantile (type-7) of R = hypot(Δx, Δy), the split centroid against the true one, absolute "
             "frame, over the shower slots of pairs with D < 100 mm with a finite p > 0 and a visible deposit; "
             "slots without a split centroid (Ê ≤ 0) are left out. Interval: two-way bootstrap over pairs and showers "
             "(pairs share showers).")
    for i, r in enumerate(ctx.readouts):
        est = cq.quantile(i, 0, POSITION_PROB)
        nb.add(SLIDE, f"f7.position.r68.{sname}.{r}.D<100.all-p", f"{sname} {style.READOUT_STYLE[r].label} R68, "
               f"D < 100 mm, all p", est, unit=" mm", definition=r_def, species=sname, series=r,
               n_slots_in_band=int(slots.size), n_without_centroid=int(slots.size - cq.n[i, 0]))
    # the other bands, and every pair with a defined D
    for k, band in enumerate(OTHER_BANDS + ((0.0, np.inf),), start=1):
        bs, bcq = _band_r68(sp, band, k)
        name = style.d_label(*band) if band != (0.0, np.inf) else "all pairs with a defined D"
        tag = "all-D" if band == (0.0, np.inf) else f"D{band[0]:g}-{'inf' if np.isinf(band[1]) else format(band[1], 'g')}"
        for i, r in enumerate(ctx.readouts):
            nb.add(SLIDE, f"f7.position.r68.{sname}.{r}.{tag}", f"{sname} {style.READOUT_STYLE[r].label} R68, {name}, "
                   "all p", bcq.quantile(i, 0, POSITION_PROB), unit=" mm", definition=r_def.replace(
                       "pairs with D < 100 mm", f"pairs in {name}"), species=sname, series=r,
                   n_without_centroid=int(bs.size - bcq.n[i, 0]))
    # depth error (not drawn)
    series = [sp.slot("c_split_z", r)[slots] - sp.slot("c_true_z")[slots] for r in ctx.readouts]
    dcq = stats.cluster_quantiles(series, cluster=sp.pair_of_slot[slots], bins=np.zeros(slots.size, np.int64),
                                  n_bins=1, seed=(stats.SEED, SEED_TAG, SEED_DEPTH), showers=sp.dyads(slots))
    for i, r in enumerate(ctx.readouts):
        nb.add(SLIDE, f"f7.depth.sigma68.{sname}.{r}.D<100", f"{sname} {style.READOUT_STYLE[r].label} depth-error "
               "σ68, D < 100 mm", dcq.sigma68(i, 0), unit=" mm",
               definition="σ68 of c_split_z − c_true_z over the shower slots of pairs with D < 100 mm and a split "
                          "centroid. The summed readouts place a hit at its channel's centre, so this includes the "
                          "readout's own depth quantisation. Interval: two-way bootstrap over pairs and showers. "
                          "Not drawn.",
               species=sname, series=r)
    # per-bin values with their N
    defs = {"energy": ("σ68 of p̂/p − 1, de-duplicated single showers", "%"),
            "position": ("R68 of the transverse centroid error, D < 100 mm, binned by the slot's own p; N in "
                         "showers, N_pairs in pairs", " mm"),
            "angle": ("σ68 of θ̂ − θ, de-duplicated single showers", " mrad")}
    for q in QUANTITIES:
        for r in ctx.readouts:
            for b, est in enumerate(ctx.est[q][r]):
                if est.value is None:
                    continue
                lo, hi = edges[b], edges[b + 1]
                extra = {"species": sname, "series": r, "bin": b, "p_range": [float(lo), float(hi)],
                         "drawn": bool(est.drawable)}
                if q == "position":
                    extra["n_slots_in_bin"] = int(ctx.pos_n_slots[b])
                nb.add(SLIDE, f"f7.bin.{q}.{sname}.{r}.{lo:g}-{hi:g}", f"{sname} {style.READOUT_STYLE[r].label} "
                       f"{q} {lo:g}–{hi:g} GeV/c", est, unit=defs[q][1], scale=SCALE[q],
                       definition=defs[q][0] + "." + ("" if est.drawable else " Not drawn: below 20 "
                                                      + ("pairs." if q == "position" else "showers.")), **extra)
    # Ê <= 0
    for r in ctx.readouts:
        miss = ctx.pos_missing[r]
        nb.add(SLIDE, f"f7.no_centroid.{sname}.{r}", f"{sname} {style.READOUT_STYLE[r].label}: D < 100 mm slots "
               "without a split centroid", int(miss.sum()),
               definition="shower slots of pairs with D < 100 mm in the 5–80 GeV/c bins whose split deposit Ê ≤ 0, "
                          "so the centroid is undefined; left out of this readout's R68.",
               species=sname, series=r, per_bin=[int(x) for x in miss],
               n_slots_per_bin=[int(x) for x in ctx.pos_n_slots])
    nb.add(SLIDE, f"f7.empty_slots.{sname}", f"{sname}: D < 100 mm slots with no visible deposit", ctx.pos_empty,
           definition="shower slots of pairs with D < 100 mm and a finite p > 0 whose visible deposit is 0: the "
                      "shower has no true centroid, so the slot is in no readout's R68 (and not counted as Ê ≤ 0).",
           species=sname)


# ------------------------------------------------------------------------------------------------------ make --

def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers) -> list[Path]:
    ctx = prepare(sp)
    fig, _rec = build_species(ctx)
    paths = style.save(fig, Path(out_dir), f"f7_{sp.name}")
    add_numbers(ctx, nb)
    return paths


def make_grid(species: list[aggregates.Species], out_dir: Path, nb: numbers.Numbers | None = None) -> list[Path]:
    """The three rows x species grid; each row shares its y range. The numbers are those of :func:`make`."""
    ctxs = [prepare(sp) for sp in species]
    fig, _rec = build_grid(ctxs)
    return style.save(fig, Path(out_dir), "f7_grid")
