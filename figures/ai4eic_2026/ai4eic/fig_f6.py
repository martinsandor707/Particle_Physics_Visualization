"""F6, slide 15: how much a second particle in the detector degrades the energy resolution, traditional vs AI-summing.

Two showers of one species, **both contained** (``containment``: each shower's true axis stays inside the active area
at all 60 layers; 2026-12-12, after Novitzky's question on slide 6), so what the split costs is not mixed with what
the calorimeter's side loses. Every curve is the energy sum divided by the sampling fraction, p̂ = deposit / f with F1's
f (``singles.sf_calibration``, the same two folds, assigned by the same shower key), so no ML energy regression
enters:

- the split readouts (``60``, ``hw1``, ``epic7``): p̂ from each shower's deposit after the segmentation network's split
  of the pair's shared cells in that readout (``e_split``); a split deposit Ê <= 0 gives p̂ = 0, a residual of −1,
  which stays in σ68 and is counted;
- the isolated shower: p̂ from the shower's own true deposit (``e_vis``), no split: exactly F1's contained
  "energy sum ÷ sampling fraction" for that shower.

D is ``centroid_AB_distance``: the 3-D distance between the two showers' energy-weighted centroids.

Panels: the pair separation D classes (>= 500, 200–500, 100–200 mm). Top: σ68(p̂/p − 1) in %, capped whiskers = the 95%
interval of the two-way bootstrap over pairs and showers (``stats``): both showers of a pair are resampled together,
and the showers themselves are resampled too, because the test pairs reuse their showers and the isolated series
depends on the shower alone; paired across series and bins. Bottom: each readout's σ68 divided by the isolated
shower's. Each top panel's box carries the median excess of that ratio over the bins from 5 to 70 GeV/c that are
drawn (at least 20 pairs and an interval). Fits are a/√E ⊕ b through the 5–70 GeV/c bins, drawn over the bins they were fitted to; a curve that rises
above the top is cut there and marked with a caret, and counted in the numbers. A bin not drawn is counted there too.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D

from . import aggregates, containment, numbers, singles, stats, style
from .fig_f1 import (FIT_ALPHA_MISFIT, HEIGHT_RATIOS, SUM_MARKER_SIZE, TOP_LABEL, _draw_fit, _pm,
                     clipped_curve_numbers, mark_curves)

LOG = logging.getLogger("ai4eic.fig_f6")

SLIDE = "15"
SPLIT_READOUTS = ("60", "hw1", "epic7")
#: Panels, left to right: (key, lo, hi) in mm on the slot's pair D, [lo, hi).
PANELS = (("500-inf", 500.0, math.inf), ("200-500", 200.0, 500.0), ("100-200", 100.0, 200.0))
#: Written to the numbers only.
EXTRA_CLASSES = (("0-100", 0.0, 100.0), ("all", 0.0, math.inf))
CLASSES = PANELS + EXTRA_CLASSES
N_BINS = len(stats.P_EDGES) - 1
ISO = "iso"
#: The method each series is (Novitzky, 2026-12-12: say what every curve is): the layout, then who splits the pair.
LEGEND_LABEL = {"60": "60 layers, network split (reference)", "hw1": "hw#1 layout, network split (data-driven layout)",
                "epic7": "ePIC 7 layout, network split (traditional layout)"}
BOX_READOUTS = (("epic7", "traditional"), ("hw1", "AI-summing"))
PLURAL = {"proton": "protons", "pion": "pions", "electron": "electrons"}
SYMBOL = {"proton": "p", "pion": "π", "electron": "e"}
NO_BIN = "no bin reaches 20 pairs"
D_DEFINITION = "D = 3-D distance between the two showers' centroids"
CUT = "both showers contained (true axis inside the active area at all 60 layers)"
BOX_PAD_PX = 7.0


def class_label(lo: float, hi: float) -> str:
    return style.d_label(lo, None if math.isinf(hi) else hi)


# ------------------------------------------------------------------------------------------------ analysis --

@dataclass
class ClassResult:
    key: str
    lo: float
    hi: float
    index: int
    mask: np.ndarray
    n_slots: int
    n_pairs: int
    bins: np.ndarray                    # bin of each masked slot
    positions: stats.BinPositions
    cq: stats.ClusterQuantiles
    sigma: dict                         # series -> list[Estimate]
    ratio: dict                         # readout -> list[Estimate]  (σ68 ÷ isolated σ68, paired)
    bias: dict                          # readout -> list[Estimate]  (q50 residual − q50 isolated residual)
    fits: dict                          # series -> ResolutionFit | None
    excess: dict                        # readout -> {"est", "bins", "min", "max"} | None
    lost: dict                          # readout -> slots with Ê <= 0 in this class


@dataclass
class Context:
    sp: aggregates.Species
    ss: singles.SingleShowers
    sf: stats.SamplingFraction
    readouts: tuple[str, ...]
    keys: tuple[str, ...]               # readouts + (ISO,)
    keep: np.ndarray                    # slot mask: finite p > 0, e_vis > 0, both showers of the pair contained
    n_dropped: int                      # slots without finite p > 0 or a visible deposit
    p: np.ndarray
    pair: np.ndarray
    d: np.ndarray
    res: dict                           # series -> residual over the kept slots
    e_hat: dict                         # readout -> split deposit over the kept slots
    n_not_contained: int = 0            # slots (with p and a deposit) of a pair with a shower that is not contained
    dyads: np.ndarray | None = None     # (kept slots, 2): each slot's pair's two showers (Species.dyads)
    classes: list = field(default_factory=list)


def _style(key: str) -> style.SeriesStyle:
    return style.SF_STYLE if key == ISO else style.READOUT_STYLE[key]


def iso_label(species: str) -> str:
    return f"isolated single {SYMBOL[species]}: energy sum, no split, no ML"


def _errorbar(ax, st: style.SeriesStyle, x, y, lo, hi, is_iso: bool) -> None:
    if x.size == 0:
        return
    yerr = np.vstack([np.maximum(y - lo, 0), np.maximum(hi - y, 0)])
    if is_iso:
        ax.errorbar(x, y, yerr=yerr, fmt="o", color=st.colour, markersize=SUM_MARKER_SIZE, elinewidth=1.3,
                    capsize=3, linestyle="none", zorder=3)
    else:
        ax.errorbar(x, y, yerr=yerr, fmt=st.marker, color=st.colour, markersize=6.0 if st.marker != "D" else 5.2,
                    elinewidth=1.3, capsize=3, linestyle="none", zorder=4)


def pair_contained(sp: aggregates.Species) -> np.ndarray:
    """Per slot: both showers of its pair are contained (``containment``)."""
    c = containment.of_species(sp).contained
    both = c[0::2] & c[1::2]
    return np.repeat(both, 2)


def prepare(sp: aggregates.Species) -> Context:
    ss = singles.single_showers(sp)
    sf = singles.sf_calibration(ss)
    p_all = sp.slot("p")
    valid = np.isfinite(p_all) & (p_all > 0) & (sp.slot("e_vis") > 0)
    both = pair_contained(sp)
    keep = valid & both
    readouts = tuple(r for r in SPLIT_READOUTS if r in sp.readouts)
    p = p_all[keep]
    fold = sp.fold[keep]
    res, e_hat = {}, {}
    for r in readouts:
        e = sp.slot("e_split", r)[keep]
        e_hat[r] = e
        # Ê <= 0: p̂ = 0 (a negative split deposit is a lost shower, never a negative momentum)
        res[r] = sf.p_hat(np.maximum(e, 0.0), fold) / p - 1.0
    res[ISO] = sf.p_hat(sp.slot("e_vis")[keep], fold) / p - 1.0
    ctx = Context(sp, ss, sf, readouts, readouts + (ISO,), keep, int(np.count_nonzero(~valid)), p,
                  sp.pair_of_slot[keep], np.asarray(sp.slots["d"], dtype=np.float64)[keep], res, e_hat,
                  n_not_contained=int(np.count_nonzero(valid & ~both)), dyads=sp.dyads(np.flatnonzero(keep)))
    for c, (key, lo, hi) in enumerate(CLASSES):
        ctx.classes.append(analyse_class(ctx, c, key, lo, hi))
    return ctx


def _excess(ctx: Context, cr_args: dict, s: int, iso: int, pt, reps, ratio_ests) -> dict | None:
    cq, bins, mask_p, pair = cr_args["cq"], cr_args["bins"], cr_args["pos"], cr_args["pair"]
    use = ~mask_p.in_training_edge()
    # the bins the plot and the fit draw: N_pairs ≥ 20 and an interval
    sel = [b for b in range(N_BINS) if use[b] and is_drawn(ratio_ests[b])]
    if not sel:
        return None
    vals = np.array([ratio_ests[b].value - 1.0 for b in sel])
    num, den = reps[s][sel], reps[iso][sel]                    # (bins, B or 2B)
    with np.errstate(invalid="ignore", divide="ignore"):
        rr = np.where(den > 0, num / den, np.nan) - 1.0
    # a replicate with a bin undefined is undefined: the median over fewer bins would be another statistic
    rep = np.median(rr, axis=0)
    in_s = np.isin(bins, sel)
    n = int(in_s.sum())
    n_cl = int(np.unique(pair[in_s]).size)
    est = stats.summarise(float(np.median(vals)), rep, n, f"paired {cq.method}", n_clusters=n_cl,
                          two_way=cq.two_way)
    return {"est": est, "bins": sel, "min": float(vals.min()), "max": float(vals.max())}


def analyse_class(ctx: Context, c: int, key: str, lo: float, hi: float) -> ClassResult:
    sp = ctx.sp
    slot_mask = sp.d_class_mask(lo, hi)[ctx.keep]
    p, pair = ctx.p[slot_mask], ctx.pair[slot_mask]
    bins = stats.bin_index(p)
    pos = stats.bin_positions(p, bins)
    series = [ctx.res[k][slot_mask] for k in ctx.keys]
    cq = stats.cluster_quantiles(series, cluster=pair, bins=bins, n_bins=N_BINS, probs=stats.RESOLUTION_PROBS,
                                 seed=(42, 15, c), showers=ctx.dyads[slot_mask])
    pt, reps = cq.sigma68_arrays()
    iso = ctx.keys.index(ISO)
    i50 = cq.prob_index(0.5)
    sigma, ratio, bias, fits, excess, lost = {}, {}, {}, {}, {}, {}
    use = ~pos.in_training_edge()
    for s, k in enumerate(ctx.keys):
        sigma[k] = [cq.sigma68(s, b) for b in range(N_BINS)]
        fits[k] = stats.fit_resolution(pos.x_fit, sigma[k], use=use)
    for s, k in enumerate(ctx.keys):
        if k == ISO:
            continue
        ratio[k] = [stats.ratio_estimate(pt[s, b], reps[s, b], pt[iso, b], reps[iso, b], int(cq.n[s, b]),
                                         cq.method, n_clusters=int(cq.n_clusters[s, b]), two_way=cq.two_way)
                    for b in range(N_BINS)]
        bias[k] = [stats.summarise(
            float(cq.point[s, b, i50] - cq.point[iso, b, i50]) if cq.n[s, b] and cq.n[iso, b] else None,
            cq.replicates[s, b, i50] - cq.replicates[iso, b, i50], int(cq.n[s, b]), f"paired {cq.method}",
            n_clusters=int(cq.n_clusters[s, b]), two_way=cq.two_way) for b in range(N_BINS)]
        excess[k] = _excess(ctx, {"cq": cq, "bins": bins, "pos": pos, "pair": pair}, s, iso, pt, reps, ratio[k])
        e = ctx.e_hat[k][slot_mask]
        lost[k] = int(np.count_nonzero(np.isfinite(e) & (e <= 0)))
    return ClassResult(key, lo, hi, c, slot_mask, int(slot_mask.sum()), int(np.unique(pair).size), bins, pos, cq,
                       sigma, ratio, bias, fits, excess, lost)


# ---------------------------------------------------------------------------------------------------- drawing --

def is_drawn(est: stats.Estimate) -> bool:
    """A point is drawn with N_pairs ≥ 20 and an interval (a value without one stays in the numbers only)."""
    return est.drawable and est.lo is not None and est.hi is not None


def _points(cr: ClassResult, ests, i: int, n: int, scale: float = 100.0):
    """x (dodged), y, lo, hi of the drawable bins, the bins' indices and those not drawn."""
    e = cr.positions.e
    xs, ys, los, his, drawn, skipped = [], [], [], [], [], []
    for b, est in enumerate(ests):
        if not (is_drawn(est) and np.isfinite(e[b])):
            skipped.append(b)
            continue
        xs.append(e[b] + style.dodge(i, n))
        ys.append(est.value * scale)
        los.append(est.lo * scale)
        his.append(est.hi * scale)
        drawn.append(b)
    return {"x": np.array(xs), "y": np.array(ys), "lo": np.array(los), "hi": np.array(his), "drawn": drawn,
            "not_drawn": skipped}


def _signed(v: float, nd: int = 1) -> str:
    """+x or −x; a value that rounds to zero is printed unsigned, so "[0.0, …]" never reads as excluding zero."""
    s = style.num(v, nd)
    if round(v, nd) == 0 or s.startswith(style.MINUS):
        return s
    return "+" + s


def box_text(cr: ClassResult, symbol: str) -> str:
    lines = []
    for r, name in BOX_READOUTS:
        ex = cr.excess.get(r)
        if ex is None:
            lines.append(f"{name}: n/a ({NO_BIN})")
            continue
        est = ex["est"]
        txt = f"{name}: {_signed(100 * est.value)}%"
        if est.lo is not None:
            txt += f" [{_signed(100 * est.lo)}, {_signed(100 * est.hi)}]"
        lines.append(txt)
    lines.append(f"vs single {symbol}")
    return "\n".join(lines)


def box_hits(ax, text, record: dict, pad_px: float = BOX_PAD_PX) -> list[str]:
    """The drawn points (marker and whisker) whose display extent meets the text box's (padded)."""
    ax.figure.canvas.draw()
    bb = text.get_bbox_patch().get_window_extent(ax.figure.canvas.get_renderer())
    x0, x1, y0, y1 = bb.x0 - pad_px, bb.x1 + pad_px, bb.y0 - pad_px, bb.y1 + pad_px
    hits = []
    for k, s in record["series"].items():
        if not s["x"].size:
            continue
        top = ax.transData.transform(np.column_stack([s["x"], s["hi"]]))
        bot = ax.transData.transform(np.column_stack([s["x"], s["lo"]]))
        for j in range(s["x"].size):
            if top[j, 0] >= x0 and top[j, 0] <= x1 and top[j, 1] >= y0 and bot[j, 1] <= y1:
                hits.append(f"{k} bin {s['drawn'][j]}")
    for k, f in record.get("fits", {}).items():
        if not len(f["x"]):
            continue
        xy = ax.transData.transform(np.column_stack([f["x"], f["y"]]))
        inside = (xy[:, 0] >= x0) & (xy[:, 0] <= x1) & (xy[:, 1] >= y0) & (xy[:, 1] <= y1)
        if inside.any():
            hits.append(f"{k} fit")
    return hits


def _legend(fig) -> None:
    handles, labels = [], []
    for k in ("epic7", "hw1", "60", ISO):
        st = _style(k)
        handles.append(Line2D([], [], color=st.colour, linestyle="none", marker="o" if k == ISO else st.marker,
                              markersize=SUM_MARKER_SIZE if k == ISO else 6))
        labels.append(LEGEND_LABEL[k] if k != ISO else fig._f6_iso_label)
    handles += [Line2D([], [], color=style.INK2, linestyle="-", linewidth=1.1), style.training_edge_handle()]
    labels += ["a/√E ⊕ b fits, over the fitted bins", style.TRAINING_EDGE_LABEL]
    style.legend_below(fig, handles, labels, ncol=2)


SUBTITLE = ("Every curve: energy sum ÷ sampling fraction, no ML energy regression; the split is the segmentation "
            "network's.\nBoth showers contained (true axis inside the active area at all 60 layers). "
            + D_DEFINITION + ".")


def build(ctx: Context):
    sp = ctx.sp
    name, symbol = sp.name, SYMBOL[sp.name]
    keys = ctx.keys
    n = len(keys)
    fig, axes = style.new_figure(style.F6_SIZE, nrows=2, ncols=3, sharex=True, sharey="row",
                                 gridspec_kw={"height_ratios": HEIGHT_RATIOS})
    fig._f6_iso_label = iso_label(name)
    style.suptitle(fig, f"{name.capitalize()} energy resolution with a second particle in the detector: "
                        "traditional vs AI-summing")
    record = {"species": name, "panels": [], "series_order": list(keys)}
    peak_top, peak_ratio = 0.0, 1.0
    for c, (_key, lo, hi) in enumerate(PANELS):
        cr = ctx.classes[c]
        top, bot = axes[0, c], axes[1, c]
        prec = {"class": cr.key, "series": {}, "ratio": {}, "fits": {}, "clipped": {"top": 0, "ratio": 0}}
        for i, k in enumerate(keys):
            pts = _points(cr, cr.sigma[k], i, n)
            _errorbar(top, _style(k), pts["x"], pts["y"], pts["lo"], pts["hi"], k == ISO)
            if pts["hi"].size:
                peak_top = max(peak_top, float(pts["hi"].max()))
            prec["series"][k] = pts
            prec["fits"][k] = _draw_fit(top, _style(k), cr.fits[k], cr.positions.e)
            if k != ISO:
                rp = _points(cr, cr.ratio[k], i, n, scale=1.0)
                _errorbar(bot, _style(k), rp["x"], rp["y"], rp["lo"], rp["hi"], False)
                if rp["hi"].size:
                    peak_ratio = max(peak_ratio, float(rp["hi"].max()))
                prec["ratio"][k] = rp
        prec["empty"] = not any(s["x"].size for s in prec["series"].values())
        record["panels"].append(prec)
    top_y, bot_y = style.nice_top(peak_top), style.ratio_top(peak_ratio)
    for c, (_key, lo, hi) in enumerate(PANELS):
        top, bot = axes[0, c], axes[1, c]
        for ax in (top, bot):
            style.training_edge(ax)
            ax.set_xlim(0, 80)
            ax.set_xticks(range(0, 81, 10))
        bot.axhline(1.0, color=style.INK2, linewidth=0.9, zorder=1)
        top.set_title(f"Two {PLURAL[name]}, {class_label(lo, hi)}")
        bot.set_xlabel("p [GeV/c]")
        if record["panels"][c]["empty"]:
            top.text(0.5, 0.45, NO_BIN, transform=top.transAxes, ha="center", va="center", fontsize=style.LABEL_PT,
                     color=style.INK2)
        if not any(s["x"].size for s in record["panels"][c]["ratio"].values()):
            bot.text(0.5, 0.5, NO_BIN, transform=bot.transAxes, ha="center", va="center", fontsize=style.LABEL_PT,
                     color=style.INK2)
    axes[0, 0].set_ylabel(TOP_LABEL)
    axes[1, 0].set_ylabel(f"Ratio to\nsingle {symbol}")
    boxes = []
    for c in range(len(PANELS)):
        t = axes[0, c].text(0.98, 0.97, box_text(ctx.classes[c], symbol), transform=axes[0, c].transAxes, ha="right",
                            va="top", fontsize=style.TICK_PT, color=style.INK, zorder=6, linespacing=1.25,
                            bbox={"facecolor": style.FACE, "edgecolor": "none", "pad": 3.0})
        boxes.append(t)
    _legend(fig)
    # The subtitle fixes the layout's rect, so it comes after every other artist and before the headroom check.
    style.subtitle(fig, SUBTITLE)
    # Headroom: raise the shared top until no drawable point (marker or whisker) sits under any box. The ticks are
    # frozen before each measurement, so it measures the layout the saved files have (style.freeze_ticks).
    raised, frozen = 0, []
    while True:
        style.thaw_ticks(frozen)
        axes[0, 0].set_ylim(0, top_y)
        axes[1, 0].set_ylim(0, bot_y)
        frozen = style.freeze_ticks(fig)
        hits = [h for c in range(3) for h in box_hits(axes[0, c], boxes[c], record["panels"][c])]
        if not hits or raised >= 12:
            break
        top_y = style.nice_top(top_y * 1.0001 + 1e-9)
        raised += 1
    record.update(top_ylim=axes[0, 0].get_ylim(), ratio_ylim=axes[1, 0].get_ylim(), boxes=boxes, box_hits=hits,
                  headroom_raises=raised, axes=axes)
    for c in range(3):
        for part, ax, ylim in (("series", axes[0, c], top_y), ("ratio", axes[1, c], bot_y)):
            for k, s in record["panels"][c][part].items():
                over = [float(x) for x, h in zip(s["x"], s["hi"]) if h > ylim * (1 + 1e-9)]
                record["panels"][c]["clipped"]["top" if part == "series" else "ratio"] += style.mark_clipped(
                    ax, over, ylim, _style(k).colour)
        fits = {f"fit:{k}": v for k, v in record["panels"][c]["fits"].items() if len(v["x"])}
        record["panels"][c]["clipped_curves"] = mark_curves(axes[0, c], fits, top_y)
    return fig, record


# ------------------------------------------------------------------------------------------------------ table --

def _ranges_text(cr: ClassResult, fit) -> str:
    if fit is None:
        return "–"
    edges = cr.positions.edges
    out, idx = [], sorted(fit.bins)
    start = prev = idx[0]
    for b in idx[1:] + [None]:
        if b is not None and b == prev + 1:
            prev = b
            continue
        out.append(f"{edges[start]:g}–{edges[prev + 1]:g}")
        if b is not None:
            start = prev = b
    return ", ".join(out)


TABLE_LABEL = {"60": "60 layers", "hw1": "hw#1", "epic7": "ePIC 7"}
TABLE_COLUMNS = ["class", "series", "a (%·√GeV)", "b (%)", "χ²/ν", "S", "misfit", "bins (GeV/c)"]


def table_rows(ctx: Context) -> list[list[str]]:
    rows = []
    for cr in ctx.classes[:len(PANELS)]:
        cl = class_label(cr.lo, cr.hi)
        for k in ctx.keys:
            fit = cr.fits[k]
            label = _label(ctx, k)
            if fit is None or not fit.converged:
                rows.append([cl, label, "–", "–", "–", "–", "no fit" if fit is None else "did not converge",
                             _ranges_text(cr, fit)])
                continue
            f = fit.fit
            a = "0 (held)" if "a" in fit.held else _pm(100 * fit.a, None if fit.se_a is None else 100 * fit.se_a)
            b = "0 (held)" if "b" in fit.held else _pm(100 * fit.b, None if fit.se_b is None else 100 * fit.se_b)
            chi = style.num(f.chi2 / f.ndf, 2) if f.ndf and f.ndf > 0 else "–"
            rows.append([cl, label, a, b, chi, style.num(f.scale_factor, 2), "misfit" if fit.misfit else "no",
                         _ranges_text(cr, fit)])
    return rows


def _label(ctx: Context, k: str) -> str:
    return f"isolated {SYMBOL[ctx.sp.name]}" if k == ISO else TABLE_LABEL[k]


# ---------------------------------------------------------------------------------------------------- numbers --

def _bin_text(cr: ClassResult, b: int) -> str:
    e = cr.positions.edges
    return f"{e[b]:g}–{e[b + 1]:g}"


def _why_not(est: stats.Estimate) -> str:
    if est.value is None:
        return f"N_pairs = {est.n_gate}: no value below 2 pairs"
    if est.weak:
        return f"N_pairs = {est.n_gate} < {stats.MIN_N}"
    why = est.method.partition("; no interval: ")[2]
    return f"no interval: {why}" if why else "no interval"


def not_drawn(ctx: Context, cr: ClassResult) -> dict:
    """Per series, the bins holding values that the panel leaves out: σ68 points without N_pairs ≥ 20 and an
    interval; for a readout also its ratio points left out while its σ68 point is drawn."""
    out = {}
    for s, k in enumerate(ctx.keys):
        rows = [{"bin": _bin_text(cr, b), "n": int(cr.cq.n[s, b]), "n_pairs": int(cr.cq.n_clusters[s, b]),
                 "why": _why_not(cr.sigma[k][b])}
                for b in range(N_BINS) if cr.cq.n[s, b] > 0 and not is_drawn(cr.sigma[k][b])]
        ratio_rows = []
        if k != ISO:
            ratio_rows = [{"bin": _bin_text(cr, b),
                           "why": ("no value: the isolated shower's σ68 is undefined or 0"
                                   if cr.ratio[k][b].value is None else _why_not(cr.ratio[k][b]))}
                          for b in range(N_BINS) if is_drawn(cr.sigma[k][b]) and not is_drawn(cr.ratio[k][b])]
        out[k] = {"sigma": rows, "ratio": ratio_rows}
    return out


def add_numbers(ctx: Context, nb: numbers.Numbers, record: dict | None = None) -> None:
    """The slide's numbers; ``record`` (``build``'s) adds the curves each panel cut at its top."""
    sname = ctx.sp.name
    symbol = SYMBOL[sname]
    for c, cr in enumerate(ctx.classes[:len(PANELS)]):
        cl = class_label(cr.lo, cr.hi)
        common = {"species": sname, "d_class": cr.key}
        nd = not_drawn(ctx, cr)
        for k in ctx.keys:
            rows = nd[k]["sigma"]
            nb.add(SLIDE, f"f6.{sname}.{cr.key}.{k}.not_drawn", f"{sname} {_label(ctx, k)}: bins not drawn, {cl}",
                   len(rows), definition=("5-GeV/c bins with values that the panel leaves out: fewer than 20 pairs, "
                                          "or no interval (too many undefined bootstrap replicates); they are left "
                                          "out of the fit and the box too. ratio_not_drawn: the readout's ratio "
                                          "points left out while its σ68 point is drawn (the isolated shower's σ68 "
                                          "has none there)."),
                   bins=rows, ratio_not_drawn=nd[k]["ratio"], series=k, **common)
        if record is not None:
            clipped_curve_numbers(nb, SLIDE, f"f6.{sname}.{cr.key}.clipped_curves",
                                  f"{sname} fits cut at the top, {cl}", record["panels"][c].get("clipped_curves", {}),
                                  **common)
    if record is not None:
        nb.add(SLIDE, f"f6.{sname}.box_overlap", f"{sname} points or fits under the excess boxes",
               len(record["box_hits"]), definition=("drawn points (marker and whisker) or fits that the boxes "
                                                    "still cover after the shared top was raised up to 12 times; "
                                                    "0 is the aim."), items=list(record["box_hits"]),
               raises=record["headroom_raises"], species=sname)
    for cr in ctx.classes:
        cl = class_label(cr.lo, cr.hi)
        base = f"f6.{sname}.{cr.key}"
        common = {"species": sname, "d_class": cr.key, "d_range_mm": [cr.lo, None if math.isinf(cr.hi) else cr.hi]}
        nb.add(SLIDE, f"{base}.n", f"{sname} two-shower slots, {cl}", cr.n_slots, n=cr.n_slots, n_pairs=cr.n_pairs,
               definition="shower slots (two per pair) whose pair separation D (" + D_DEFINITION + ") lies in the "
                          "class, with finite p > 0 and a visible deposit > 0, of pairs with both showers "
                          "contained.", **common)
        for r in ctx.readouts:
            name = LEGEND_LABEL[r]
            ex = cr.excess[r]
            defin = (f"median over the drawn 5-GeV/c bins from 5 to 70 GeV/c (at least 20 pairs and an interval) of "
                     f"σ68(p̂_split/p − 1) ÷ σ68(p̂_isolated/p − 1) − 1; p̂ = deposit / f, f the sampling "
                     f"fraction of contained single {sname}s (F1's, cross-fitted); pairs with both showers "
                     f"contained; two-way bootstrap over pairs and showers, paired across series and bins; a "
                     f"replicate with any of those bins undefined is undefined.")
            if ex is None:
                nb.add(SLIDE, f"{base}.{r}.excess", f"{sname} {name} excess vs single {symbol}, {cl}", None,
                       definition=defin, note="no bin from 5 to 70 GeV/c is drawn (20 pairs and an interval)",
                       bins_used=[], **common)
            else:
                nb.add(SLIDE, f"{base}.{r}.excess", f"{sname} {name} excess vs single {symbol}, {cl}", ex["est"],
                       unit="%", scale=100.0, definition=defin, bins_used=ex["bins"], n_bins=len(ex["bins"]),
                       min_ratio_minus_1=100 * ex["min"], max_ratio_minus_1=100 * ex["max"], **common)
            # the bias the σ68 alone hides
            sel = [b for b in range(N_BINS) if not cr.positions.in_training_edge()[b] and cr.bias[r][b].drawable]
            per_bin = {int(cr.positions.edges[b]): {"value": cr.bias[r][b].value, "lo": cr.bias[r][b].lo,
                                                    "hi": cr.bias[r][b].hi} for b in sel}
            med = float(np.median([cr.bias[r][b].value for b in sel])) if sel else None
            nb.add(SLIDE, f"{base}.{r}.bias_median", f"{sname} {name} median-response bias vs single {symbol}, {cl}",
                   med, unit="%", scale=100.0,
                   definition="median over the drawable bins from 5 to 70 GeV/c of median(p̂_split/p) − "
                              "median(p̂_isolated/p): the bias σ68 does not show. Per-bin values in per_bin "
                              "(lower edge GeV/c), with their paired two-way bootstrap intervals.",
                   per_bin=per_bin, n_bins=len(sel), **common)
            nb.add(SLIDE, f"{base}.{r}.lost", f"{sname} {name} slots with split deposit ≤ 0 (p̂ = 0), {cl}",
                   cr.lost[r], n=cr.n_slots, n_pairs=cr.n_pairs,
                   definition="shower slots the split left with no deposit: p̂ = 0, residual −1; they stay in σ68 "
                              "and are not dropped.", **common)
        for k in ctx.keys:
            fit = cr.fits[k]
            fb = f"{base}.{k}.fit"
            d = ("σ/E = a/√E ⊕ b through the drawable bins of 5–70 GeV/c, a², b² ≥ 0, weights se = c·ŷ/√N with "
                 "N in pairs (pooled c).")
            if fit is None:
                nb.add(SLIDE, fb, f"{sname} {_label(ctx, k)} fit, {cl}", None, definition=d,
                       note="no fit: fewer than two fittable bins", series=k, converged=False, **common)
                continue
            f = fit.fit
            fx = dict(series=k, held=list(fit.held), chi2=f.chi2, ndf=f.ndf, S=f.scale_factor, misfit=fit.misfit,
                      converged=fit.converged, bins=list(fit.bins), **common)
            note = ("misfit (S > 5): drawn faded. " if fit.misfit else "") + \
                   ("not converged: not drawn. " if not fit.converged else "") + \
                   (f"held terms: {', '.join(fit.held)}." if fit.held else "")
            nb.add(SLIDE, f"{fb}.a", f"{sname} {_label(ctx, k)} fit a, {cl}", 100 * fit.a, unit=" %·√GeV",
                   definition=d, note=note.strip(), se=None if fit.se_a is None else 100 * fit.se_a, **fx)
            nb.add(SLIDE, f"{fb}.b", f"{sname} {_label(ctx, k)} fit b, {cl}", 100 * fit.b, unit=" %", definition=d,
                   note=note.strip(), se=None if fit.se_b is None else 100 * fit.se_b, **fx)
            nb.add(SLIDE, f"{fb}.S", f"{sname} {_label(ctx, k)} fit PDG scale factor S, {cl}", f.scale_factor,
                   definition="S = sqrt(χ²/ν); S > 5 is a misfit.", **fx)
    nb.add(SLIDE, f"f6.{sname}.slots", f"{sname} F6 shower slots", int(ctx.keep.sum()), n=int(ctx.keep.sum()),
           n_pairs=int(np.unique(ctx.pair).size), n_pairs_all=ctx.sp.n_pairs,
           definition="slots with finite p > 0 and a visible deposit > 0 whose pair has both showers contained ("
                      + CUT + "); the others are left out of every figure.",
           dropped_nonpositive_p_or_deposit=ctx.n_dropped, dropped_not_contained=ctx.n_not_contained,
           sampling_fraction=ctx.sf.as_dict(), species=sname)


# ------------------------------------------------------------------------------------------------------- make --

def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers) -> list[Path]:
    out = Path(out_dir)
    ctx = prepare(sp)
    paths: list[Path] = []
    fig, rec = build(ctx)
    stem = f"f6_{sp.name}"
    paths += style.save(fig, out, stem)
    if rec["box_hits"]:
        msg = (f"the excess boxes still cover {', '.join(rec['box_hits'])} after {rec['headroom_raises']} raises of "
               "the shared top")
        style.LAYOUT_REPORT.setdefault(stem, []).append(msg)
        LOG.warning("%s: %s", stem, msg)
    paths += style.terms_table(table_rows(ctx), TABLE_COLUMNS, out, f"f6_{sp.name}_fit_terms",
                               title=f"{sp.name}, two showers: fitted σ/E = a/√E ⊕ b")
    add_numbers(ctx, nb, rec)
    return paths
