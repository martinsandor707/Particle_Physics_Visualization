"""F5 (new): which layers matter for two nearby showers, per separation class, in Tamás's slide-14 style.

**The main figure** (:func:`build_f5`, stem ``f5_<species>``): columns are the merged D classes 0–50, 50–100, 100–200,
200–500 and ≥ 500 mm; rows share their y axis and all panels one layer axis (0 = front):

- (a) **where the showers mix**: each layer's share of O60, W(l, l + 1)/O60 (``partitions.layer_mixing``);
- (b) **seam importance**: Δη_b = [W(b−1, b+1) − W(b−1, b) − W(b, b+1)]/(O1 − O60), the η a readout loses by summing
  layers b − 1 and b, drawn at b − 0.5 between them (``partitions.seam_importance``);
- (c) **the DP-optimal 13-channel layout of the class** as a strip of alternating shades, with its η ± the 95%
  half-width, above the mean energy fraction per layer (layer_frac_sum / M).

Every curve carries its 95% delete-one-group jackknife band (32 groups of pairs and 32 of showers, the dyadic-robust
variance: pairs that share a shower covary), named in the legend. A class with fewer than 20 pairs that mix (at least
one shared tower: the only pairs (a), (b) and the layout rest on), or one where nothing mixes (O1 − O60 ≤ 0), is not
drawn: its panels say why, and it is counted. The energy fraction (c), a mean over every pair, is gated on all pairs.

**The by-product** (:func:`build_layouts`, stem ``f5_<species>_layouts``): slide 14's layout chart on all v3 pairs:
the named partitions of slide 13 as rows of alternating shades with their η, above the energy fraction per layer and
O60 per layer (both per pair, with their jackknife whiskers). ePIC's rows are grey: they are not 13-channel layouts.

**Numbers** (slide "14"): per class, the DP-optimal layout with its η and interval, the share of O60 in the first ten
layers, and the layers carrying most of O60 (the front layers needed for half and for 80% of it, and the top five).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
from matplotlib.transforms import blended_transform_factory

from . import aggregates, colour, numbers, oracle_view as ov, partitions, style

SLIDE = "14"
MIX_COLOUR = "#b35806"      # (a) share of O60 per layer
SEAM_COLOUR = "#54278f"     # (b) seam importance
ENERGY_COLOUR = style.INK2  # (c) energy fraction per layer
BAND_ALPHA = 0.28
#: Alternating shades of a 13-channel layout (3.4:1 between them, the dark one 4.0:1 on the face).
LAYOUT_SHADES = ("#deebf7", "#3182bd")
#: ePIC's rows (outside the 13-channel space) in the landscape's greys.
EPIC_SHADES = (ov.FILL, ov.OUTLINE)
STRIP = (0.86, 0.98)        # the layout strip in axes-fraction y on row (c)
#: Row (c) draws its data in the bottom DATA_SHARE of the axis; the strip and the η text take the rest.
DATA_SHARE = 0.66


def figure_colours() -> list[str]:
    return [MIX_COLOUR, SEAM_COLOUR, ENERGY_COLOUR]


def colour_report() -> dict:
    worst, (a, b, v) = colour.worst_pair(figure_colours())
    return {"contrast_face": {c: round(colour.contrast(c, style.FACE), 2) for c in figure_colours()},
            "worst_pair_de2000": round(worst, 1), "worst_pair": [a, b, v],
            "layout_shades_contrast": round(colour.contrast(*LAYOUT_SHADES), 2),
            "layout_dark_on_face": round(colour.contrast(LAYOUT_SHADES[1], style.FACE), 2)}


# ------------------------------------------------------------------------------------------------- analysis --

def _energy_fraction(W, M, lf):
    return lf / M if M > 0 else np.full(lf.shape, np.nan)


def _o60_per_layer(W, M, lf):
    L = W.shape[0] - 1
    return W[np.arange(L), np.arange(1, L + 1)] / M if M > 0 else np.full(L, np.nan)


def _front_share(n_front: int):
    def f(W, M, lf):
        s = partitions.layer_mixing(W)
        return float(np.sum(s[:n_front])) if np.all(np.isfinite(s)) else np.nan
    return f


def analyse_class(sel: ov.Selection) -> dict:
    row = {"label": sel.label, "n": sel.M, "n_mixing": sel.n_mixing, "drawable": sel.drawable,
           "defined": sel.defined()}
    if not (row["drawable"] and row["defined"]):
        row["reason"] = (f"{sel.n_mixing:,} of {sel.M:,} pairs\nmix (< 20)" if not row["drawable"]
                         else "nothing mixes\n(O1 − O60 ≤ 0)")
    if not row["defined"]:
        return row
    L = sel.n_layers
    widths = partitions.dp_optimum(sel.W, 13)[0]
    row["widths"] = widths
    row["eta"] = sel.jackknife(ov.eta_of(widths))
    row["mixing"] = sel.jackknife_vec(lambda W, M, lf: partitions.layer_mixing(W))
    row["seam_x"] = partitions.seam_importance(sel.W)[0]
    row["seam"] = sel.jackknife_vec(lambda W, M, lf: partitions.seam_importance(W)[1])
    row["energy"] = sel.jackknife_vec(_energy_fraction, n=sel.M)
    row["front10"] = sel.jackknife(_front_share(min(10, L)))
    share = row["mixing"]["value"]
    order = np.argsort(-share, kind="stable")
    row["top_layers"] = [(int(i), float(share[i])) for i in order[:5]]
    row["front_layers_50"] = ov.front_layers_holding(share, 0.5)
    row["front_layers_80"] = ov.front_layers_holding(share, 0.8)
    return row


def analyse(sp: aggregates.Species) -> dict:
    allp = ov.select_all(sp.oracle)
    rec = {"species": sp.name, "n_pairs": allp.M, "G": allp.G, "shower_groups": allp.has_shower_groups,
           "n_layers": allp.n_layers,
           "pairs_without_d": allp.notes.get("pairs_without_d", 0), "classes": {}}
    for lo, hi in ov.F5_CLASSES:
        rec["classes"][ov.class_key(lo, hi)] = analyse_class(ov.select(sp.oracle, lo, hi))
    rec["not_drawn"] = [(k, r["n"], r["n_mixing"], r["reason"]) for k, r in rec["classes"].items() if "reason" in r]
    return rec


# -------------------------------------------------------------------------------------------- the main figure --

ROW_KEYS = ("mixing", "seam", "energy")
ROW_COLOURS = (MIX_COLOUR, SEAM_COLOUR, ENERGY_COLOUR)


def robust_top(est: dict) -> float:
    """The largest value a row's range must hold from one class: each point's upper 95% end where the interval is
    well measured (half-width at most the value itself), else the point alone; a wider interval is clipped at the
    axis and marked, so one ill-measured layer never sets the scale of the well-measured ones."""
    v, hi = est["value"], est["hi"]
    ok = np.isfinite(v)
    if not np.any(ok):
        return 0.0
    good = ok & np.isfinite(hi) & ((hi - v) <= np.abs(v))
    cand = np.where(good, hi, v)
    return float(np.nanmax(np.where(ok, cand, np.nan)))


def _band(ax, x, est, colour_, step: bool):
    ok = np.isfinite(est["lo"]) & np.isfinite(est["hi"])
    kw = {"step": "mid"} if step else {}
    ax.fill_between(x, np.where(ok, est["lo"], np.nan), np.where(ok, est["hi"], np.nan), color=colour_,
                    alpha=BAND_ALPHA, linewidth=0, **kw)
    if step:
        ax.step(x, est["value"], where="mid", color=colour_, linewidth=1.5)
    else:
        ax.plot(x, est["value"], color=colour_, linewidth=1.5, marker="o", markersize=2.6)


def _layout_strip(ax, widths, shades, y0=STRIP[0], y1=STRIP[1]):
    tr = blended_transform_factory(ax.transData, ax.transAxes)
    a = np.concatenate(([0], np.cumsum(widths))) - 0.5
    for c in range(len(widths)):
        ax.add_patch(Rectangle((a[c], y0), a[c + 1] - a[c], y1 - y0, transform=tr, facecolor=shades[c % 2],
                               edgecolor=style.FACE, linewidth=0.8, zorder=3, clip_on=False))


def build_f5(sp: aggregates.Species, rec: dict | None = None):
    rec = rec or analyse(sp)
    species = style.SPECIES_LABEL.get(sp.name, sp.name)
    keys = list(rec["classes"])
    fig, axes = style.new_figure(style.F6_SIZE, nrows=3, ncols=len(keys), sharex=True, sharey="row")
    L = rec["n_layers"]
    layers = np.arange(L)
    tops = [0.0, 0.0, 0.0]
    for j, k in enumerate(keys):
        row = rec["classes"][k]
        a, b, c = axes[0, j], axes[1, j], axes[2, j]
        a.set_title(f"{row['label']}\nN = {row['n']:,} pairs", loc="left", fontsize=style.LABEL_PT)
        if "reason" in row:
            for ax, text in ((a, f"{row['reason']}:\nnot drawn"), (b, "not drawn"), (c, "not drawn")):
                ax.text(0.5, 0.5, text, ha="center", va="center", transform=ax.transAxes, fontsize=style.TICK_PT,
                        color=style.INK2)
            continue
        _band(a, layers, row["mixing"], MIX_COLOUR, step=True)
        _band(b, row["seam_x"], row["seam"], SEAM_COLOUR, step=False)
        _band(c, layers, row["energy"], ENERGY_COLOUR, step=True)
        _layout_strip(c, row["widths"], LAYOUT_SHADES)
        c.text(0.98, STRIP[0] - 0.02, ov.pm_text(row["eta"]), transform=c.transAxes, ha="right",
               va="top", fontsize=style.TICK_PT, color=style.INK)
        for i, key in enumerate(ROW_KEYS):
            tops[i] = max(tops[i], robust_top(row[key]))
    rec["clipped"] = {}
    for i, ax_row in enumerate(axes):
        top = style.nice_top(tops[i]) if tops[i] > 0 else 1.0
        if i == 2:
            # Row (c) keeps its top third for the layout strip and the η text; no tick stands beside them.
            ax_row[0].set_ylim(0, top / DATA_SHARE)
            ax_row[0].set_yticks(np.linspace(0, top, 3))
        else:
            ax_row[0].set_ylim(0, top)
        for j, k in enumerate(keys):
            row = rec["classes"][k]
            if "reason" in row:
                continue
            est = row[ROW_KEYS[i]]
            x = row["seam_x"] if ROW_KEYS[i] == "seam" else layers
            hi = np.where(np.isfinite(est["hi"]), est["hi"], est["value"])
            over = np.isfinite(hi) & (hi > top * (1 + 1e-9))
            if np.any(over):
                style.mark_clipped(ax_row[j], x[over], top, ROW_COLOURS[i])
                rec["clipped"][f"{ROW_KEYS[i]}.{k}"] = {"n": int(over.sum()), "x": x[over].tolist(),
                                                        "value": est["value"][over].tolist(),
                                                        "hi": est["hi"][over].tolist()}
    for ax in axes.ravel():
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.set_xlim(-0.5, L - 0.5)
        ax.set_xticks(np.arange(0, L + 1, 10))
    axes[0, 0].set_ylabel("(a) share\nof O60")
    axes[1, 0].set_ylabel("(b) seam Δη")
    axes[2, 0].set_ylabel("(c) energy\nfraction")
    for ax in axes[2]:
        ax.set_xlabel("layer (0 = front)")
    style.suptitle(fig, f"{species}: which layers matter for two nearby showers, by separation D "
                        f"({rec['n_pairs']:,} test pairs)")
    handles = [Line2D([], [], color=MIX_COLOUR, linewidth=1.5), Line2D([], [], color=SEAM_COLOUR, marker="o",
               markersize=2.6, linewidth=1.5), Line2D([], [], color=ENERGY_COLOUR, linewidth=1.5),
               Patch(facecolor=style.INK2, alpha=BAND_ALPHA, edgecolor="none"),
               Patch(facecolor=LAYOUT_SHADES[1], edgecolor=LAYOUT_SHADES[0])]
    names = ["(a) where they mix: W(l, l + 1)/O60", "(b) η lost by summing layers b − 1 and b",
             "(c) mean energy fraction per layer",
             "shaded: 95% jackknife over pairs and showers" if rec.get("shower_groups", True)
             else "shaded: 95% jackknife over pairs only",
             "(c) strip: DP-optimal 13 channels, η ± 95%"]
    n_clip = sum(v["n"] for v in rec["clipped"].values())
    if n_clip:
        handles.append(Line2D([], [], color=style.INK2, marker="^", markersize=7, linestyle="none"))
        names.append(f"interval beyond the axis: {n_clip} clipped")
    style.legend_below(fig, handles, names, ncol=2)
    return fig, rec


# ----------------------------------------------------------------------------------------- slide 14's chart --

def build_layouts(sp: aggregates.Species):
    """Slide 14's layout chart regenerated on all v3 pairs (rows of named partitions, energy and O60 per layer)."""
    sel = ov.select_all(sp.oracle)
    species = style.SPECIES_LABEL.get(sp.name, sp.name)
    rec: dict = {"species": sp.name, "n_pairs": sel.M, "defined": sel.defined()}
    if not sel.defined():
        fig, ax = style.new_figure((style.F6_SIZE[0], 3.0))
        ax.text(0.5, 0.5, f"{species}: nothing mixes on all pairs (O1 − O60 ≤ 0); η undefined, nothing drawn",
                ha="center", va="center", transform=ax.transAxes, fontsize=style.LABEL_PT)
        ax.set_axis_off()
        return fig, rec
    named = ov.named_partitions(sel)
    keys = [k for k in ov.NAMED_STYLE if k in named]
    if "hw1" in keys and "B" in keys and named["hw1"] == named["B"]:
        keys.remove("hw1")
    etas = {k: sel.jackknife(ov.eta_of(named[k])) for k in keys}
    energy = sel.jackknife_vec(_energy_fraction, n=sel.M)
    o60l = sel.jackknife_vec(_o60_per_layer, n=sel.M)
    L = sel.n_layers
    n = len(keys)
    fig, (lay, en, mx) = style.new_figure(style.F6_SIZE, nrows=3, ncols=1, sharex=True,
                                          gridspec_kw={"height_ratios": [0.36 * n, 1.25, 1.25]})
    rows_y = np.arange(n)[::-1]
    for k, y in zip(keys, rows_y):
        st = ov.NAMED_STYLE[k]
        shades = LAYOUT_SHADES if st.channels13 else EPIC_SHADES
        a = np.concatenate(([0], np.cumsum(named[k]))) - 0.5
        for c in range(len(named[k])):
            lay.add_patch(Rectangle((a[c], y - 0.36), a[c + 1] - a[c], 0.72, facecolor=shades[c % 2],
                                    edgecolor=style.FACE, linewidth=0.8))
        # The line's own colour and dash from slide 13 (F4), then η.
        lay.plot([L + 0.4, L + 3.0], [y, y], color=st.colour, linestyle=st.linestyle, linewidth=1.8, clip_on=False)
        lay.text(L + 3.6, y, ov.pm_text(etas[k]), va="center", ha="left", fontsize=style.TICK_PT, color=style.INK)
    names = {k: ov.NAMED_STYLE[k].label for k in keys}
    if "B" in keys and "hw1" not in keys and named.get("hw1") == named.get("B"):
        names["B"] = "B = hw#1: best 2/3/8 order"
    lay.set_yticks(rows_y, [names[k] for k in keys])
    lay.set_ylim(-0.6, n - 0.4)
    lay.tick_params(axis="y", length=0)
    lay.grid(False)
    for ax, est, col, lab in ((en, energy, "#7d7c76", "energy\nfraction"),
                              (mx, o60l, MIX_COLOUR, "O60 per\npair")):
        x = np.arange(L)
        ok = np.isfinite(est["lo"])
        ax.bar(x, est["value"], width=0.8, color=col, zorder=2)
        ax.errorbar(x[ok], est["value"][ok], yerr=[est["value"][ok] - est["lo"][ok], est["hi"][ok] - est["value"][ok]],
                    fmt="none", ecolor=style.INK, elinewidth=0.8, capsize=1.2, zorder=3)
        top = np.nanmax(np.where(ok, est["hi"], est["value"]))
        ax.set_ylim(0, style.nice_top(float(top)) if np.isfinite(top) and top > 0 else 1.0)
        ax.set_ylabel(lab)
    for ax in (lay, en, mx):
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    lay.spines["left"].set_visible(False)
    mx.set_xlim(-0.5, L - 0.5)
    mx.set_xticks(np.arange(0, L + 1, 10))
    mx.set_xlabel("layer (0 = front)")
    style.suptitle(fig, f"{species}: channels along the depth (alternating shades), all {sel.M:,} test pairs")
    handles = [Patch(facecolor=LAYOUT_SHADES[1], edgecolor=LAYOUT_SHADES[0]),
               Patch(facecolor=EPIC_SHADES[1], edgecolor=EPIC_SHADES[0]),
               Line2D([], [], color=style.INK, marker="|", markersize=9, linestyle="none")]
    labs = ["13-channel layout", "ePIC 7 / 8 ch: outside the 13-channel space",
            "η ± and whiskers: 95% jackknife over pairs and showers" if sel.has_shower_groups
            else "η ± and whiskers: 95% jackknife over pairs only"]
    style.legend_below(fig, handles, labs, ncol=2)
    rec.update(keys=keys, widths={k: named[k] for k in keys}, eta=etas)
    return fig, rec


# -------------------------------------------------------------------------------------------------- numbers --

def add_numbers(nb: numbers.Numbers, sp: aggregates.Species, rec: dict) -> None:
    s = sp.name
    for k, row in rec["classes"].items():
        if "eta" not in row:
            nb.unavailable(SLIDE, f"{s}.f5.optimum.{k}", f"{s}: DP-optimal layout, {row['label']}",
                           row.get("reason", "η undefined"))
            continue
        w = row["widths"]
        nb.add(SLIDE, f"{s}.f5.optimum.{k}", f"{s}: η of the DP-optimal 13-channel layout, {row['label']}",
               row["eta"], n_pairs=row["n"], n_mixing_pairs=row["n_mixing"],
               definition=f"DP optimum chosen on the class's own W, held fixed in the jackknife: widths "
                          f"{ov.widths_text(w)}.", widths=list(w), drawn=row["drawable"])
        nb.add(SLIDE, f"{s}.f5.o60_front10.{k}", f"{s}: share of O60 in layers 0–9, {row['label']}", row["front10"],
               n_pairs=row["n"], n_mixing_pairs=row["n_mixing"],
               definition="Σ_{l<10} W(l, l + 1) / O60: the mixing 60 single layers keep in front.",
               front_layers_for_half=row["front_layers_50"], front_layers_for_80pct=row["front_layers_80"],
               top_layers=[{"layer": i, "share_of_o60": v} for i, v in row["top_layers"]])


def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers) -> list[Path]:
    rec = analyse(sp)
    fig, rec = build_f5(sp, rec)
    paths = style.save(fig, out_dir, f"f5_{sp.name}")
    fig, _ = build_layouts(sp)
    paths += style.save(fig, out_dir, f"f5_{sp.name}_layouts")
    add_numbers(nb, sp, rec)
    return paths
