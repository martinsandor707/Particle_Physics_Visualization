"""F1, slide 6 (left): σ/E against p for the three networks and the energy sum, for contained and leaking showers.

**Why two columns** (Novitzky, 2026-12-12: why does the energy sum's σ/E rise with p?). 36% of the test showers have
their true axis leave the calorimeter through its outer side (``containment``), at every p. A hadron that leaks loses
energy, the sum's low tail grows with p, and its σ68 with it. So F1 draws the showers whose axis stays inside the active
area at every layer (*contained*) and the rest (*leaking*) side by side; the network beats the sum in both.

Three figures per species, plus a companion table of the fitted terms:

- ``f1_<species>``: two columns, contained and leaking. Top, σ68(p̂/p − 1) in % with capped 95% whiskers (exact
  bootstrap over the de-duplicated single showers of the column); bottom, each network's σ68 divided by the energy
  sum's, with a paired bootstrap interval. The top panels have their own y ranges (a leaking sum reaches 3× a contained
  one); the ratio panels share theirs;
- ``f1_<species>_vs_literature``: the contained showers alone; bottom, σ68 divided by the species' literature curve
  at each bin's position (the curve has no reported interval, so the ratio's interval is the σ68 interval over it);
- ``f1_<species>_fit_terms``: the terms of every fit on the contained showers (never in the plot area or the legend).

**Series.** The three networks, labelled with their method ("network, 60 layers"); the energy sum divided by the
sampling fraction (``singles.sf_calibration``: one f per species, the median of E_vis/p over the contained showers,
cross-fitted), the no-ML baseline every ratio divides by, with its fit; Tamás's calibrated energy sum (his ``evis``
rule, as slide 6's right side uses), grey open circles with no fit; the literature curve. Fits a/√E ⊕ b are drawn on
the contained column only, over 5–70 GeV/c: a leaking shower's resolution is set by what it loses, not by sampling.
A misfit is drawn faded (alpha 0.35), a fit that did not converge is not drawn. The numbers are those of
:mod:`singles`, so F6 and F7 quote the same ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D

from . import aggregates, containment, numbers, singles, stats, style

SLIDE = "6"
RANGES = ((0.0, 80.0), (5.0, 80.0), (5.0, 70.0))
SUBSETS = singles.SUBSETS
SUBSET_TITLE = {"contained": "Contained", "leaking": "Leaking"}
SUBSET_RULE = ("contained: the true shower axis stays inside the active area at all 60 layers; leaking: it leaves "
               "through the side")
#: The figure's own line saying what the columns are (two lines at 11 pt across the half-slide figure).
DEFINITION = ("Contained: the true shower axis stays inside the active area at all\n"
              "60 layers. Leaking: it leaves through the side.")
SERIES_ORDER = ("60", "hw1", "epic7", "sf", "sum")
FIT_KEYS = ("60", "hw1", "epic7", "sf")
RATIO_DEN = "sf"
TABLE_SERIES = ("sf", "60", "hw1", "epic7")
#: Tamás's validation targets (300k showers, all of them), sigma68 in %, 0-80 GeV/c.
REFERENCE = {
    "proton": {"sum": 19.39, "60": 7.68, "hw1": 8.36, "epic7": 8.61},
    "pion": {"sum": 19.05, "60": 8.10, "hw1": 8.71, "epic7": 8.92},
    "electron": {"sum": 7.90, "60": 4.41, "hw1": 4.84, "epic7": 5.36},
}
FIT_ALPHA_MISFIT = 0.35
SUM_MARKER_SIZE = 4.2
TAMAS_MARKER_SIZE = 4.6
TOP_LABEL = "σ68(p̂/p − 1) (%)"
HEIGHT_RATIOS = [1.8, 1]
FIT_E_LO, FIT_E_HI = 5.0, 70.0
#: Legend labels too long for half a slide are broken here.
LEGEND_LABEL = {"sf": "energy sum ÷ sampling\nfraction (no ML)", "sum": "energy sum, Tamás's\ncalibration (no ML)"}


def _style(key: str) -> style.SeriesStyle:
    if key == "sf":
        return style.SF_STYLE
    return style.SUM_STYLE if key == "sum" else style.READOUT_STYLE[key]


def _label(key: str) -> str:
    return _style(key).label if key in ("sf", "sum") else style.network_label(key)


def _code(key: str) -> int:
    return singles.SERIES_CODE[key]


@dataclass
class Context:
    sp: aggregates.Species
    ss: singles.SingleShowers
    cf: stats.CrossFit
    sf: stats.SamplingFraction
    res: dict
    keys: tuple[str, ...]
    masks: dict             # subset -> mask over ss
    positions: dict         # subset -> stats.BinPositions
    per_bin: dict           # subset -> key -> list[Resolution]
    fits: dict              # key -> ResolutionFit (contained showers)
    ratio_sf: dict          # subset -> network key -> list[Estimate] (σ68 ÷ the SF sum's, paired)
    n_bins: int


def prepare(sp: aggregates.Species) -> Context:
    ss = singles.single_showers(sp)
    cf = singles.calibration(ss)
    sf = singles.sf_calibration(ss)
    res = singles.energy_residuals(ss, cf, sf)
    n_bins = len(stats.P_EDGES) - 1
    keys = tuple(ss.readouts) + ("sf", "sum")
    masks = {s: singles.subset_mask(ss, s) for s in SUBSETS}
    positions, pb, ratio = {}, {}, {}
    for s in SUBSETS:
        m = masks[s]
        positions[s] = stats.bin_positions(ss.p[m], ss.bins[m])
        pb[s] = {k: singles.per_bin(res[k], ss.bins, n_bins, _code(k), s, m) for k in keys}
        rk = tuple(ss.readouts) + (RATIO_DEN,)
        cq = stats.cluster_quantiles([res[k][m] for k in rk], cluster=np.arange(int(m.sum())), bins=ss.bins[m],
                                     n_bins=n_bins, probs=stats.RESOLUTION_PROBS,
                                     seed=(42, 6, singles.SUBSET_CODE[s]))
        pt, reps = cq.sigma68_arrays()
        di = rk.index(RATIO_DEN)
        ratio[s] = {k: [stats.ratio_estimate(pt[i, b], reps[i, b], pt[di, b], reps[di, b], int(cq.n[i, b]), cq.method)
                        for b in range(n_bins)] for i, k in enumerate(ss.readouts)}
    pc = positions["contained"]
    use = ~pc.in_training_edge()
    fits = {k: stats.fit_resolution(pc.x_fit, [r.sigma68 for r in pb["contained"][k]], use=use) for k in FIT_KEYS}
    return Context(sp, ss, cf, sf, res, keys, masks, positions, pb, fits, ratio, n_bins)


# ---------------------------------------------------------------------------------------------------- drawing --

def _points(pos: stats.BinPositions, ests, i: int, n: int, scale: float = 100.0, den=None):
    """x (dodged), y, lo, hi of the drawable bins, the bins' indices and those not drawn."""
    e = pos.e
    xs, ys, los, his, drawn, skipped = [], [], [], [], [], []
    for b, est in enumerate(ests):
        if not (est.drawable and np.isfinite(e[b]) and est.lo is not None and est.hi is not None):
            skipped.append(b)
            continue
        d = 1.0 if den is None else float(den[b])
        xs.append(e[b] + style.dodge(i, n))
        ys.append(est.value * scale / d)
        los.append(est.lo * scale / d)
        his.append(est.hi * scale / d)
        drawn.append(b)
    return (np.array(xs), np.array(ys), np.array(los), np.array(his), drawn, skipped)


def _errorbar(ax, key: str, x, y, lo, hi) -> None:
    if x.size == 0:
        return
    st = _style(key)
    yerr = np.vstack([np.maximum(y - lo, 0), np.maximum(hi - y, 0)])
    if key == "sf":
        ax.errorbar(x, y, yerr=yerr, fmt="o", color=st.colour, markersize=SUM_MARKER_SIZE, elinewidth=1.3,
                    capsize=3, linestyle="none", zorder=3)
    elif key == "sum":
        ax.errorbar(x, y, yerr=yerr, fmt="o", color=st.colour, markerfacecolor="white", markeredgewidth=1.2,
                    markersize=TAMAS_MARKER_SIZE, elinewidth=1.1, capsize=2.5, linestyle="none", zorder=3)
    else:
        ax.errorbar(x, y, yerr=yerr, fmt=st.marker, color=st.colour, markersize=6.0 if st.marker != "D" else 5.2,
                    elinewidth=1.3, capsize=3, linestyle="none", zorder=4)


def fit_span(fit: stats.ResolutionFit, e_pos) -> tuple[float, float] | None:
    """The energies a fit is drawn over: from its first fitted bin's position to its last (no extrapolation)."""
    e = np.asarray(e_pos, dtype=np.float64)[sorted(fit.bins)]
    e = e[np.isfinite(e)]
    return (float(e.min()), float(e.max())) if e.size else None


def _draw_fit(ax, st: style.SeriesStyle, fit: stats.ResolutionFit | None, e_pos) -> dict:
    """Draw a fit over its fitted bins' span (``e_pos``: the bins' positions). Returns {"state": 'drawn' | 'faded' |
    'none' (no fit) | 'not converged', "x", "y" (the drawn curve, in %; empty when not drawn), "colour"}."""
    out = {"state": "none", "x": np.zeros(0), "y": np.zeros(0), "colour": st.colour}
    if fit is None:
        return out
    if not fit.converged:
        out["state"] = "not converged"
        return out
    span = fit_span(fit, e_pos)
    if span is None:
        return out
    e = np.linspace(span[0], span[1], 200)
    y = fit.predict(e) * 100.0
    ax.plot(e, y, color=st.colour, linestyle=st.linestyle if st.linestyle != "none" else "-", linewidth=1.1,
            alpha=FIT_ALPHA_MISFIT if fit.misfit else 1.0, zorder=2)
    out.update(state="faded" if fit.misfit else "drawn", x=e, y=y)
    return out


def clipped_curve_numbers(nb: numbers.Numbers, slide: str, key: str, label: str, clipped: dict, **extra) -> None:
    """The count of drawn curves a panel cuts at its top (``mark_curves``), with each one's true peak."""
    nb.add(slide, key, label, len(clipped),
           definition=("drawn curves (fits over their fitted bins, the literature curve) that rise above the panel's "
                       "top, which the drawable points' whiskers set: each is cut at the top edge and marked with a "
                       "caret where it meets it, since a curve never sets the range. Per curve: its peak (%) and the "
                       "p (GeV/c) where it lies above the top."),
           curves={name: {"peak": info["peak"], "p_at_peak": info["x_peak"], "p_above_top": info["x_over"]}
                   for name, info in clipped.items()},
           **extra)


def mark_curves(ax, curves: dict, top: float) -> dict:
    """Carets where the drawn curves (name -> {"x", "y", "colour"}) leave the top; the clipped ones' facts by name."""
    out = {}
    for name, c in curves.items():
        if len(c["x"]):
            info = style.mark_curve_clipped(ax, c["x"], c["y"], top, c["colour"])
            if info is not None:
                out[name] = info
    return out


def _legend(fig, lit: style.Literature, species: str, *, with_tamas: bool = True, ncol: int = 2) -> None:
    handles, labels = [], []
    for k in SERIES_ORDER:
        if k == "sum" and not with_tamas:
            continue
        st = _style(k)
        if k == "sf":
            h = Line2D([], [], color=st.colour, linestyle="--", linewidth=1.3, marker="o", markersize=SUM_MARKER_SIZE)
        elif k == "sum":
            h = Line2D([], [], color=st.colour, linestyle="none", marker="o", markerfacecolor="white",
                       markeredgewidth=1.2, markersize=TAMAS_MARKER_SIZE)
        else:
            h = Line2D([], [], color=st.colour, linestyle=st.linestyle, linewidth=1.3, marker=st.marker, markersize=6)
        handles.append(h)
        labels.append(LEGEND_LABEL.get(k, _label(k)))
    handles += [style.literature_handle(lit, species), style.training_edge_handle()]
    labels += [h.get_label() for h in handles[-2:]]
    style.legend_below(fig, handles, labels, ncol=ncol)


def _top(ctx: Context, ax, subset: str, record: dict, *, fits: bool) -> float:
    keys = ctx.keys
    n = len(keys)
    pos = ctx.positions[subset]
    peak = 0.0
    record["series"], record["fits"] = {}, {}
    for i, k in enumerate(keys):
        x, y, lo, hi, drawn, skipped = _points(pos, [r.sigma68 for r in ctx.per_bin[subset][k]], i, n)
        _errorbar(ax, k, x, y, lo, hi)
        if hi.size:
            peak = max(peak, float(hi.max()))
        record["series"][k] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
        if fits and k in ctx.fits:
            record["fits"][k] = _draw_fit(ax, _style(k), ctx.fits[k], pos.e)
    lit = style.literature_of(ctx.sp.name)
    lx, ly = style.draw_literature(ax, lit, 5.0, 80.0, label_end=False)
    record["literature"] = {"x": lx, "y": ly, "colour": style.INK}
    return style.nice_top(peak)


def _curves(record: dict) -> dict:
    """The top panel's drawn curves by name: each fit (``fit:<series>``) and the literature curve."""
    out = {f"fit:{k}": v for k, v in record["fits"].items() if len(v["x"])}
    out["literature"] = record["literature"]
    return out


def _ratio(ctx: Context, ax, subset: str, record: dict) -> float:
    peak = 0.0
    record["ratio"] = {}
    for k in ctx.ss.readouts:
        # The top panel's dodge, so a readout sits at the same p in both panels.
        x, y, lo, hi, drawn, skipped = _points(ctx.positions[subset], ctx.ratio_sf[subset][k], ctx.keys.index(k),
                                               len(ctx.keys), scale=1.0)
        _errorbar(ax, k, x, y, lo, hi)
        if hi.size:
            peak = max(peak, float(hi.max()))
        record["ratio"][k] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
    return peak


def _frame(ax, *, xlabel: bool) -> None:
    style.training_edge(ax)
    ax.set_xlim(0, 80)
    ax.set_xticks(range(0, 81, 20))
    if xlabel:
        ax.set_xlabel("p [GeV/c]")


def build_main(ctx: Context):
    fig, axes = style.new_figure(style.F1_SIZE, nrows=2, ncols=2, sharex=True,
                                 gridspec_kw={"height_ratios": HEIGHT_RATIOS})
    record = {"kind": "main", "species": ctx.sp.name, "columns": {}}
    ratio_peak = 0.0
    n_all = ctx.ss.n
    for j, s in enumerate(SUBSETS):
        top, bot = axes[0, j], axes[1, j]
        rec = {}
        top_y = _top(ctx, top, s, rec, fits=(s == "contained"))
        ratio_peak = max(ratio_peak, _ratio(ctx, bot, s, rec))
        top.set_ylim(0, top_y)
        share = float(ctx.masks[s].sum()) / n_all if n_all else 0.0
        top.set_title(f"{SUBSET_TITLE[s]} ({100 * share:.0f}%)", fontsize=style.LABEL_PT)
        rec.update(top_ylim=top.get_ylim(), clipped_curves=mark_curves(top, _curves(rec), top_y), share=share)
        record["columns"][s] = rec
        for ax in (top, bot):
            _frame(ax, xlabel=ax is bot)
        bot.axhline(1.0, color=style.INK2, linewidth=0.9, zorder=1)
    bot_y = style.ratio_top(ratio_peak)
    for j, s in enumerate(SUBSETS):
        axes[1, j].set_ylim(0, bot_y)
        record["columns"][s]["bottom_ylim"] = axes[1, j].get_ylim()
    axes[0, 0].set_ylabel(TOP_LABEL)
    axes[1, 0].set_ylabel("Ratio to\nenergy sum ÷ SF")
    fig.align_ylabels(axes[:, 0])
    fig.suptitle(DEFINITION, x=0.01, ha="left", fontsize=style.TICK_PT, color=style.INK2)
    _legend(fig, style.literature_of(ctx.sp.name), ctx.sp.name)
    return fig, record


def build_vs_literature(ctx: Context):
    lit = style.literature_of(ctx.sp.name)
    fig, (top, bot) = style.new_figure(style.F1_SIZE, nrows=2, sharex=True,
                                       gridspec_kw={"height_ratios": HEIGHT_RATIOS})
    s = "contained"
    record = {"kind": "vs_literature", "species": ctx.sp.name, "subset": s}
    top_y = _top(ctx, top, s, record, fits=True)
    pos = ctx.positions[s]
    curve = lit.sigma_over_e(pos.e)          # fraction, at each bin's position
    peak, record["ratio"] = 0.0, {}
    for i, k in enumerate(ctx.keys):
        x, y, lo, hi, drawn, skipped = _points(pos, [r.sigma68 for r in ctx.per_bin[s][k]], i, len(ctx.keys),
                                               scale=1.0, den=curve)
        _errorbar(bot, k, x, y, lo, hi)
        if hi.size:
            peak = max(peak, float(hi.max()))
        record["ratio"][k] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
    top.set_ylim(0, top_y)
    top.set_title(f"{SUBSET_TITLE[s]} showers ({100 * float(ctx.masks[s].mean()):.0f}%)", fontsize=style.LABEL_PT)
    fig.suptitle(DEFINITION, x=0.01, ha="left", fontsize=style.TICK_PT, color=style.INK2)
    bot.set_ylim(0, style.ratio_top(peak))
    for ax in (top, bot):
        _frame(ax, xlabel=ax is bot)
    bot.axhline(1.0, color=style.INK2, linewidth=0.9, zorder=1)
    top.set_ylabel(TOP_LABEL)
    bot.set_ylabel(f"Ratio to\n{lit.label} curve")
    fig.align_ylabels([top, bot])
    record.update(top_ylim=top.get_ylim(), bottom_ylim=bot.get_ylim(),
                  clipped_curves=mark_curves(top, _curves(record), top_y))
    _legend(fig, lit, ctx.sp.name)
    return fig, record


# ------------------------------------------------------------------------------------------------------ table --

def _ranges_text(ctx: Context, fit: stats.ResolutionFit | None) -> str:
    if fit is None:
        return "–"
    edges = ctx.positions["contained"].edges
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


def _pm(v: float, se: float | None, nd: int = 2) -> str:
    return style.num(v, nd) if se is None else f"{style.num(v, nd)} ± {style.num(se, nd)}"


def table_rows(ctx: Context) -> list[list[str]]:
    rows = []
    for k in TABLE_SERIES:
        fit = ctx.fits[k]
        label = _label(k)
        if fit is None or not fit.converged:
            reason = "no fit" if fit is None else "did not converge"
            rows.append([label, "–", "–", "–", "–", reason, _ranges_text(ctx, fit)])
            continue
        f = fit.fit
        a = "0 (held)" if "a" in fit.held else _pm(100 * fit.a, None if fit.se_a is None else 100 * fit.se_a)
        b = "0 (held)" if "b" in fit.held else _pm(100 * fit.b, None if fit.se_b is None else 100 * fit.se_b)
        chi = style.num(f.chi2 / f.ndf, 2) if f.ndf and f.ndf > 0 else "–"
        rows.append([label, a, b, chi, style.num(f.scale_factor, 2), "misfit" if fit.misfit else "no",
                     _ranges_text(ctx, fit)])
    return rows


TABLE_COLUMNS = ["series", "a (%·√GeV)", "b (%)", "χ²/ν", "S", "misfit", "bins (GeV/c)"]


# ---------------------------------------------------------------------------------------------------- numbers --

def _subset_numbers(ctx: Context, nb: numbers.Numbers, subset: str | None) -> None:
    """σ68, the median and the gains over the slide's ranges, of all showers (``subset`` None) or of one subset."""
    sp, ss, res = ctx.sp, ctx.ss, ctx.res
    sname = sp.name
    m = singles.subset_mask(ss, subset)
    sub = "" if subset is None else f"{subset}."
    sub_label = "" if subset is None else f" ({subset} showers)"
    sigma_def = ("σ68 of p̂/p − 1 over the de-duplicated single showers" + ("" if subset is None else
                 f", {subset} ones only ({SUBSET_RULE})") + ", σ68 = (q84 − q16)/2 (type-7)")
    ref = REFERENCE.get(sname, {}) if subset is None else {}
    ids = ("sf", "sum") + tuple(ss.readouts)
    for k in ids:
        for lo, hi in RANGES:
            r = (singles.over_range(res[k], ss.p, lo, hi, _code(k)) if subset is None
                 else singles.over_range(res[k], ss.p, lo, hi, _code(k), subset, m))
            tag = f"{sname}.{sub}{k}.{lo:g}-{hi:g}"
            extra = {"species": sname, "series": k, "p_range": [lo, hi], "subset": subset or "all"}
            if (lo, hi) == (0.0, 80.0) and k in ref:
                extra["reference"] = ref[k]
                extra["reference_source"] = "Tamás, 300k showers"
            nb.add(SLIDE, f"sigma68.{tag}", f"{sname} {_label(k)} σ68{sub_label}, {lo:g}–{hi:g} GeV/c", r.sigma68,
                   unit="%", scale=100.0, definition=sigma_def + f", {lo:g} ≤ p ≤ {hi:g} GeV/c.", **extra)
            nb.add(SLIDE, f"median.{tag}", f"{sname} {_label(k)} median response{sub_label}, {lo:g}–{hi:g} GeV/c",
                   r.median, unit="%", scale=100.0,
                   definition="median(p̂/p) − 1, the bias σ68 does not show, over the same showers.", **extra)
    for lo, hi in RANGES:
        sel = (ss.p >= lo) & (ss.p <= hi) & m
        bins = np.where(sel, 0, -1)
        seed = (42, 6, int(lo), int(hi)) + (() if subset is None else (singles.SUBSET_CODE[subset],))
        cq = stats.cluster_quantiles([res[k] for k in ids], cluster=np.arange(ss.n), bins=bins, n_bins=1,
                                     probs=stats.RESOLUTION_PROBS, seed=seed)
        pt, reps = cq.sigma68_arrays()
        for den in ("sf", "sum"):
            di = ids.index(den)
            for i, k in enumerate(ids):
                if k in ("sf", "sum"):
                    continue
                g = stats.ratio_estimate(pt[di, 0], reps[di, 0], pt[i, 0], reps[i, 0], int(cq.n[i, 0]), cq.method)
                key = f"gain.{sname}.{sub}{k}.{lo:g}-{hi:g}" if den == "sum" else \
                    f"gain_sf.{sname}.{sub}{k}.{lo:g}-{hi:g}"
                nb.add(SLIDE, key, f"{sname} gain of {_label(k)} over {_label(den)}{sub_label}, {lo:g}–{hi:g} GeV/c",
                       g, definition=f"σ68({_label(den)}) / σ68(network) over the same showers; above 1 the "
                                     "network is sharper. Paired bootstrap over showers.",
                       species=sname, series=k, p_range=[lo, hi], subset=subset or "all", baseline=den)


def add_numbers(ctx: Context, nb: numbers.Numbers, record: dict | None = None) -> None:
    sp, ss = ctx.sp, ctx.ss
    sname = sp.name
    for subset in (None,) + SUBSETS:
        _subset_numbers(ctx, nb, subset)
    # leaking share per bin, and the face that decided it
    face = containment.face_for(sp.root.parent)
    nb.add(SLIDE, f"leaking_share.{sname}", f"{sname} share of leaking showers", 1.0 - float(ss.contained.mean()),
           unit="%", scale=100.0, definition=SUBSET_RULE + ". Over the de-duplicated single showers.",
           per_bin={f"{stats.P_EDGES[b]:g}-{stats.P_EDGES[b + 1]:g}":
                    (None if not np.any(ss.bins == b) else float(1.0 - ss.contained[ss.bins == b].mean()))
                    for b in range(ctx.n_bins)},
           contained=int(ss.contained.sum()), leaking=int((~ss.contained).sum()), species=sname,
           face_cells=face.n_cells, face_source=face.source)
    nb.add(SLIDE, f"sampling_fraction.{sname}", f"{sname} sampling fraction (median E_vis/p, contained)",
           float(np.mean(ctx.sf.f)), unit="%", scale=100.0,
           definition="f = median(E_vis/p) over each fold's contained de-duplicated single showers; p̂ = E_vis/f, "
                      "each shower calibrated by the fold it is not in. The value is the folds' mean.",
           sampling_fraction=ctx.sf.as_dict(), species=sname)
    # fits (contained)
    for k in FIT_KEYS:
        fit = ctx.fits[k]
        base = f"{sname}.contained.{k}"
        d = ("σ/E = a/√E ⊕ b, a² and b² ≥ 0, fitted in (σ/E)² against 1/E through the drawable 5-GeV/c bins "
             "below 70 GeV/c of the contained showers, weights se = c·ŷ/√N (pooled c).")
        if fit is None:
            nb.add(SLIDE, f"fit.{base}", f"{sname} {_label(k)} fit (contained)", None, definition=d,
                   note="no fit: fewer than two fittable bins (or no feasible face)", series=k, converged=False)
            continue
        f = fit.fit
        common = dict(series=k, species=sname, subset="contained", held=list(fit.held), chi2=f.chi2, ndf=f.ndf,
                      S=f.scale_factor, misfit=fit.misfit, converged=fit.converged, bins=list(fit.bins))
        note = ("misfit (S > 5): drawn faded. " if fit.misfit else "") + \
               ("not converged: not drawn. " if not fit.converged else "") + \
               (f"held terms: {', '.join(fit.held)}." if fit.held else "")
        nb.add(SLIDE, f"fit.{base}.a", f"{sname} {_label(k)} fit a (contained)", 100 * fit.a, unit=" %·√GeV",
               definition=d, note=note.strip(), se=None if fit.se_a is None else 100 * fit.se_a, **common)
        nb.add(SLIDE, f"fit.{base}.b", f"{sname} {_label(k)} fit b (contained)", 100 * fit.b, unit=" %",
               definition=d, note=note.strip(), se=None if fit.se_b is None else 100 * fit.se_b, **common)
        nb.add(SLIDE, f"fit.{base}.S", f"{sname} {_label(k)} fit PDG scale factor S (contained)", f.scale_factor,
               definition="S = sqrt(χ²/ν); S > 5 is a misfit.", **common)
    # disclosures
    for s in SUBSETS:
        for k in ctx.keys:
            skipped = [b for b, r in enumerate(ctx.per_bin[s][k]) if not r.sigma68.drawable]
            nb.add(SLIDE, f"not_drawn.{sname}.{s}.{k}", f"{sname} {_label(k)} ({s}): bins not drawn", len(skipped),
                   definition="5-GeV/c bins with N < 20 (or none), left out of the plot, the fit and the ratio.",
                   bins=skipped, species=sname, subset=s)
    lo_t, hi_t = ctx.cf.tails(ss.e_vis, ss.fold)
    nb.add(SLIDE, f"calibration.{sname}", f"{sname} Tamás's calibrated sum: showers on the slope-1 continuation",
           lo_t + hi_t, definition="Tamás's evis rule, cross-fitted on two folds of the de-duplicated test showers: "
           "each shower is calibrated by the fold it is not in. Showers beyond the end bins' medians use slope 1.",
           below=lo_t, above=hi_t, calibration=ctx.cf.as_dict(), species=sname)
    nb.add(SLIDE, f"dedup.{sname}", f"{sname} de-duplicated single showers", ss.n,
           definition="showers de-duplicated by (p, θ, φ) across pairs (one network prediction each).",
           info=ss.info, species=sname)
    nb.add(SLIDE, f"dodge.{sname}", f"{sname} marker dodge", style.DODGE_GEV, unit=" GeV/c",
           definition="markers of different series are offset by ±0.6 GeV/c along p; fits use the exact bin "
                      "positions ⟨1/√p⟩⁻² of the column's showers.", species=sname)
    nb.add(SLIDE, f"literature_ratio.{sname}", f"{sname} σ/E ÷ literature curve", None,
           note="no interval reported for the literature curve; the ratio's interval is the σ68 interval divided "
                "by the curve value at the bin's position. Contained showers only.", species=sname)


# ------------------------------------------------------------------------------------------------------- make --

def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers) -> list[Path]:
    out = Path(out_dir)
    ctx = prepare(sp)
    paths: list[Path] = []
    fig, rec = build_main(ctx)
    paths += style.save(fig, out, f"f1_{sp.name}")
    clipped = {f"{s}:{name}": info for s, c in rec["columns"].items() for name, info in c["clipped_curves"].items()}
    fig, rec2 = build_vs_literature(ctx)
    paths += style.save(fig, out, f"f1_{sp.name}_vs_literature")
    clipped.update({f"vs_literature:{name}": info for name, info in rec2["clipped_curves"].items()})
    paths += style.terms_table(table_rows(ctx), TABLE_COLUMNS, out, f"f1_{sp.name}_fit_terms",
                               title=f"{sp.name}, contained showers: fitted σ/E = a/√E ⊕ b")
    add_numbers(ctx, nb)
    clipped_curve_numbers(nb, SLIDE, f"clipped_curves.{sp.name}", f"{sp.name}: curves cut at the top of a σ68 "
                          "panel (both F1 variants)", clipped, species=sp.name)
    return paths
