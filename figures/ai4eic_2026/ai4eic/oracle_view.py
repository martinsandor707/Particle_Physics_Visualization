"""The overlap oracle's sums, merged into separation classes and given their jackknife intervals (F4 and F5).

``oracle.npz`` (``accum_oracle``) holds W(i, j), the pair count M and the per-layer energy fraction summed per fine D
class of ``schema.D_EDGES_MM``, with one last class for the pairs whose D is undefined, and the same sums per group of
pairs (G = 32). This module:

- **merges classes** (:func:`select`): a merged D class is the sum of its fine classes' W, M and layer fractions;
  "all pairs" (:func:`select_all`) sums every class, the D-undefined one included. η is scale-free, so the sums need no
  normalisation; the energy fraction per layer is layer_frac_sum / M.
- **gives every ratio its interval** (:meth:`Selection.jackknife`, :meth:`Selection.jackknife_vec`): the
  delete-one-group jackknife over the G pair groups (``stats.jackknife``), the left-out W being W − W_groups[g] summed
  over the same classes, and over the G shower groups (W − W_touch_groups[g]: every pair touching the group left out),
  combined into the dyadic-robust variance, since pairs that share a shower covary.
- **gates on the pairs that mix** (:attr:`Selection.n_mixing`): a pair with no shared tower adds 0 to every W, so η,
  the mixing shares and the seam importance rest on the pairs with one, not on M. They are reported from 2 such pairs
  and drawn, with an interval, from 20. A per-pair mean (O60 / M, the energy fraction) is gated on M.
- **names the partitions** of slides 13 and 14 (:func:`named_partitions`) and fixes their identity on every figure
  (:data:`NAMED_STYLE`, colours measured in :func:`colour_report`).

A named partition is chosen once, on all pairs, and then held fixed: its interval is the jackknife of η *of that
layout*, not of the optimisation that chose it (the optimum's re-optimised jackknife is recorded beside it).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np

from . import colour, partitions, schema, stats, style

#: Merged D classes of F4's numbers and its by-D figure (mm; ``None`` = open top).
F4_CLASSES: tuple[tuple[float, float | None], ...] = ((0, 20), (20, 50), (50, 100), (100, 200), (200, 500),
                                                      (500, 1000), (1000, None))
#: Merged D classes of F5's columns.
F5_CLASSES: tuple[tuple[float, float | None], ...] = ((0, 50), (50, 100), (100, 200), (200, 500), (500, None))

#: ePIC's two readouts (``lfhcal.xml`` tag 26.09.0 for the 8-segment one); not 13-channel partitions.
EPIC7: tuple[int, ...] = tuple(schema.READOUTS["epic7"])
EPIC8: tuple[int, ...] = (5, 5, 5, 5, 10, 10, 10, 10)
#: issue #3's "DP <= 6" layout, to compare with :func:`partitions.dp_optimum` (max_width=6) on v3.
ISSUE_DP6: tuple[int, ...] = (3, 3, 3, 3, 3, 4, 5, 6, 6, 6, 6, 6, 6)

#: Tamás's v3 η (``results/v3/oracle_train.csv``), on his train pairs. These tables are his test split, whose hadron
#: pairs hold fewer 40%+ overlap pairs, so the hadron η here is lower (README, Validation targets).
TAMAS_V3_ETA: dict[str, dict[str, float]] = {
    "hw1": {"proton": 0.240, "pion": 0.251, "electron": 0.175},
    "epic7": {"proton": 0.476, "pion": 0.484, "electron": 0.443},
}

FILL = "#e8e7e1"        # the landscape's grey step fill (1.21:1 on the face; every line >= 3.0:1 on it)
OUTLINE = "#7d7c76"     # its step outline (4.1:1 on the face)


@dataclass(frozen=True)
class NamedStyle:
    key: str
    label: str
    colour: str
    linestyle: object
    channels13: bool = True     # False: outside the 13-channel space, no percentile


#: The named partitions' identity on F4 and F5. Colours chosen for >= 3:1 on the face and on the landscape's fill and
#: >= 12 CIEDE2000 between every pair under normal vision, deuteranopia and protanopia (``colour_report``); the dash
#: pattern is a second cue and every line is labelled directly. hw#1 keeps the deck's readout orange.
NAMED_STYLE: dict[str, NamedStyle] = {
    "optimum": NamedStyle("optimum", "optimum (DP)", "#0072b2", "-"),
    "A": NamedStyle("A", "A: DP, widths ≤ 10", "#4e7f7b", (0, (5, 2))),
    "B": NamedStyle("B", "B: best 2/3/8 order", "#7e4909", (0, (8, 2, 2, 2))),
    "hw1": NamedStyle("hw1", "hw#1", style.READOUT_STYLE["hw1"].colour, "-"),
    "dp6": NamedStyle("dp6", "DP, widths ≤ 6", "#321756", (0, (3, 1.5, 1, 1.5))),
    "quantile": NamedStyle("quantile", "equal-energy quantiles", "#003616", (0, (6, 1.5, 1.5, 1.5, 1.5, 1.5))),
    "uniform": NamedStyle("uniform", "near uniform", "#8c6652", (0, (10, 3))),
    "epic8": NamedStyle("epic8", "ePIC 8 ch", style.INK2, (0, (1, 1.6)), channels13=False),
    "epic7": NamedStyle("epic7", "ePIC 7 ch", style.INK, (0, (1, 1.6)), channels13=False),
}


def colour_report(keys: Sequence[str] | None = None) -> dict:
    """Contrast of each named colour on the face and on the fill, and the closest pair in three visions."""
    ks = list(keys or NAMED_STYLE)
    cs = [NAMED_STYLE[k].colour for k in ks]
    worst, (a, b, vision) = colour.worst_pair(cs)
    return {"contrast_face": {k: round(colour.contrast(NAMED_STYLE[k].colour, style.FACE), 2) for k in ks},
            "contrast_fill": {k: round(colour.contrast(NAMED_STYLE[k].colour, FILL), 2) for k in ks},
            "worst_pair_de2000": round(worst, 1), "worst_pair": [a, b, vision]}


# ------------------------------------------------------------------------------------------------ selections --

def class_key(lo: float, hi: float | None) -> str:
    return f"d{lo:g}_{'inf' if hi is None else f'{hi:g}'}"


def fine_classes(d_edges: Sequence[float], lo: float, hi: float | None) -> list[int]:
    """The fine classes [e_k, e_k+1) of ``d_edges`` making up [lo, hi); lo and hi must be edges (hi None = open top)."""
    e = [float(v) for v in d_edges]
    top = math.inf if hi is None else float(hi)
    if lo not in e or top not in e:
        raise ValueError(f"[{lo}, {hi}) mm is not a union of the fine D classes {e}")
    return [k for k in range(len(e) - 1) if e[k] >= lo and e[k + 1] <= top]


@dataclass
class Selection:
    """Summed oracle sums of some D classes, with the per-group sums for the jackknife."""

    label: str
    classes: list[int]
    W: np.ndarray               # (L + 1, L + 1)
    M: int
    lf: np.ndarray              # (L,), sum over pairs of the per-layer fraction of E_tot
    Wg: np.ndarray              # (G, L + 1, L + 1)
    Mg: np.ndarray              # (G,)
    lfg: np.ndarray             # (G, L)
    n_mixing: int = 0           # pairs with at least one shared tower: the only ones W rests on
    Wt: np.ndarray | None = None    # (G, L + 1, L + 1) per shower group: every pair touching it
    Mt: np.ndarray | None = None    # (G,)
    lft: np.ndarray | None = None   # (G, L)
    notes: dict = field(default_factory=dict)

    @property
    def n_layers(self) -> int:
        return int(self.W.shape[0]) - 1

    @property
    def G(self) -> int:
        return int(self.Mg.size)

    @property
    def drawable(self) -> bool:
        """At least :data:`stats.MIN_N` pairs that mix: below that a class is not drawn (and is counted)."""
        return self.n_mixing >= stats.MIN_N

    @property
    def energy_fraction(self) -> np.ndarray:
        """The mean per-layer fraction of E_tot over the pairs (NaN without pairs)."""
        return self.lf / self.M if self.M > 0 else np.full(self.lf.shape, np.nan)

    def loo(self, g: int) -> tuple[np.ndarray, int, np.ndarray]:
        """W, M and the layer-fraction sum with pair group g left out."""
        return self.W - self.Wg[g], int(self.M - self.Mg[g]), self.lf - self.lfg[g]

    def loo_touch(self, g: int) -> tuple[np.ndarray, int, np.ndarray]:
        """W, M and the layer-fraction sum with every pair touching shower group g left out."""
        return self.W - self.Wt[g], int(self.M - self.Mt[g]), self.lf - self.lft[g]

    @property
    def has_shower_groups(self) -> bool:
        return self.Wt is not None

    def defined(self) -> bool:
        """O1 − O60 > 0: η is defined."""
        return self.M > 0 and partitions.o1(self.W) - partitions.o60(self.W) > 0

    def jackknife(self, fn: Callable[[np.ndarray, int, np.ndarray], float], method: str = "",
                  n: int | None = None) -> stats.Estimate:
        """fn(W, M, lf) with its delete-one-group jackknife, dyadic-robust with the shower groups.

        ``n`` gates it: the mixing pairs by default (η and every quantity of W); pass ``M`` for a mean over all pairs.
        """
        full = _safe(fn, self.W, self.M, self.lf)
        loo = [_safe(fn, *self.loo(g)) for g in range(self.G)]
        touch = [_safe(fn, *self.loo_touch(g)) for g in range(self.G)] if self.has_shower_groups else None
        return stats.jackknife(full if np.isfinite(full) else None, loo, n=self.n_mixing if n is None else n,
                               method=method or self._method(), touch=touch)

    def jackknife_vec(self, fn: Callable[[np.ndarray, int, np.ndarray], np.ndarray],
                      n: int | None = None) -> dict[str, np.ndarray]:
        """A vector-valued fn with an element-wise jackknife: value, lo, hi, se (NaN where not reported)."""
        full = np.asarray(fn(self.W, self.M, self.lf), dtype=np.float64)
        loo = np.stack([np.asarray(fn(*self.loo(g)), dtype=np.float64) for g in range(self.G)])
        touch = (np.stack([np.asarray(fn(*self.loo_touch(g)), dtype=np.float64) for g in range(self.G)])
                 if self.has_shower_groups else None)
        gate = self.n_mixing if n is None else n
        out = {k: np.full(full.shape, np.nan) for k in ("value", "lo", "hi", "se")}
        for i in range(full.size):
            e = stats.jackknife(full[i] if np.isfinite(full[i]) else None, loo[:, i], n=gate,
                                method=self._method(), touch=None if touch is None else touch[:, i])
            for k in out:
                v = getattr(e, k)
                out[k][i] = np.nan if v is None else v
        return out

    def _method(self) -> str:
        return jackknife_method(self.G, self.has_shower_groups)


def _safe(fn, *args) -> float:
    try:
        v = float(fn(*args))
    except ValueError:
        return float("nan")
    return v


def _sum_classes(oracle: dict, classes: list[int], label: str) -> Selection:
    W = np.asarray(oracle["W"], dtype=np.float64)
    L1 = W.shape[-1]
    L = L1 - 1
    G = int(np.asarray(oracle["W_groups"]).shape[1])
    idx = list(classes)
    touch = "W_touch_groups" in oracle
    if not idx:
        zg = (np.zeros((G, L1, L1)), np.zeros(G, np.int64), np.zeros((G, L))) if touch else (None, None, None)
        return Selection(label, [], np.zeros((L1, L1)), 0, np.zeros(L), np.zeros((G, L1, L1)), np.zeros(G, np.int64),
                         np.zeros((G, L)), 0, *zg)

    def summed(key, dtype=np.float64):
        return np.asarray(oracle[key], dtype=dtype)[idx].sum(axis=0)

    tg = ((summed("W_touch_groups"), summed("M_touch_groups", np.int64), summed("layer_frac_sum_touch_groups"))
          if touch else (None, None, None))
    return Selection(label, idx, W[idx].sum(axis=0), int(np.asarray(oracle["M"])[idx].sum()),
                     summed("layer_frac_sum"), summed("W_groups"), summed("M_groups", np.int64),
                     summed("layer_frac_sum_groups"), int(summed("pairs_with_shared_tower", np.int64)), *tg)


def select(oracle: dict, lo: float, hi: float | None) -> Selection:
    """The merged class [lo, hi) mm (sum of its fine classes; the D-undefined pairs are never in one)."""
    edges = [float(v) for v in np.asarray(oracle["d_edges_mm"], dtype=np.float64)]
    return _sum_classes(oracle, fine_classes(edges, lo, hi), style.d_label(lo, hi))


def select_all(oracle: dict) -> Selection:
    """All pairs: every fine class and the last, D-undefined one."""
    k = int(np.asarray(oracle["M"]).size)
    sel = _sum_classes(oracle, list(range(k)), "all pairs")
    sel.notes["pairs_without_d"] = int(np.asarray(oracle["M"])[-1])
    return sel


# ------------------------------------------------------------------------------------------------- partitions --

def eta_of(widths: Sequence[int]) -> Callable[[np.ndarray, int, np.ndarray], float]:
    w = tuple(int(x) for x in widths)
    return lambda W, M, lf: partitions.eta(W, w)


def eta_optimum_reoptimised(W: np.ndarray, M: int, lf: np.ndarray) -> float:
    if not partitions.o1(W) - partitions.o60(W) > 0:
        return float("nan")
    w, _ = partitions.dp_optimum(W, 13)
    return partitions.eta(W, w)


def named_partitions(sel: Selection) -> dict[str, tuple[int, ...]]:
    """The named partitions of slides 13 and 14 chosen on ``sel`` (all pairs), in :data:`NAMED_STYLE` order.

    B, hw#1 and ePIC 7/8 exist only on 60 layers; with another layer count they are left out.
    """
    W, L = sel.W, sel.n_layers
    out: dict[str, tuple[int, ...]] = {}
    out["optimum"] = partitions.dp_optimum(W, 13)[0]
    out["A"] = partitions.dp_extreme(W, 13, max_width=10)[0]
    if L == 60:
        out["B"] = partitions.best_ordering(W).widths
        out["hw1"] = tuple(partitions.HW1)
    if 13 * 6 >= L:
        out["dp6"] = partitions.dp_optimum(W, 13, max_width=6)[0]
    frac = sel.energy_fraction
    if np.all(np.isfinite(frac)) and frac.sum() > 0:
        out["quantile"] = partitions.energy_quantile(frac, 13)
    out["uniform"] = partitions.near_uniform(L, 13)
    if L == 60:
        out["epic8"] = EPIC8
        out["epic7"] = EPIC7
    return out


def widths_text(widths: Sequence[int]) -> str:
    return " ".join(str(int(w)) for w in widths)


def half_width(e: stats.Estimate) -> float | None:
    if e.lo is None or e.hi is None:
        return None
    return 0.5 * (e.hi - e.lo)


def pm_text(e: stats.Estimate, nd: int = 3) -> str:
    """"η = 0.143 ± 0.002" (the 95% half-width), "± < 0.001" when it rounds to nothing, no ± without an interval."""
    if e.value is None:
        return "η undefined"
    s = f"η = {style.num(e.value, nd)}"
    h = half_width(e)
    if h is None:
        return s
    return s + (f" ± < {10.0 ** -nd:.{nd}f}" if h < 0.5 * 10.0 ** -nd else f" ± {style.num(h, nd)}")


def jackknife_method(G: int, shower_groups: bool = True) -> str:
    if not shower_groups:
        return (f"95% delete-one-group jackknife ({G} groups of pairs; these aggregates carry no shower groups, so "
                "pairs that share a shower are treated as independent)")
    return (f"95% delete-one-group jackknife, dyadic-robust: {G} groups of pairs and {G} of showers, variance "
            "max(V_showers − V_pairs, V_pairs), since pairs that share a shower covary")


def front_layers_holding(share: np.ndarray, level: float) -> int | None:
    """The number of front layers whose shares add up to ``level`` of the total (None without a finite share)."""
    s = np.asarray(share, dtype=np.float64)
    if not np.all(np.isfinite(s)) or not s.sum() > 0:
        return None
    c = np.cumsum(s) / s.sum()
    return int(np.searchsorted(c, level - 1e-12) + 1)
