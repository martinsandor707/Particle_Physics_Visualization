"""F1, slide 6 (left): sigma/E against p for the three networks and the calibrated energy sum.

Two figures per species, plus a companion table of the fitted terms:

- ``f1_<species>``: top, sigma68(p_hat/p - 1) in % with capped 95% whiskers (exact bootstrap over the de-duplicated
  single showers) and each series' constrained a/sqrt(E) (+) b fit over 5-70 GeV/c; bottom, each network's sigma68
  divided by the energy sum's, with a paired bootstrap interval;
- ``f1_<species>_vs_literature``: the same top panel; bottom, sigma68 divided by the species' literature curve at each
  bin's position (the curve has no reported interval, so the ratio's interval is the sigma68 interval over the curve);
- ``f1_<species>_fit_terms``: the terms of every fit (never in the plot area or the legend).

Encoding. Networks: marker (READOUT_STYLE) with a capped whisker, no line between points. The energy sum: a small
grey dot with its whisker and a dashed fit, as the deck's "visible energy only" series. The fit curves are thin, in
the series' colour, over 5-70 GeV/c only; a misfit is drawn faded (alpha 0.35), a fit that did not converge is not
drawn. The literature curve is named in the legend with its equation, not by a label in the plot. The numbers are
those of :mod:`singles`, so F6 and F7 quote the same ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D

from . import aggregates, numbers, singles, stats, style

SLIDE = "6"
RANGES = ((0.0, 80.0), (5.0, 80.0), (5.0, 70.0))
SERIES_ORDER = ("60", "hw1", "epic7", "sum")
TABLE_SERIES = ("sum", "60", "hw1", "epic7")
#: Tamás's validation targets (300k showers), sigma68 in %, 0-80 GeV/c.
REFERENCE = {
    "proton": {"sum": 19.39, "60": 7.68, "hw1": 8.36, "epic7": 8.61},
    "pion": {"sum": 19.05, "60": 8.10, "hw1": 8.71, "epic7": 8.92},
    "electron": {"sum": 7.90, "60": 4.41, "hw1": 4.84, "epic7": 5.36},
}
FIT_ALPHA_MISFIT = 0.35
SUM_MARKER, SUM_MARKER_SIZE = "o", 4.2
#: Each y label fits its own panel's height (a longer one ran into the other panel's label).
TOP_LABEL = "σ68(p̂/p − 1) (%)"
HEIGHT_RATIOS = [1.8, 1]
FIT_E_LO, FIT_E_HI = 5.0, 70.0


def _style(key: str) -> style.SeriesStyle:
    return style.SUM_STYLE if key == "sum" else style.READOUT_STYLE[key]


def _code(key: str) -> int:
    return singles.SERIES_CODE[key]


@dataclass
class Context:
    sp: aggregates.Species
    ss: singles.SingleShowers
    cf: stats.CrossFit
    res: dict
    keys: tuple[str, ...]
    per_bin: dict
    fits: dict
    ratio_sum: dict       # network key -> list[Estimate] (σ68 ÷ energy sum, paired)
    n_bins: int


def prepare(sp: aggregates.Species) -> Context:
    ss = singles.single_showers(sp)
    cf = singles.calibration(ss)
    res = singles.energy_residuals(ss, cf)
    n_bins = len(stats.P_EDGES) - 1
    keys = tuple(ss.readouts) + ("sum",)
    pb = {k: singles.per_bin(res[k], ss.bins, n_bins, _code(k)) for k in keys}
    use = ~ss.positions.in_training_edge()
    fits = {k: stats.fit_resolution(ss.positions.x_fit, [r.sigma68 for r in pb[k]], use=use) for k in keys}
    cq = stats.cluster_quantiles([res[k] for k in keys], cluster=np.arange(ss.n), bins=ss.bins, n_bins=n_bins,
                                 probs=stats.RESOLUTION_PROBS, seed=(42, 6))
    pt, reps = cq.sigma68_arrays()
    si = keys.index("sum")
    ratio = {}
    for i, k in enumerate(keys):
        if k == "sum":
            continue
        ratio[k] = [stats.ratio_estimate(pt[i, b], reps[i, b], pt[si, b], reps[si, b], int(cq.n[i, b]), cq.method)
                    for b in range(n_bins)]
    return Context(sp, ss, cf, res, keys, pb, fits, ratio, n_bins)


# ---------------------------------------------------------------------------------------------------- drawing --

def _points(ctx: Context, ests, i: int, n: int, scale: float = 100.0, den=None):
    """x (dodged), y, lo, hi of the drawable bins, the bins' indices and those not drawn."""
    e = ctx.ss.positions.e
    xs, ys, los, his, drawn, skipped = [], [], [], [], [], []
    for b, est in enumerate(ests):
        if not (est.drawable and np.isfinite(e[b])):
            skipped.append(b)
            continue
        d = 1.0 if den is None else float(den[b])
        xs.append(e[b] + style.dodge(i, n))
        ys.append(est.value * scale / d)
        los.append(est.lo * scale / d)
        his.append(est.hi * scale / d)
        drawn.append(b)
    return (np.array(xs), np.array(ys), np.array(los), np.array(his), drawn, skipped)


def _errorbar(ax, st: style.SeriesStyle, x, y, lo, hi, is_sum: bool) -> None:
    if x.size == 0:
        return
    yerr = np.vstack([np.maximum(y - lo, 0), np.maximum(hi - y, 0)])
    if is_sum:
        ax.errorbar(x, y, yerr=yerr, fmt=SUM_MARKER, color=st.colour, markersize=SUM_MARKER_SIZE, elinewidth=1.3,
                    capsize=3, linestyle="none", zorder=3)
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
    ax.plot(e, y, color=st.colour, linestyle=st.linestyle, linewidth=1.1,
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


def _finish_axes(top, bot, top_label: str, bot_label: str, top_ylim: float, bot_ylim: float) -> None:
    for ax in (top, bot):
        style.training_edge(ax)
        ax.set_xlim(0, 80)
        ax.set_xticks(range(0, 81, 10))
    top.set_ylim(0, top_ylim)
    top.set_ylabel(top_label)
    bot.set_ylim(0, bot_ylim)
    bot.set_ylabel(bot_label)
    bot.set_xlabel("p [GeV/c]")
    bot.axhline(1.0, color=style.INK2, linewidth=0.9, zorder=1)
    top.figure.align_ylabels([top, bot])


def _legend(fig, lit: style.Literature) -> None:
    handles, labels = [], []
    for k in SERIES_ORDER:
        st = _style(k)
        h = Line2D([], [], color=st.colour, linestyle=st.linestyle, linewidth=1.3,
                   marker=SUM_MARKER if k == "sum" else st.marker,
                   markersize=SUM_MARKER_SIZE if k == "sum" else 6)
        handles.append(h)
        labels.append(st.label)
    handles += [style.literature_handle(lit), style.training_edge_handle()]
    labels += [h.get_label() for h in handles[-2:]]
    style.legend_below(fig, handles, labels, ncol=2)


def _top(ctx: Context, ax, record: dict) -> float:
    keys = ctx.keys
    n = len(keys)
    peak = 0.0
    record["series"], record["fits"] = {}, {}
    for i, k in enumerate(keys):
        st = _style(k)
        x, y, lo, hi, drawn, skipped = _points(ctx, [r.sigma68 for r in ctx.per_bin[k]], i, n)
        _errorbar(ax, st, x, y, lo, hi, k == "sum")
        if hi.size:
            peak = max(peak, float(hi.max()))
        record["series"][k] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
        record["fits"][k] = _draw_fit(ax, st, ctx.fits[k], ctx.ss.positions.e)
    lit = style.LITERATURE[style.SPECIES_LITERATURE[ctx.sp.name]]
    # Named in the legend with its equation: an end label had to float away from the curve to clear the whiskers.
    lx, ly = style.draw_literature(ax, lit, 5.0, 80.0, label_end=False)
    record["literature"] = {"x": lx, "y": ly, "colour": style.INK}
    return style.nice_top(peak)


def _curves(record: dict) -> dict:
    """The top panel's drawn curves by name: each fit (``fit:<series>``) and the literature curve."""
    out = {f"fit:{k}": v for k, v in record["fits"].items() if len(v["x"])}
    out["literature"] = record["literature"]
    return out


def build_main(ctx: Context):
    ss = ctx.ss
    fig, (top, bot) = style.new_figure(style.HALF, nrows=2, sharex=True, gridspec_kw={"height_ratios": HEIGHT_RATIOS})
    record = {"kind": "main", "species": ctx.sp.name}
    top_y = _top(ctx, top, record)
    peak, record["ratio"] = 0.0, {}
    nets = [k for k in ctx.keys if k != "sum"]
    for k in nets:
        # The top panel's dodge, so a readout sits at the same p in both panels.
        x, y, lo, hi, drawn, skipped = _points(ctx, ctx.ratio_sum[k], ctx.keys.index(k), len(ctx.keys), scale=1.0)
        _errorbar(bot, _style(k), x, y, lo, hi, False)
        if hi.size:
            peak = max(peak, float(hi.max()))
        record["ratio"][k] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
    bot_y = style.nice_top(max(peak, 1.0))
    _finish_axes(top, bot, TOP_LABEL, "Ratio to\nenergy sum", top_y, bot_y)
    record.update(top_ylim=top.get_ylim(), bottom_ylim=bot.get_ylim(),
                  clipped_curves=mark_curves(top, _curves(record), top_y))
    _legend(fig, style.LITERATURE[style.SPECIES_LITERATURE[ctx.sp.name]])
    return fig, record


def build_vs_literature(ctx: Context):
    ss = ctx.ss
    lit = style.LITERATURE[style.SPECIES_LITERATURE[ctx.sp.name]]
    fig, (top, bot) = style.new_figure(style.HALF, nrows=2, sharex=True, gridspec_kw={"height_ratios": HEIGHT_RATIOS})
    record = {"kind": "vs_literature", "species": ctx.sp.name}
    top_y = _top(ctx, top, record)
    curve = lit.sigma_over_e(ss.positions.e)          # fraction, at each bin's position
    peak, record["ratio"] = 0.0, {}
    for i, k in enumerate(ctx.keys):
        x, y, lo, hi, drawn, skipped = _points(ctx, [r.sigma68 for r in ctx.per_bin[k]], i, len(ctx.keys),
                                               scale=1.0, den=curve)
        _errorbar(bot, _style(k), x, y, lo, hi, k == "sum")
        if hi.size:
            peak = max(peak, float(hi.max()))
        record["ratio"][k] = {"x": x, "y": y, "lo": lo, "hi": hi, "drawn": drawn, "not_drawn": skipped}
    bot_y = style.nice_top(max(peak, 1.0))
    _finish_axes(top, bot, TOP_LABEL, f"Ratio to\n{lit.label} curve", top_y, bot_y)
    record.update(top_ylim=top.get_ylim(), bottom_ylim=bot.get_ylim(),
                  clipped_curves=mark_curves(top, _curves(record), top_y))
    _legend(fig, lit)
    return fig, record


# ------------------------------------------------------------------------------------------------------ table --

def _ranges_text(ctx: Context, fit: stats.ResolutionFit | None) -> str:
    if fit is None:
        return "–"
    edges = ctx.ss.positions.edges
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
    for k in ctx.keys:
        fit = ctx.fits[k]
        label = _style(k).label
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

def add_numbers(ctx: Context, nb: numbers.Numbers, record: dict | None = None) -> None:
    sp, ss, res = ctx.sp, ctx.ss, ctx.res
    sname = sp.name
    ref = REFERENCE.get(sname, {})
    ids = ("sum",) + tuple(ss.readouts)
    sigma_def = "σ68 of p̂/p − 1 over the de-duplicated single showers, σ68 = (q84 − q16)/2 (type-7)"
    for k in ids:
        for lo, hi in RANGES:
            r = singles.over_range(res[k], ss.p, lo, hi, _code(k))
            tag = f"{sname}.{k}.{lo:g}-{hi:g}"
            extra = {"species": sname, "series": k, "p_range": [lo, hi]}
            if (lo, hi) == (0.0, 80.0) and k in ref:
                extra["reference"] = ref[k]
                extra["reference_source"] = "Tamás, 300k showers"
            nb.add(SLIDE, f"sigma68.{tag}", f"{sname} {_style(k).label} σ68, {lo:g}–{hi:g} GeV/c", r.sigma68,
                   unit="%", scale=100.0, definition=sigma_def + f", {lo:g} ≤ p ≤ {hi:g} GeV/c.", **extra)
            nb.add(SLIDE, f"median.{tag}", f"{sname} {_style(k).label} median response, {lo:g}–{hi:g} GeV/c",
                   r.median, unit="%", scale=100.0,
                   definition="median(p̂/p) − 1, the bias σ68 does not show, over the same showers.", **extra)
    # gains
    for lo, hi in RANGES:
        sel = (ss.p >= lo) & (ss.p <= hi)
        bins = np.where(sel, 0, -1)
        cq = stats.cluster_quantiles([res[k] for k in ids], cluster=np.arange(ss.n), bins=bins, n_bins=1,
                                     probs=stats.RESOLUTION_PROBS, seed=(42, 6, int(lo), int(hi)))
        pt, reps = cq.sigma68_arrays()
        for i, k in enumerate(ids):
            if k == "sum":
                continue
            g = stats.ratio_estimate(pt[0, 0], reps[0, 0], pt[i, 0], reps[i, 0], int(cq.n[i, 0]), cq.method)
            nb.add(SLIDE, f"gain.{sname}.{k}.{lo:g}-{hi:g}", f"{sname} gain of {_style(k).label}, {lo:g}–{hi:g} GeV/c",
                   g, definition="σ68(energy sum) / σ68(network) over the same showers; above 1 the network is "
                                 "sharper. Paired bootstrap over showers.",
                   species=sname, series=k, p_range=[lo, hi])
    # fits
    for k in ctx.keys:
        fit = ctx.fits[k]
        base = f"{sname}.{k}"
        d = ("σ/E = a/√E ⊕ b, a² and b² ≥ 0, fitted in (σ/E)² against 1/E through the drawable 5-GeV/c bins "
             "below 70 GeV/c, weights se = c·ŷ/√N (pooled c).")
        if fit is None:
            nb.add(SLIDE, f"fit.{base}", f"{sname} {_style(k).label} fit", None, definition=d,
                   note="no fit: fewer than two fittable bins (or no feasible face)", series=k, converged=False)
            continue
        f = fit.fit
        common = dict(series=k, species=sname, held=list(fit.held), chi2=f.chi2, ndf=f.ndf, S=f.scale_factor,
                      misfit=fit.misfit, converged=fit.converged, bins=list(fit.bins))
        note = ("misfit (S > 5): drawn faded. " if fit.misfit else "") + \
               ("not converged: not drawn. " if not fit.converged else "") + \
               (f"held terms: {', '.join(fit.held)}." if fit.held else "")
        nb.add(SLIDE, f"fit.{base}.a", f"{sname} {_style(k).label} fit a", 100 * fit.a, unit=" %·√GeV",
               definition=d, note=note.strip(), se=None if fit.se_a is None else 100 * fit.se_a, **common)
        nb.add(SLIDE, f"fit.{base}.b", f"{sname} {_style(k).label} fit b", 100 * fit.b, unit=" %", definition=d,
               note=note.strip(), se=None if fit.se_b is None else 100 * fit.se_b, **common)
        nb.add(SLIDE, f"fit.{base}.S", f"{sname} {_style(k).label} fit PDG scale factor S", f.scale_factor,
               definition="S = sqrt(χ²/ν); S > 5 is a misfit.", **common)
    # disclosures
    for k in ctx.keys:
        skipped = [b for b, r in enumerate(ctx.per_bin[k]) if not r.sigma68.drawable]
        nb.add(SLIDE, f"not_drawn.{sname}.{k}", f"{sname} {_style(k).label}: bins not drawn", len(skipped),
               definition="5-GeV/c bins with N < 20 (or none), left out of the plot, the fit and the ratio.",
               bins=skipped, species=sname)
    lo_t, hi_t = ctx.cf.tails(ss.e_vis, ss.fold)
    nb.add(SLIDE, f"calibration.{sname}", f"{sname} energy-sum calibration: showers on the slope-1 continuation",
           lo_t + hi_t, definition="Tamás's evis rule, cross-fitted on two folds of the de-duplicated test showers: "
           "each shower is calibrated by the fold it is not in. Showers beyond the end bins' medians use slope 1.",
           below=lo_t, above=hi_t, calibration=ctx.cf.as_dict(), species=sname)
    nb.add(SLIDE, f"dedup.{sname}", f"{sname} de-duplicated single showers", ss.n,
           definition="showers de-duplicated by (p, θ, φ) across pairs (one network prediction each).",
           info=ss.info, species=sname)
    nb.add(SLIDE, f"dodge.{sname}", f"{sname} marker dodge", style.DODGE_GEV, unit=" GeV/c",
           definition="markers of different series are offset by ±0.6 GeV/c along p; fits use the exact bin "
                      "positions ⟨1/√p⟩⁻².", species=sname)
    nb.add(SLIDE, f"literature_ratio.{sname}", f"{sname} σ/E ÷ literature curve", None,
           note="no interval reported for the literature curve; the ratio's interval is the σ68 interval divided "
                "by the curve value at the bin's position.", species=sname)


# ------------------------------------------------------------------------------------------------------- make --

def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers) -> list[Path]:
    out = Path(out_dir)
    ctx = prepare(sp)
    paths: list[Path] = []
    fig, rec = build_main(ctx)
    paths += style.save(fig, out, f"f1_{sp.name}")
    clipped = rec["clipped_curves"]
    fig, _rec = build_vs_literature(ctx)
    paths += style.save(fig, out, f"f1_{sp.name}_vs_literature")
    paths += style.terms_table(table_rows(ctx), TABLE_COLUMNS, out, f"f1_{sp.name}_fit_terms",
                               title=f"{sp.name}: fitted σ/E = a/√E ⊕ b")
    add_numbers(ctx, nb)
    clipped_curve_numbers(nb, SLIDE, f"clipped_curves.{sp.name}", f"{sp.name}: curves cut at the top of the σ68 "
                          "panel (both F1 variants)", clipped, species=sp.name)
    return paths
