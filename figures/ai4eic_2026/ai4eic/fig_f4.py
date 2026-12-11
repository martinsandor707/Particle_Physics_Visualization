"""F4, slide 13: the η landscape of every 13-channel partition of the 60 layers, on the v3 test pairs.

**What is drawn** (:func:`build_landscape`, stem ``f4_<species>``). The exact histogram of all C(L − 1, 12) partitions
of the L layers into 13 channels (``partitions.landscape``: 1,024 equal bins in O between the optimum and the maximum,
exact counts), on all pairs, as Tamás's landscape: a grey step fill of the count per bin on a log y axis against η.
Vertical lines mark the named partitions (:func:`oracle_view.named_partitions`), each labelled directly with its name
and η ± the half-width of its 95% delete-one-group jackknife interval (32 groups of pairs and 32 of showers, the
dyadic-robust variance: pairs that share a shower covary), the interval also drawn as a
capped whisker at the label. ePIC's 7- and 8-channel readouts are dotted, in ink, and named "outside the 13-channel
space": they have no percentile in this landscape.

**Labels.** Many lines sit close together, so the labels stand in a lane above the histogram, one row each where they
would collide: the rightmost line's label is lowest and every line stops at its own label, so no line crosses a label.

**By separation** (:func:`build_by_d`, stem ``f4_<species>_by_d``). η of the all-pairs optimum, hw#1 and ePIC 7 against
the merged D classes, each with its 95% jackknife interval. η rests only on the pairs that mix (at least one shared
tower; a pair without adds 0 to every W), so a class with fewer than 20 of them is not drawn, whatever its pair count,
and is said at its place, as is a class whose jackknife gives no interval (η undefined with a group left out); the
lines join adjacent drawn classes only.

**Numbers** (slide "13"): η of every named partition on all pairs and per merged D class, with its interval and N;
the percentile of each 13-channel one in the landscape; O60 and O1 per pair; the landscape's total; Tamás's v3 η as
references.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from . import aggregates, numbers, oracle_view as ov, partitions, stats, style

SLIDE = "13"
#: Height of one label row in the lane (inches) and its gap between a label's end and the next line (inches).
ROW_IN = 0.26
GAP_IN = 0.10
LABEL_OFFSET_PT = 4.0


# ------------------------------------------------------------------------------------------------- analysis --

def analyse(sp: aggregates.Species) -> dict:
    """Everything F4 draws and reports for one species (all pairs and the merged D classes)."""
    sel = ov.select_all(sp.oracle)
    rec: dict = {"species": sp.name, "n_pairs": sel.M, "n_mixing": sel.n_mixing, "n_layers": sel.n_layers,
                 "G": sel.G, "shower_groups": sel.has_shower_groups,
                 "pairs_without_d": sel.notes.get("pairs_without_d", 0), "defined": sel.defined()}
    if not sel.defined():
        rec["undefined_reason"] = "O1 − O60 ≤ 0 on all pairs: nothing mixes, η is undefined"
        return rec | {"sel": sel}
    named = ov.named_partitions(sel)
    t0 = time.perf_counter()
    land = partitions.landscape(sel.W, 13)
    rec["landscape_seconds"] = time.perf_counter() - t0
    if "hw1" in named and "B" in named and named["hw1"] == named["B"]:
        rec["hw1_equals_B"] = True
    else:
        rec["hw1_equals_B"] = False
    etas = {k: sel.jackknife(ov.eta_of(w)) for k, w in named.items()}
    pct = {}
    for k, w in named.items():
        if not ov.NAMED_STYLE[k].channels13:
            pct[k] = None
            continue
        c = partitions.cost(sel.W, w)
        b = land.bin_of(c)
        pct[k] = {"mid": land.percentile_of(c), "below": int(land.counts[:b].sum()) / land.total,
                  "below_or_in_bin": int(land.counts[:b + 1].sum()) / land.total, "bin": b}
    rec.update(sel=sel, named=named, landscape=land, eta=etas, percentile=pct,
               eta_optimum_reoptimised=sel.jackknife(ov.eta_optimum_reoptimised))
    rec["o60_per_pair"] = sel.jackknife(lambda W, M, lf: partitions.o60(W) / M if M > 0 else np.nan, n=sel.M)
    rec["o1_per_pair"] = sel.jackknife(lambda W, M, lf: partitions.o1(W) / M if M > 0 else np.nan, n=sel.M)
    by_class = {}
    for lo, hi in ov.F4_CLASSES:
        cs = ov.select(sp.oracle, lo, hi)
        row = {"label": cs.label, "n": cs.M, "n_mixing": cs.n_mixing, "drawable": cs.drawable,
               "defined": cs.defined(), "eta": {k: cs.jackknife(ov.eta_of(w)) for k, w in named.items()}}
        if cs.defined():
            w_opt = partitions.dp_optimum(cs.W, 13)[0]
            row["class_optimum"] = (w_opt, cs.jackknife(ov.eta_of(w_opt)))
        by_class[ov.class_key(lo, hi)] = row
    rec["by_class"] = by_class
    return rec


def lines_drawn(rec: dict) -> list[str]:
    """The named partitions drawn as lines: hw#1 only where it differs from B."""
    keys = [k for k in ov.NAMED_STYLE if k in rec.get("named", {})]
    if rec.get("hw1_equals_B"):
        keys.remove("hw1")
    return [k for k in keys if rec["eta"][k].value is not None]


def line_label(rec: dict, key: str) -> str:
    name = ov.NAMED_STYLE[key].label
    if key == "B" and rec.get("hw1_equals_B"):
        name = "B = hw#1: best 2/3/8 order"
    return f"{name}  {ov.pm_text(rec['eta'][key])}"


# ------------------------------------------------------------------------------------------------ the labels --

def assign_rows(xs: list[float], ends: list[float], eps: float = 1e-12) -> list[int]:
    """Lane rows of left-aligned labels at line positions ``xs`` whose text ends at ``ends`` (same units).

    Every line stops at its own label, so a label must sit above every label whose line stands under its text:
    from the right, row_j = 1 + max(row_k for the lines k with x_j <= x_k <= end_j), else 0. A label then never
    covers a line, and two labels in one row never overlap.
    """
    order = sorted(range(len(xs)), key=lambda i: (-xs[i], i))
    rows = [0] * len(xs)
    done: list[int] = []
    for j in order:
        under = [rows[k] for k in done if xs[j] - eps <= xs[k] <= ends[j]]
        rows[j] = 1 + max(under) if under else 0
        done.append(j)
    return rows


def _text_widths_in(texts: list[str], fontsize: float) -> list[float]:
    """Rendered widths of ``texts`` in inches, measured on a scratch figure."""
    fig, _ = style.new_figure((4, 1))
    r = fig.canvas.get_renderer()
    out = []
    for t in texts:
        a = fig.text(0, 0, t, fontsize=fontsize)
        out.append(a.get_window_extent(r).width / fig.dpi)
        a.remove()
    import matplotlib.pyplot as plt
    plt.close(fig)
    return out


# ------------------------------------------------------------------------------------------------- the figure --

def _x_range(rec: dict) -> tuple[float, float]:
    land = rec["landscape"]
    vals = [rec["eta"][k].value for k in lines_drawn(rec)] + [land.eta_min, land.eta_max]
    lo = max(0.0, min(vals) - 0.04)
    hi = min(1.0, max(vals) + 0.02) if max(vals) <= 1.0 else max(vals) + 0.02
    return lo, hi


def build_landscape(sp: aggregates.Species, rec: dict | None = None, width: float = style.FULL[0]):
    """The landscape figure and its record (the analysis plus what was drawn)."""
    rec = rec or analyse(sp)
    species = style.SPECIES_LABEL.get(sp.name, sp.name)
    if not rec["defined"]:
        fig, ax = style.new_figure((width, 3.6))
        ax.text(0.5, 0.5, f"{species}: {rec['undefined_reason']}; nothing drawn", ha="center", va="center",
                transform=ax.transAxes, fontsize=style.LABEL_PT, color=style.INK)
        ax.set_axis_off()
        rec["drawn"] = []
        return fig, rec
    land = rec["landscape"]
    keys = lines_drawn(rec)
    labels = [line_label(rec, k) for k in keys]
    xs = [rec["eta"][k].value for k in keys]
    # A label starts right of its whisker's cap, so the cap never runs under the text.
    starts = [max(x, rec["eta"][k].hi if rec["eta"][k].hi is not None else x) for k, x in zip(keys, xs)]
    x0, x1 = _x_range(rec)
    # Rows from an estimate of the plot width; checked against the drawn figure below and rebuilt if wrong.
    plot_in = width - 1.45
    w_in = _text_widths_in(labels, style.TICK_PT)
    per_in = (x1 - x0) / plot_in
    for attempt in range(3):
        ends = [s + (LABEL_OFFSET_PT / 72 + w + GAP_IN) * per_in for s, w in zip(starts, w_in)]
        rows = assign_rows(xs, ends)
        n_rows = max(rows) + 1 if rows else 1
        fig, ax, lane = _draw(sp, rec, keys, labels, xs, starts, rows, n_rows, (x0, x1), width, species)
        fig.canvas.draw()
        actual = (x1 - x0) / (ax.get_window_extent().width / fig.dpi)
        if actual <= per_in * 1.005:
            break
        import matplotlib.pyplot as plt
        plt.close(fig)
        per_in = actual
    rec["drawn"] = keys
    rec["label_rows"] = dict(zip(keys, rows))
    rec["colours"] = ov.colour_report(keys)
    rec["figure_size_in"] = tuple(fig.get_size_inches())
    return fig, rec


def _draw(sp, rec, keys, labels, xs, starts, rows, n_rows, xlim, width, species):
    land = rec["landscape"]
    lane_in = n_rows * ROW_IN + 0.12
    main_in = 2.6
    height = lane_in + main_in + 1.3
    fig, (lane, ax) = style.new_figure((width, height), nrows=2, ncols=1, sharex=True,
                                       gridspec_kw={"height_ratios": [lane_in, main_in], "hspace": 0.0})
    fig.get_layout_engine().set(h_pad=0.02, hspace=0.0)
    counts = land.counts.astype(np.float64)
    edges = land.eta_edges
    base = 0.6
    shown = np.where(counts > 0, counts, base)
    ax.stairs(shown, edges, fill=True, color=ov.FILL, baseline=base, zorder=1)
    ax.stairs(shown, edges, color=ov.OUTLINE, linewidth=0.7, baseline=base, zorder=2)
    ax.set_yscale("log")
    peak = float(counts.max())
    ax.set_ylim(base, peak * 2.5)
    ax.set_xlim(*xlim)
    ax.set_ylabel("partitions per bin\n(log scale)")
    ax.set_xlabel("η of the partition   (0: as good as 60 separate layers,  1: as bad as one channel)")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    lane.set_axis_off()
    lane.set_ylim(0, n_rows)
    for k, label, x, x_text, r in zip(keys, labels, xs, starts, rows):
        st = ov.NAMED_STYLE[k]
        ax.axvline(x, color=st.colour, linestyle=st.linestyle, linewidth=1.8, zorder=3)
        y = r + 0.22
        # From below the lane's foot (across the layout gap, into the histogram's empty top) up to the label.
        lane.plot([x, x], [-0.8, y], color=st.colour, linestyle=st.linestyle, linewidth=1.8, clip_on=False,
                  solid_capstyle="butt")
        e = rec["eta"][k]
        if e.lo is not None:
            lane.errorbar([x], [y], xerr=[[x - e.lo], [e.hi - x]], fmt="none", ecolor=st.colour, elinewidth=1.6,
                          capsize=3.5, capthick=1.6, zorder=4, clip_on=False)
        lane.annotate(label, (x_text, y), xytext=(LABEL_OFFSET_PT, 1.5), textcoords="offset points", ha="left",
                      va="bottom", fontsize=style.TICK_PT, color=style.INK, annotation_clip=False)
    style.suptitle(fig, f"{species}: all {land.total:,} partitions of {land.n_layers} layers into 13 channels, "
                        f"{rec['n_pairs']:,} test pairs")
    G = rec["G"]
    handles = [Patch(facecolor=ov.FILL, edgecolor=ov.OUTLINE, linewidth=0.7),
               Line2D([], [], color=style.INK2, marker="|", markersize=9, linewidth=1.6),
               Line2D([], [], color=style.INK, linestyle=(0, (1, 1.6)), linewidth=1.8)]
    names = [f"partitions per η bin ({land.n_bins:,} equal bins in O, exact counts)",
             f"whisker and ±: 95% jackknife {_groups_text(rec)}",
             "ePIC 7 ch / 8 ch: outside the 13-channel space, no percentile"]
    style.legend_below(fig, handles, names, ncol=2)
    return fig, ax, lane


def build_by_d(sp: aggregates.Species, rec: dict | None = None):
    """η against the merged D classes for the all-pairs optimum, hw#1 and ePIC 7 (HALF size)."""
    rec = rec or analyse(sp)
    species = style.SPECIES_LABEL.get(sp.name, sp.name)
    fig, ax = style.new_figure(style.HALF)
    out = {"drawn": {}, "not_drawn": [], "undefined": [], "no_interval": []}
    if not rec["defined"]:
        ax.text(0.5, 0.5, rec["undefined_reason"], ha="center", va="center", transform=ax.transAxes,
                fontsize=style.TICK_PT, wrap=True)
        ax.set_axis_off()
        return fig, out
    series = [k for k in ("optimum", "hw1", "epic7") if k in rec["named"]]
    markers = {"optimum": "o", "hw1": "s", "epic7": "D"}
    labels = {"optimum": "optimum (all-pairs layout)", "hw1": "hw#1", "epic7": "ePIC 7 ch (not 13 ch)"}
    ck = list(rec["by_class"])
    x = np.arange(len(ck), dtype=float)
    top = 0.0
    handles = []
    for i, k in enumerate(series):
        st = ov.NAMED_STYLE[k]
        dx = (i - (len(series) - 1) / 2) * 0.16
        ls = st.linestyle if k != "optimum" else "-"
        xs, ys, lo, hi, js = [], [], [], [], []
        for j, c in enumerate(ck):
            row = rec["by_class"][c]
            e = row["eta"][k]
            if not row["drawable"] or not row["defined"]:
                continue
            if e.value is None or e.lo is None:
                # a value without an interval is not drawn: said on the class and counted
                out["no_interval"].append((k, c, e.method.partition("; no interval: ")[2] or "no interval"))
                continue
            xs.append(x[j] + dx), ys.append(e.value), lo.append(e.value - e.lo), hi.append(e.hi - e.value)
            js.append(j)
            top = max(top, e.hi)
            out["drawn"].setdefault(k, []).append(c)
        ax.errorbar(xs, ys, yerr=[lo, hi], fmt=markers[k], color=st.colour, markersize=6, capsize=3,
                    elinewidth=1.4, linestyle="none")
        # the line joins adjacent drawn classes only: never across a class that is not drawn
        for a in range(len(js) - 1):
            if js[a + 1] == js[a] + 1:
                ax.plot(xs[a:a + 2], ys[a:a + 2], color=st.colour, linestyle=ls, linewidth=1.2)
        handles.append(Line2D([], [], color=st.colour, marker=markers[k], linestyle=st.linestyle, linewidth=1.2))
    for j, c in enumerate(ck):
        row = rec["by_class"][c]
        if not row["drawable"]:
            out["not_drawn"].append((c, row["n"], row["n_mixing"]))
            ax.text(x[j], 0.03, f"{row['n_mixing']:,} mixing pairs < 20: not drawn", ha="center", va="bottom",
                    rotation=90, fontsize=style.TICK_PT, color=style.INK2, transform=ax.get_xaxis_transform())
        elif not row["defined"]:
            out["undefined"].append(c)
            ax.text(x[j], 0.03, "η undefined: nothing mixes", ha="center", va="bottom", rotation=90,
                    fontsize=style.TICK_PT, color=style.INK2, transform=ax.get_xaxis_transform())
        else:
            missing = [k for k, cc, _ in out["no_interval"] if cc == c]
            if missing:
                who = "" if len(missing) == len(series) else " for " + ", ".join(labels[k].split(" (")[0]
                                                                                   for k in missing)
                ax.text(x[j], 0.03, f"no interval{who}: not drawn", ha="center", va="bottom", rotation=90,
                        fontsize=style.TICK_PT, color=style.INK2, transform=ax.get_xaxis_transform())
    ax.set_xticks(x, [_short_class(c) for c in ck])
    ax.set_xlim(-0.6, len(ck) - 0.4)
    ax.set_ylim(0, style.nice_top(top * 1.05) if top > 0 else 1.0)
    ax.set_xlabel("separation D (mm)")
    ax.set_ylabel("η of the partition")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.set_title(f"{species}: η by separation", loc="left")
    handles.append(Line2D([], [], color=style.INK2, marker="|", markersize=9, linestyle="none"))
    names = [labels[k] for k in series] + [f"95% jackknife {_groups_text(rec)}"]
    style.legend_below(fig, handles, names, ncol=2)
    return fig, out


def _groups_text(rec: dict) -> str:
    """The legend's short name of the jackknife's groups (the numbers carry the full method)."""
    return "(pairs, showers)" if rec.get("shower_groups", True) else "(pairs only)"


def _short_class(key: str) -> str:
    lo, hi = key[1:].split("_")
    return f"≥ {lo}" if hi == "inf" else f"{lo}–{hi}"


# -------------------------------------------------------------------------------------------------- numbers --

def add_numbers(nb: numbers.Numbers, sp: aggregates.Species, rec: dict) -> None:
    s = sp.name
    if not rec["defined"]:
        nb.unavailable(SLIDE, f"{s}.eta", f"{s}: η of the named partitions", rec["undefined_reason"])
        return
    land = rec["landscape"]
    defn = ("η = (O − O60)/(O1 − O60), O(P) the summed interval costs W of the partition, all pairs (W summed over "
            "pairs, scale-free); the layout is chosen on all pairs and held fixed in the jackknife.")
    for k, w in rec["named"].items():
        st = ov.NAMED_STYLE[k]
        e = rec["eta"][k]
        extra = {"widths": list(w), "channels": len(w)}
        note = ""
        if st.channels13:
            p = rec["percentile"][k]
            extra.update(percentile=p["mid"], percentile_below=p["below"], percentile_below_or_in_bin=p["below_or_in_bin"],
                         percentile_rule="share of the landscape's partitions whose O lies below this one; exact from "
                                         "the histogram within one bin (its own bin counted half)")
        else:
            extra["percentile"] = None
            note = "Outside the 13-channel space: no percentile in the landscape."
        if k == "optimum":
            extra["eta_reoptimised_per_jackknife_group"] = rec["eta_optimum_reoptimised"].as_dict()
        if k == "dp6":
            extra.update(issue_widths=list(ov.ISSUE_DP6), matches_issue=tuple(w) == ov.ISSUE_DP6)
        if k in ov.TAMAS_V3_ETA and s in ov.TAMAS_V3_ETA[k]:
            ref = ov.TAMAS_V3_ETA[k][s]
            extra.update(reference=ref,
                         reference_source="Tamás's v3 oracle table, on his train pairs; these tables are his test "
                                          "split, whose hadron pairs hold fewer 40%+ overlap pairs (README, "
                                          "Validation targets)",
                         difference=None if e.value is None else e.value - ref)
        nb.add(SLIDE, f"{s}.eta.{k}.all", f"{s}: η of {st.label}, all pairs", e, n_pairs=rec["n_pairs"],
               n_mixing_pairs=rec["n_mixing"], definition=f"{defn} Widths {ov.widths_text(w)}.", note=note,
               **extra)
    for c, row in rec["by_class"].items():
        for k, w in rec["named"].items():
            e = row["eta"][k]
            nb.add(SLIDE, f"{s}.eta.{k}.{c}", f"{s}: η of {ov.NAMED_STYLE[k].label}, {row['label']}", e,
                   n_pairs=row["n"], n_mixing_pairs=row["n_mixing"],
                   definition=f"As all pairs, on the pairs of {row['label']}; the all-pairs layout. Gated on the pairs "
                              "that mix (at least one shared tower), the only ones W rests on: a value from 2, an "
                              "interval and a drawn point from 20.",
                   drawable=row["drawable"], defined=row["defined"])
        if "class_optimum" in row:
            w, e = row["class_optimum"]
            nb.add(SLIDE, f"{s}.eta.class_optimum.{c}", f"{s}: η of the class's own optimum, {row['label']}", e,
                   n_pairs=row["n"], n_mixing_pairs=row["n_mixing"],
                   definition=f"DP optimum chosen on the class's own W: widths {ov.widths_text(w)}.", widths=list(w))
    nb.add(SLIDE, f"{s}.o60_per_pair", f"{s}: O60 per pair (share of E_tot)", rec["o60_per_pair"],
           n_pairs=rec["n_pairs"], definition="Σ_l W(l, l + 1) / M: the energy 60 separate layers still mix.")
    nb.add(SLIDE, f"{s}.o1_per_pair", f"{s}: O1 per pair (share of E_tot)", rec["o1_per_pair"],
           n_pairs=rec["n_pairs"], definition="W(0, L) / M: the energy one channel mixes.")
    nb.add(SLIDE, f"{s}.landscape.total", f"{s}: partitions in the landscape", float(land.total),
           definition=f"C({land.n_layers - 1}, 12), counted exactly by the landscape DP; {land.n_bins} equal bins in O "
                      f"from the optimum to the maximum; each partition's bin exact to {land.max_cost_error / ((land.o_max - land.o_min) / land.n_bins):.3f} bin.",
           exact=str(land.total), widths_min=list(land.widths_min), widths_max=list(land.widths_max),
           eta_min=land.eta_min, eta_max=land.eta_max)


def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers) -> list[Path]:
    rec = analyse(sp)
    paths = []
    fig, rec = build_landscape(sp, rec)
    paths += style.save(fig, out_dir, f"f4_{sp.name}")
    fig, _ = build_by_d(sp, rec)
    paths += style.save(fig, out_dir, f"f4_{sp.name}_by_d")
    add_numbers(nb, sp, rec)
    return paths
