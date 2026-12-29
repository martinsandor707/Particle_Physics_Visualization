"""F3, slide 12, "Separating two showers": the split-deposit error per 5-GeV/c momentum bin, in three separation
classes, drawn by the dashboard's own per-bin card (``calosrv/static/js/panels/perf_bins.js``).

**What is plotted.** For each shower slot of a pair whose separation D lies in the class, Ê = Σ E·s is the deposit
the segmentation network of one readout assigns to that shower and E = Σ E·t its true deposit. The card's quantity is
either the median |Ê − E|/E (``median_rel``, the default; showers with E ≤ 0 or non-finite are left out, as calosrv's
``point()`` drops true ≤ 0) or the RMSE of Ê − E in GeV (``rmse``). Both showers of every pair are pooled in one
series per readout: v3's A/B labels are arbitrary.

**The classes** are D 0–20 mm (inseparable), 100–200 mm and 500–1000 mm (separated). The middle one was 20–50 mm,
which draws almost what 0–20 mm does; Martin (2026-12-13) asked for a separation where the error has started to grow
but the two showers are not yet inseparable. On the full run's proton pairs the median split error over all p is
6.7–7.8% at 100–200 mm, against 14.9–15.7% at 0–20, 12.9–14.4% at 20–50 and 0.8% at 500–1000 mm (point estimates
of ePIC 7, hw#1 and 60 layers). F6's closest panel is the same D class; F8's pair is picked at an entry separation of
100–200 mm, a different distance (``f8_select``).

**The card's payload is calosrv's.** Per class it is ``performance_bins.build`` over hand-made columns: one row per
shower slot, its 5-GeV/c bin (0–5 … 75–80, p = 80 in the top bin), its true deposit and the three readouts' split
deposits in the card's three frame series. The frames only carry the colours: ``lab`` (green) is ePIC 7, ``trans``
(orange) hw#1 and ``local`` (purple, recoloured to the deck's blue by the renderer) 60 layers. Each series is
relabelled with its readout.

**Intervals: a two-way bootstrap over pairs and showers.** Ê_A − E_A = −(Ê_B − E_B), so the two showers of a pair are
not independent, and the v3 test pairs reuse their showers (about two pairs per shower), so two pairs that share a
shower are not independent either. The card's i.i.d. intervals would be too narrow on both counts. They are replaced,
before ``as_dict()``, by the two-way bootstrap of ``stats`` (``cluster_quantiles`` for the median, ``cluster_means``
of (Ê − E)² for the RMSE, both with ``showers``): 1,000 resamples of the class's pairs, seed (42, 12, class index),
and 1,000 pigeonhole resamples of its showers, seed (42, 12, class index, 99), each shared by every readout and bin.
The interval is the pair bootstrap's percentile interval widened to the dyadic-robust variance
max(V_pig − 2·V_pair, V_pair) (``stats.summarise``). Each cluster point is checked against calosrv's own point
(relative 10⁻¹²); a mismatch raises.

**Gates count pairs.** A bin whose values come from fewer than 20 pairs carries no interval, so the card draws it
faded (it fades exactly the points without an interval), and it does not set the y range (``drives_scale``). Each
point's N stays its number of showers; ``n_pairs`` (and ``<quantity>_n_pairs``) travel beside it.

**One y range for the three classes.** Per quantity, the top is ``nice_top`` of the largest upper interval end among
the points with N_pairs ≥ 20 across the three classes and readouts. calosrv's ``y_axis`` rules then apply with the
pairs gate: a weaker point beyond the top is clipped by the card, listed with its true value and counted; with no
strong point anywhere the range is provisional, set by the weak points' values.

The card's MAE and bias are left out of the payload: their intervals would be the i.i.d. ones.
"""

from __future__ import annotations

import importlib.util
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from calosrv.encode.numbers import SIGNIFICANT, sig
from calosrv.query import performance_bins as pb
from calosrv.stats import median as cmedian
from calosrv.stats import metrics as cmetrics
from calosrv.text import typographic

from . import aggregates, numbers, schema, singles, stats

SLIDE = "12"
SLIDE_SPLIT = "11"
SLIDE_MAE = "14"

#: The separation classes, [lo, hi) mm, in the order of the seed's class index.
CLASSES: tuple[tuple[str, float, float], ...] = (
    ("d0-20", 0.0, 20.0),
    ("d100-200", 100.0, 200.0),
    ("d500-1000", 500.0, 1000.0),
)
#: The card's frame series and the readout each carries (so the card's own colours come out right).
FRAME_READOUT: dict[str, str] = {"lab": "epic7", "trans": "hw1", "local": "60"}
FRAMES: tuple[str, ...] = ("lab", "trans", "local")
METRICS: tuple[str, ...] = ("median_rel", "rmse")
QUANTITY_LABELS = {"median_rel": "Median |Ê − E|/E of the split deposit", "rmse": "RMSE of the split deposit"}
#: The method tag of every interval this figure computes (the card falls back to the quantity's ``interval`` text).
METHOD = "two_way_bootstrap"
#: The pairs gate: an interval and the y range need this many pairs.
MIN_PAIRS = stats.MIN_N
EDGES = stats.P_EDGES_FROM_0
N_BINS = len(EDGES) - 1
#: Tamás's v3 test table (``lib/readout/results/v3/final_test.md``, "Segmentation (test pairs of the 2M sets)"): these
#: tables are those test pairs. Every value is printed to 4 decimals (MAE_w60) or 0.1% (the shower energy error).
REFERENCE_SOURCE = "Tamás's v3 test table (final_test.md), the same test pairs"
#: MAE_w60 over all pairs.
MAE_REFERENCE = {"proton": {"60": 0.1232, "hw1": 0.1288, "epic7": 0.1364},
                 "pion": {"60": 0.1091, "hw1": 0.1137, "epic7": 0.1280},
                 "electron": {"60": 0.0434, "hw1": 0.0462, "epic7": 0.0559}}
#: The pairs' overlap classes (the ``overlap`` column, %; 40 holds every pair from 40% up).
OVERLAP_CLASSES: tuple[int, ...] = (0, 10, 20, 30, 40)
#: MAE_w60 per overlap class, in the order of OVERLAP_CLASSES.
MAE_BY_OVERLAP_REFERENCE = {
    "proton": {"60": (0.0034, 0.0308, 0.1892, 0.2392, 0.2155), "hw1": (0.0040, 0.0345, 0.1969, 0.2481, 0.2246),
               "epic7": (0.0039, 0.0365, 0.2049, 0.2643, 0.2451)},
    "pion": {"60": (0.0032, 0.0282, 0.1732, 0.2157, 0.1944), "hw1": (0.0035, 0.0295, 0.1785, 0.2250, 0.2100),
             "epic7": (0.0038, 0.0348, 0.2002, 0.2526, 0.2370)},
    "electron": {"60": (0.0033, 0.0103, 0.0342, 0.0622, 0.1088), "hw1": (0.0010, 0.0085, 0.0345, 0.0666, 0.1225),
                 "epic7": (0.0014, 0.0094, 0.0395, 0.0823, 0.1495)},
}
#: "median abs rel E_A, shared tower" (%): the median |Ê_A/E_A − 1| of shower A over the pairs with a shared tower.
A_SHARED_REFERENCE = {"proton": {"60": 4.7, "hw1": 5.0, "epic7": 5.4},
                      "pion": {"60": 4.4, "hw1": 4.6, "epic7": 5.6},
                      "electron": {"60": 1.1, "hw1": 1.0, "epic7": 1.3}}
REL_TOL = 1e-12

INTERVAL_TEXT = typographic(
    f"95% interval of a two-way bootstrap: {stats.CLUSTER_REPLICATES:,} resamples of the class's pairs (both showers "
    f"of a pair kept together) and {stats.CLUSTER_REPLICATES:,} of its showers (each pair weighted by its two showers' "
    "draws), each shared by every readout and bin, seeds (42, 12, class index) and (42, 12, class index, 99); the "
    "pair resamples' percentile interval widened to the dyadic-robust variance max(V_showers − 2·V_pairs, V_pairs), "
    f"since pairs that share a shower covary; from N_pairs ≥ {MIN_PAIRS}, none below")
#: The interval's short name, for notes.
INTERVAL_SHORT = "two-way bootstrap over pairs and showers"


def _render_module():
    path = Path(__file__).resolve().parents[1] / "dashboard_look" / "render_perf_bins.py"
    spec = importlib.util.spec_from_file_location("ai4eic_render_perf_bins", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------------------ rows --

def bin_axis() -> pb.BinAxis:
    """The 16 bins 0–5 … 75–80 GeV/c, numbered 0–15 (ints: they seed calosrv's bootstrap)."""
    lo, hi = EDGES[:-1], EDGES[1:]
    return pb.BinAxis(numbers=tuple(range(N_BINS)),
                      labels=tuple(f"{a:g}–{b:g}" for a, b in zip(lo, hi)),
                      p_lo=tuple(float(v) for v in lo), p_hi=tuple(float(v) for v in hi))


@dataclass
class ClassRows:
    """The shower slots of one separation class."""

    name: str
    index: int
    lo: float
    hi: float
    slots: np.ndarray       # slot indices
    pair: np.ndarray        # each row's pair index (the cluster)
    bins: np.ndarray        # int, −1 for none
    true: np.ndarray        # E = Σ E·t
    split: dict[str, np.ndarray]    # readout -> Ê
    #: (n, 2): each row's pair's two showers (``Species.dyads``); None: every pair's showers are its own.
    dyads: np.ndarray | None = None
    #: How the class's pairs share showers (``Species.reuse``), when known.
    reuse: dict | None = None

    def __post_init__(self) -> None:
        if self.dyads is None:
            p = np.asarray(self.pair, dtype=np.int64)
            self.dyads = np.column_stack([2 * p, 2 * p + 1])

    @property
    def n(self) -> int:
        return int(self.slots.size)

    @property
    def n_pairs(self) -> int:
        return int(np.unique(self.pair).size)

    def columns(self) -> dict[str, np.ndarray]:
        """calosrv's ``read_selection`` columns for one shower column ``a``."""
        b = self.bins.astype(np.float64)
        b[self.bins < 0] = np.nan
        cols = {"bin_a": b, "true_a": self.true.astype(np.float64)}
        for frame in FRAMES:
            cols[f"pred_a_{frame}"] = self.split[FRAME_READOUT[frame]].astype(np.float64)
        return cols

    def rel(self, readout: str) -> np.ndarray:
        """|Ê − E|/E where E > 0 and both are finite, else NaN."""
        e, s = self.true, self.split[readout]
        ok = np.isfinite(e) & np.isfinite(s) & (e > 0)
        out = np.full(e.shape, np.nan)
        out[ok] = np.abs(s[ok] - e[ok]) / e[ok]
        return out

    def sq(self, readout: str) -> np.ndarray:
        """(Ê − E)² where both are finite, else NaN."""
        d = self.split[readout] - self.true
        return np.where(np.isfinite(d), d * d, np.nan)


def class_rows(sp: aggregates.Species, index: int) -> ClassRows:
    name, lo, hi = CLASSES[index]
    slots = np.flatnonzero(sp.d_class_mask(lo, hi))
    p = sp.slot("p")[slots]
    return ClassRows(name, index, lo, hi, slots, sp.pair_of_slot[slots], stats.bin_index(p, EDGES),
                     sp.slot("e_true_share")[slots],
                     {r: sp.slot("e_split", r)[slots] for r in FRAME_READOUT.values()},
                     dyads=sp.dyads(slots), reuse=sp.reuse(slots))


def _pairs_per_bin(valid: np.ndarray, pair: np.ndarray, bins: np.ndarray) -> np.ndarray:
    out = np.zeros(N_BINS, np.int64)
    for b in range(N_BINS):
        out[b] = np.unique(pair[valid & (bins == b)]).size
    return out


# -------------------------------------------------------------------------------------- the two-way payload --

@dataclass
class ClassCard:
    """One class's calosrv report with its points' intervals replaced, and the pair counts."""

    rows: ClassRows
    report: pb.MomentumBinReport
    n_pairs: dict[str, dict[str, np.ndarray]]      # quantity -> frame -> per-bin pairs
    payload: dict[str, Any] = field(default_factory=dict)
    #: quantity -> frame -> per-bin √(V/V_pair), the widening for shared showers (NaN without an interval).
    inflation: dict[str, dict[str, np.ndarray]] = field(default_factory=dict)


def _close(a: float | None, b: float | None) -> bool:
    fa = a is not None and np.isfinite(a)
    fb = b is not None and np.isfinite(b)
    if not fa or not fb:
        return fa == fb
    return abs(a - b) <= REL_TOL * max(abs(a), abs(b), 1e-300)


def _interval(value: float | None, reps: np.ndarray, n: int, n_pairs: int, label: str):
    """One point's two-way interval: ((Interval, se, inflation), "") from N_pairs ≥ 20, else (None, why not).

    ``reps`` is the point's two-way replicate set (2B); ``stats.summarise`` combines its halves and withholds the
    interval where more than 2.5% of either half is undefined.
    """
    if value is None or not np.isfinite(value):
        return None, ""
    est = stats.summarise(value, reps, n, METHOD, n_pairs, two_way=True)
    if est.lo is None or est.hi is None:
        if n_pairs < MIN_PAIRS:
            return None, f"N_pairs = {n_pairs}: no interval below N_pairs = {MIN_PAIRS} ({INTERVAL_SHORT})."
        why = est.method.partition("; no interval: ")[2] or "no interval"
        return None, typographic(f"No interval: {why} ({INTERVAL_SHORT}).")
    return (cmetrics.Interval(float(est.lo), float(est.hi), METHOD, label), est.se, est.inflation), ""


def build_card(rows: ClassRows) -> ClassCard:
    """calosrv's report for one class, every median_rel and rmse interval replaced by the two-way bootstrap."""
    report = pb.build(rows.columns(), bin_axis(), "energy", FRAMES, ("a",))
    seed = (42, 12, rows.index)
    readouts = [FRAME_READOUT[f] for f in FRAMES]
    cq = stats.cluster_quantiles([rows.rel(r) for r in readouts], cluster=rows.pair, bins=rows.bins,
                                 n_bins=N_BINS, probs=(0.5,), replicates=stats.CLUSTER_REPLICATES, seed=seed,
                                 showers=rows.dyads)
    sq = [rows.sq(r) for r in readouts]
    m_pt, m_reps, m_n = stats.cluster_means(sq, cluster=rows.pair, bins=rows.bins, n_bins=N_BINS,
                                            replicates=stats.CLUSTER_REPLICATES, seed=seed, showers=rows.dyads)
    label = (f"95% two-way bootstrap over pairs and showers, B = {stats.CLUSTER_REPLICATES:,} each, "
             f"seed 42/12/{rows.index}")
    n_pairs: dict[str, dict[str, np.ndarray]] = {"median_rel": {}, "rmse": {}}
    inflation: dict[str, dict[str, np.ndarray]] = {"median_rel": {}, "rmse": {}}
    for s, series in enumerate(report.series):
        frame = series.coord_system
        assert FRAME_READOUT[frame] == readouts[s], "calosrv's series order is the frames' order"
        n_pairs["median_rel"][frame] = cq.n_clusters[s].copy()
        n_pairs["rmse"][frame] = _pairs_per_bin(np.isfinite(sq[s]), rows.pair, rows.bins)
        for q in METRICS:
            inflation[q][frame] = np.full(N_BINS, np.nan)
        for b, p in enumerate(series.points):
            where = f"{rows.name} {readouts[s]} bin {b}"
            # median_rel
            mr = float(cq.point[s, b, 0])
            if not _close(mr, p.median_rel.value) or int(cq.n[s, b]) != p.median_rel.n:
                raise RuntimeError(f"F3 {where}: cluster median {mr} (n {int(cq.n[s, b])}) differs from calosrv's "
                                   f"{p.median_rel.value} (n {p.median_rel.n})")
            ncl = int(cq.n_clusters[s, b])
            got, why = _interval(mr if np.isfinite(mr) else None, cq.replicates[s, b, 0], int(cq.n[s, b]), ncl,
                                 label)
            note = "" if got is not None else ("No values in this selection." if p.median_rel.value is None else why)
            if got is not None:
                inflation["median_rel"][frame][b] = got[2]
            p.median_rel = cmedian.MedianEstimate(p.median_rel.value, p.median_rel.n,
                                                  None if got is None else got[0], None, None, note)
            # rmse
            mean = float(m_pt[s, b])
            rm = math.sqrt(mean) if np.isfinite(mean) else None
            if not _close(rm, p.rmse.value) or int(m_n[s, b]) != (p.rmse.n if p.rmse.value is not None else 0):
                raise RuntimeError(f"F3 {where}: cluster RMSE {rm} (n {int(m_n[s, b])}) differs from calosrv's "
                                   f"{p.rmse.value} (n {p.rmse.n})")
            npr = int(n_pairs["rmse"][frame][b])
            got, why = _interval(rm, np.sqrt(m_reps[s, b]), int(m_n[s, b]), npr, label)
            note = "" if got is not None else ("No showers in this selection." if rm is None else why)
            if got is not None:
                inflation["rmse"][frame][b] = got[2]
            p.rmse = cmetrics.Estimate(p.rmse.value, None if got is None else got[1],
                                       None if got is None else got[0], int(m_n[s, b]), note)
    return ClassCard(rows, report, n_pairs, inflation=inflation)


# --------------------------------------------------------------------------------------------- the y range --

@dataclass(frozen=True)
class Mark:
    """One point of one quantity: where it reaches and whether it carries the weight to set the range."""

    series: str
    bin: int
    n: int
    value: float
    lo: float | None
    hi: float | None
    strong: bool
    n_pairs: int | None = None

    @property
    def reach(self) -> float:
        return self.hi if self.hi is not None else self.value


def marks_of(series: Sequence[pb.Series], axis: pb.BinAxis, quantity: str,
             strong: Callable[[pb.Series, int, pb.Point], bool],
             n_pairs: Callable[[pb.Series, int], int | None] = lambda s, i: None) -> list[Mark]:
    """The points of ``quantity`` in calosrv's order (series, then bin); unsigned quantities only."""
    if quantity in pb.SIGNED:
        raise ValueError(f"{quantity} is signed; F3 draws unsigned quantities only")
    out = []
    for s in series:
        for i, p in enumerate(s.points):
            value, lo, hi = p.triple(quantity)
            if value is None:
                continue
            out.append(Mark(s.key, axis.numbers[i], p.n, value, lo, hi, bool(strong(s, i, p)), n_pairs(s, i)))
    return out


def shared_top(groups: Sequence[Sequence[Mark]]) -> tuple[float | None, bool]:
    """(top, provisional) over every group: the strong points' reaches, else the weak points' values."""
    strong = [m.reach for g in groups for m in g if m.strong]
    provisional = not strong
    basis = [m.value for g in groups for m in g if not m.strong] if provisional else strong
    peak = max(basis, default=None)
    return (pb.nice_top(peak) if peak is not None and peak > 0 else None), provisional


def y_block(marks: Sequence[Mark], top: float | None, provisional: bool, *, floor: int = cmetrics.SHOW_CI_BELOW_N,
            count: str = "N", scope: str = "", digits: int = SIGNIFICANT) -> dict[str, Any]:
    """calosrv's ``y_axis`` block for one payload, against a given top (shared across payloads or not).

    With ``top`` from :func:`shared_top` over these marks alone, ``floor`` 15, ``count`` "N" and no ``scope`` this is
    ``performance_bins.y_axis`` exactly (``tests/test_fig_f3.py`` holds it to that).
    """
    overflow, n_over = [], 0
    if top is not None:
        for m in sorted((m for m in marks if not m.strong), key=lambda m: -m.reach):
            if m.reach <= top:
                continue
            n_over += 1
            if len(overflow) < pb.MAX_OVERFLOW_LISTED:
                entry = {"series": m.series, "bin": m.bin, "n": m.n, "value": sig(m.value, digits),
                         "lo": sig(m.lo, digits), "hi": sig(m.hi, digits)}
                if m.n_pairs is not None:
                    entry["n_pairs"] = m.n_pairs
                overflow.append(entry)
    out: dict[str, Any] = {"value": sig(top, digits), "min": None if top is None else sig(0.0, digits),
                           "provisional": provisional, "overflow": overflow, "n_overflow": n_over, "signed": False}
    plural = n_over != 1
    if provisional:
        out["note"] = typographic(
            f"Provisional: no point reaches {count} = {floor}{scope}, so this range comes from the values of "
            "under-powered points, whiskers excluded.")
        if n_over:
            out["note"] += typographic(
                f" {n_over} point{'s' if plural else ''} reach{'' if plural else 'es'} "
                "beyond it with a whisker: clipped, with the true values listed.")
    elif n_over:
        out["note"] = typographic(
            f"{n_over} under-powered point{'s' if plural else ''} ({count} < {floor}) "
            f"exceed{'' if plural else 's'} the range: clipped, with the true values listed.")
    return out


def _card_marks(card: ClassCard, quantity: str) -> list[Mark]:
    np_ = card.n_pairs[quantity]
    return marks_of(card.report.series, card.report.axis, quantity,
                    strong=lambda s, i, p: int(np_[s.coord_system][i]) >= MIN_PAIRS,
                    n_pairs=lambda s, i: int(np_[s.coord_system][i]))


def shared_y_max(cards: Sequence[ClassCard]) -> list[dict[str, dict[str, Any]]]:
    """Per card, its ``y_max`` block per quantity, the top shared by every card."""
    out: list[dict[str, dict[str, Any]]] = [{} for _ in cards]
    names = ", ".join(c.rows.name for c in cards)
    for q in METRICS:
        marks = [_card_marks(c, q) for c in cards]
        top, provisional = shared_top(marks)
        for k, m in enumerate(marks):
            block = y_block(m, top, provisional, floor=MIN_PAIRS, count="N_pairs",
                            scope=" in any of the separation classes")
            block["gate"] = f"N_pairs >= {MIN_PAIRS}"
            block["shared_across"] = names
            out[k][q] = block
    return out


# --------------------------------------------------------------------------------------------- the payload --

def _notes(rows: ClassRows) -> dict[str, str]:
    notes = {
        "showers": (
            "Both showers of every pair whose separation D lies in the class are pooled in one series per readout "
            "(the v3 tables' A/B labels are arbitrary). Each point's N counts showers; n_pairs counts the pairs "
            "they come from."),
        "own_bin": (
            "Each shower is placed in its own 5-GeV/c bin of its incident momentum p ([lo, lo + 5), p = 80 in the "
            "top bin), because the two showers of a pair carry two momenta."),
        "frames": (
            "The three series are the segmentation networks of three readouts: ePIC 7 channels in the card's "
            "absolute-frame slot, hw#1 (13 channels) in the per-shower translated slot and 60 layers in the local "
            "slot. The slots only give the card's colours; no frame is involved."),
        "quantity": (
            "Ê = Σ E·s is the deposit the readout's segmentation network assigns to the shower (s its share of each "
            "hit row's energy E), and E = Σ E·t the shower's true deposit. The median relative error leaves out "
            "showers with E ≤ 0 (counted in excluded.nonpositive_true); the RMSE keeps every finite (Ê, E)."),
        "calibration": "Ê and E are deposits in the same units; no calibration is applied.",
        "whiskers": (
            "Every whisker is the 95% interval of the aggregate it sits on: a two-way bootstrap over pairs and "
            "showers, because Ê_A − E_A = −(Ê_B − E_B) makes the two showers of a pair dependent, and the test pairs "
            "reuse their showers, so pairs that share a shower are dependent too. The pair resamples' percentile "
            "interval is widened to the dyadic-robust variance (the factor is <q>_dyadic_inflation per point). A "
            f"point from fewer than {MIN_PAIRS} pairs has no interval and is drawn faded; a point of one shower is "
            "drawn as a dot."),
        "scale": (
            f"A point sets the y range from N_pairs = {MIN_PAIRS}. The range is shared by the three separation "
            "classes, so the panels compare directly. Weaker points above it are clipped, with their true values in "
            "y_max.overflow; with no such point in any class the range is provisional, set by point values only."),
        "separation": (
            f"Separation class {rows.name}: {rows.lo:g} ≤ D < {rows.hi:g} mm, D the pair's centroid_AB_distance "
            "(the 3-D distance between the two showers' absolute-frame centroids)."),
        "omitted": (
            "The card's MAE and bias are not in this payload: their intervals would be the i.i.d. ones."),
    }
    return {k: typographic(v) for k, v in notes.items()}


def payload_of(card: ClassCard, y_max: dict[str, dict[str, Any]], drawn: str) -> dict[str, Any]:
    """The route envelope's block: calosrv's ``as_dict()``, relabelled and made true for this figure."""
    rows = card.rows
    block = card.report.as_dict(keep_order=False)
    quantities = {q: dict(block["quantities"][q]) for q in METRICS}
    quantities["median_rel"].update(
        label=QUANTITY_LABELS["median_rel"],
        definition=typographic("median |Ê − E|/E over the showers with E > 0; Ê = Σ E·s the split deposit, "
                               "E = Σ E·t the true deposit"),
        interval=INTERVAL_TEXT)
    quantities["rmse"].update(
        label=QUANTITY_LABELS["rmse"],
        definition=typographic("√mean (Ê − E)² over every finite (Ê, E); Ê = Σ E·s the split deposit, "
                               "E = Σ E·t the true deposit"),
        interval=INTERVAL_TEXT)
    block["quantities"] = quantities
    drop = ("mae", "mae_se", "mae_lo", "mae_hi", "bias", "bias_lo", "bias_hi")
    for s, series in zip(block["series"], card.report.series):
        frame = series.coord_system
        readout = FRAME_READOUT[frame]
        for k in drop:
            s.pop(k, None)
        s["label"] = schema.READOUT_LABELS[readout]
        s["readout"] = readout
        npr = {q: [int(v) for v in card.n_pairs[q][frame]] for q in METRICS}
        s["n_pairs"] = npr["rmse"]
        s["median_rel_n_pairs"] = npr["median_rel"]
        s["rmse_n_pairs"] = npr["rmse"]
        s["drives_scale"] = [v >= MIN_PAIRS for v in npr[drawn]]
        s["median_rel_method"] = [METHOD if p.median_rel.interval is not None else None for p in series.points]
        s["rmse_method"] = [METHOD if p.rmse.interval is not None else None for p in series.points]
        for q in METRICS:
            f = card.inflation.get(q, {}).get(frame)
            s[f"{q}_dyadic_inflation"] = ([None if not np.isfinite(v) else float(v) for v in f] if f is not None
                                          else [None] * N_BINS)
    block["y_max"] = y_max
    block["thresholds"] = {"interval": MIN_PAIRS, "order_statistic": MIN_PAIRS, "scale": MIN_PAIRS,
                           "bootstrap": MIN_PAIRS, "counted_in": "pairs"}
    block["bootstrap"] = {
        "replicates": stats.CLUSTER_REPLICATES,
        "seed": [42, 12, rows.index],
        "pigeonhole_seed": list(stats.pigeonhole_seed((42, 12, rows.index))),
        "seed_rule": ("numpy SeedSequence((42, 12, class index)), class index "
                      + ", ".join(str(i) for i in range(len(CLASSES))) + " for "
                      + ", ".join(name for name, _, _ in CLASSES) + ": "
                      "each replicate resamples the class's pairs with replacement; SeedSequence((42, 12, "
                      "class index, 99)): each replicate resamples the class's showers with replacement and weights "
                      "each pair by the product of its two showers' draws (the pigeonhole bootstrap). Every readout "
                      "and bin of the class reads the same resamples"),
        "sampler": ("two-way bootstrap (ai4eic.stats.cluster_quantiles and cluster_means with showers, "
                    "ai4eic.stats.summarise): the pair resamples' percentile interval widened about the value by "
                    "√(V/V_pair), V = max(V_pig − 2·V_pair, V_pair) the dyadic-robust variance"),
    }
    block["notes"] = _notes(rows)
    block["separation"] = {"class": rows.name, "d_lo_mm": rows.lo, "d_hi_mm": rows.hi, "n_showers": rows.n,
                           "n_pairs": rows.n_pairs, "shower_reuse": rows.reuse}
    block["drawn_quantity"] = drawn
    return block


# ------------------------------------------------------------------------------------------------- numbers --

def mae_w60_forms(sae: np.ndarray, e_tot: np.ndarray, showers: np.ndarray | None = None,
                  seed=(42, 14)) -> tuple[stats.Estimate, stats.Estimate]:
    """(A) the mean over pairs of sae/e_tot; (B) Σ sae / Σ e_tot. Both with the two-way bootstrap of ``stats``.

    ``showers`` (n_pairs, 2): each pair's two showers (``Species.pair_dyads``); None counts every pair's showers as
    its own. Pairs share showers, so neither a Student-t interval over pairs nor calosrv's linearised ratio (pairs as
    independent clusters) would be wide enough. One set of resamples serves both forms: (B) is the ratio of the
    replicates' means of sae and e_tot. Pairs with e_tot > 0 and both sums finite only. Both are gated as everywhere:
    a value from 2 pairs, an interval from 20.
    """
    sae = np.asarray(sae, dtype=np.float64)
    e_tot = np.asarray(e_tot, dtype=np.float64)
    k = np.arange(sae.size, dtype=np.int64)
    dy = np.column_stack([2 * k, 2 * k + 1]) if showers is None else np.asarray(showers)
    ok = np.isfinite(sae) & np.isfinite(e_tot) & (e_tot > 0)
    a, d, dy = sae[ok], e_tot[ok], dy[ok]
    n = int(a.size)
    method_a = f"mean over pairs; {INTERVAL_SHORT}"
    method_b = f"ratio of sums over pairs; {INTERVAL_SHORT}"
    if n == 0:
        return stats.Estimate(None, n=0, method=method_a), stats.Estimate(None, n=0, method=method_b)
    pt, reps, _ = stats.cluster_means([a / d, a, d], cluster=np.arange(n), bins=np.zeros(n, np.int64), n_bins=1,
                                      replicates=stats.CLUSTER_REPLICATES, seed=seed, showers=dy)
    form_a = stats.summarise(float(pt[0, 0]), reps[0, 0], n, method_a, n, two_way=True)
    form_b = stats.ratio_estimate(float(pt[1, 0]), reps[1, 0], float(pt[2, 0]), reps[2, 0], n, method_b, n,
                                  two_way=True)
    return form_a, form_b


def smaller_split_error(sp: aggregates.Species, readout: str) -> np.ndarray:
    """Per pair, |Ê/E − 1| of the shower with the smaller true deposit (slot 2k + smaller[k]); NaN where E ≤ 0."""
    k = np.arange(sp.n_pairs, dtype=np.int64)
    return _slot_split_error(sp, readout, 2 * k + np.asarray(sp.pairs["smaller"], dtype=np.int64))


def a_split_error(sp: aggregates.Species, readout: str) -> np.ndarray:
    """Per pair, |Ê_A/E_A − 1| of shower A (slot 2k), Tamás's "shower energy error"; NaN where E_A ≤ 0."""
    return _slot_split_error(sp, readout, 2 * np.arange(sp.n_pairs, dtype=np.int64))


def _slot_split_error(sp: aggregates.Species, readout: str, slot: np.ndarray) -> np.ndarray:
    e = sp.slot("e_true_share")[slot]
    s = sp.slot("e_split", readout)[slot]
    out = np.full(e.shape, np.nan)
    ok = np.isfinite(e) & np.isfinite(s) & (e > 0)
    out[ok] = np.abs(s[ok] / e[ok] - 1.0)
    return out


def add_numbers(sp: aggregates.Species, cards: Sequence[ClassCard], nb: numbers.Numbers) -> None:
    sname = sp.name
    readouts = [FRAME_READOUT[f] for f in FRAMES]
    # slide 12: the class's median split error over every p
    for card in cards:
        rows = card.rows
        cq = stats.cluster_quantiles([rows.rel(r) for r in readouts], cluster=rows.pair,
                                     bins=np.zeros(rows.n, np.int64), n_bins=1, probs=(0.5,),
                                     replicates=stats.CLUSTER_REPLICATES, seed=(42, 12, rows.index, 1),
                                     showers=rows.dyads)
        for s, r in enumerate(readouts):
            est = cq.quantile(s, 0, 0.5)
            nb.add(SLIDE, f"split_median_rel.{sname}.{rows.name}.{r}",
                   f"{sname} {schema.READOUT_LABELS[r]} median |Ê − E|/E, {rows.lo:g} ≤ D < {rows.hi:g} mm", est,
                   unit="%", scale=100.0, n_pairs=int(cq.n_clusters[s, 0]),
                   definition=(f"median over every shower of the pairs with {rows.lo:g} ≤ D < {rows.hi:g} mm (all p) "
                               "of |Ê − E|/E, Ê = Σ E·s the split deposit of this readout's segmentation network, "
                               "E = Σ E·t the true deposit, showers with E ≤ 0 left out; both showers of a pair "
                               "pooled, and pairs share showers, so the interval is the two-way bootstrap over "
                               "pairs and showers."),
                   species=sname, readout=r, d_class=rows.name)
        nonpos = int(np.count_nonzero(~(np.isfinite(rows.true) & (rows.true > 0))))
        nb.add(SLIDE, f"split_excluded_e.{sname}.{rows.name}",
               f"{sname} {rows.name}: showers with E ≤ 0 left out of the median", nonpos, n=rows.n,
               n_pairs=rows.n_pairs,
               definition="shower slots of the class whose true deposit E is ≤ 0 or not finite: no relative error; "
                          "they stay in the RMSE.", species=sname, d_class=rows.name)
    d = sp.slot("d")
    in_class = np.zeros(sp.n_slots, bool)
    for _, lo, hi in CLASSES:
        in_class |= sp.d_class_mask(lo, hi)
    nan_d = int(np.count_nonzero(~np.isfinite(d)))
    outside = int(np.count_nonzero(np.isfinite(d) & ~in_class))
    nb.add(SLIDE, f"split_excluded_d.{sname}", f"{sname}: shower slots in no separation class", nan_d + outside,
           n=sp.n_slots, definition="shower slots whose D is not finite, or lies outside "
                                    + ", ".join(f"[{lo:g}, {hi:g})" for _, lo, hi in CLASSES) + " mm: not in F3.",
           nan_d=nan_d, outside_classes=outside, species=sname)

    # slide 11: the "4.3%" family
    shared = np.asarray(sp.pairs["n_shared_towers"]) > 0
    for r in readouts:
        v = smaller_split_error(sp, r)
        code = singles.SERIES_CODE[r]
        base = (f"per pair, the shower with the smaller true deposit (the pair's smaller flag); "
                f"|Ê/E − 1| with Ê = Σ E·s its split deposit by the {schema.READOUT_LABELS[r]} segmentation network "
                "and E = Σ E·t its true deposit, pairs with E ≤ 0 left out; median over ")
        for tag, sel, what in (("shared", shared, "the pairs with at least one shared tower (n_shared_towers > 0)"),
                               ("all", np.ones(sp.n_pairs, bool), "all pairs")):
            idx = np.flatnonzero(sel)
            cq = stats.cluster_quantiles([v[idx]], cluster=idx, bins=np.zeros(idx.size, np.int64), n_bins=1,
                                         probs=(0.5,), replicates=stats.CLUSTER_REPLICATES, seed=(42, 11, code),
                                         showers=sp.pair_dyads(idx))
            est = cq.quantile(0, 0, 0.5)
            nb.add(SLIDE_SPLIT, f"smaller_split_error.{sname}.{r}.{tag}",
                   f"{sname} {schema.READOUT_LABELS[r]} median |Ê/E − 1| of the smaller shower, {what}", est,
                   unit="%", scale=100.0, n_pairs=est.n,
                   definition=base + what + ". One value per pair, but pairs share showers, so the interval is the "
                                            f"two-way bootstrap over pairs and showers, seeds (42, 11, {code}) and "
                                            f"(42, 11, {code}, 99).",
                   species=sname, readout=r, subset=tag)
        # Tamás's own form of it, shower A instead of the smaller one: the check of the split deposits
        idx = np.flatnonzero(shared)
        cq = stats.cluster_quantiles([a_split_error(sp, r)[idx]], cluster=idx, bins=np.zeros(idx.size, np.int64),
                                     n_bins=1, probs=(0.5,), replicates=stats.CLUSTER_REPLICATES,
                                     seed=(42, 11, code, 1), showers=sp.pair_dyads(idx))
        est = cq.quantile(0, 0, 0.5)
        ref = A_SHARED_REFERENCE.get(sname, {}).get(r)
        extra_a: dict[str, Any] = {"species": sname, "readout": r, "subset": "shared"}
        if ref is not None:
            diff = None if est.value is None else 100.0 * est.value - ref
            extra_a.update(reference=ref, reference_source=REFERENCE_SOURCE, difference=diff)
        nb.add(SLIDE_SPLIT, f"a_split_error.{sname}.{r}.shared",
               f"{sname} {schema.READOUT_LABELS[r]} median |Ê_A/E_A − 1| of shower A, pairs with a shared tower",
               est, unit="%", scale=100.0, n_pairs=est.n,
               definition=(f"per pair, shower A; |Ê_A/E_A − 1| with Ê_A = Σ E·s its split deposit by the "
                           f"{schema.READOUT_LABELS[r]} segmentation network and E_A = Σ E·t its true deposit, pairs "
                           "with E_A ≤ 0 left out; median over the pairs with at least one shared tower. Tamás's "
                           "\"median abs rel E_A, shared tower\" of his v3 test table, and the metric of the "
                           "draft slide 11's \"4.3%\", which is his final comparison of 2026-12-02 (proton, hw#1, "
                           "the 15,000 test pairs of the earlier balanced set; \"was 21.4%\" there is the retrained "
                           "old architecture's). Interval: the two-way bootstrap over pairs and showers, seeds "
                           f"(42, 11, {code}, 1) and (42, 11, {code}, 1, 99)."),
               note=("Tamás's value is printed to 0.1%, so a difference below 0.05 points is not resolved."
                     if ref is not None else ""),
               **extra_a)

    # slides 11 and 14: MAE_w60
    e_tot = np.asarray(sp.pairs["e_tot"], dtype=np.float64)
    defn = ("MAE_w60 = the mean over pairs of Σ E|s − t| / Σ E over the pair's hit rows (s the readout's "
            "segmentation share of a row, t the true share), with the 95% interval of the two-way bootstrap over "
            "pairs and showers (pairs share showers). The packer's manifest check checks.mae_w60_from_rows_max "
            "(≤ 1e−6 between MAE_w60 recomputed from the rows and the packer's final scoring) confirms the scoring "
            "used this per-pair mean.")
    defn_b = ("MAE_w60 = Σ over pairs of Σ E|s − t| divided by Σ over pairs of Σ E: the ratio of sums, "
              "reported beside the mean over pairs, with the same two-way bootstrap (the ratio of each resample's "
              "sums).")
    which = ("Both forms are reported; a slide quotes the one that matches Tamás's table to 1e−4 "
             "(README, MAE_w60), and neither until one does.")
    dyads = sp.pair_dyads()
    for r in readouts:
        form_a, form_b = mae_w60_forms(sp.pairs[f"sae__{r}"], e_tot, showers=dyads,
                                       seed=(42, 14, singles.SERIES_CODE[r]))
        extra: dict[str, Any] = {"species": sname, "readout": r}
        ref = MAE_REFERENCE.get(sname, {}).get(r)
        if ref is not None:
            extra["reference"] = ref
            extra["reference_source"] = REFERENCE_SOURCE

        def note_for(est: stats.Estimate) -> str:
            if ref is None or est.value is None or not np.isfinite(est.value):
                return typographic(which)
            return typographic(f"Tamás's table ({sname} test pairs): {ref:.4f}; this form differs by "
                               f"{est.value - ref:+.4f}. {which}")

        for slide in (SLIDE_SPLIT, SLIDE_MAE):
            nb.add(slide, f"mae_w60.{sname}.{r}", f"{sname} {schema.READOUT_LABELS[r]} MAE_w60", form_a,
                   n_pairs=form_a.n, definition=typographic(defn), note=note_for(form_a), **extra)
            nb.add(slide, f"mae_w60.{sname}.{r}.ratio_of_sums",
                   f"{sname} {schema.READOUT_LABELS[r]} MAE_w60, ratio of sums", form_b, n_pairs=form_b.n,
                   definition=typographic(defn_b), note=note_for(form_b), **extra)
    # slide 14: MAE_w60 per overlap class, against Tamás's per-class column (the check of the scoring by class)
    overlap = np.asarray(sp.pairs["overlap"])
    for r in readouts:
        refs = MAE_BY_OVERLAP_REFERENCE.get(sname, {}).get(r)
        for j, c in enumerate(OVERLAP_CLASSES):
            idx = np.flatnonzero(overlap == c)
            form_a, _ = mae_w60_forms(np.asarray(sp.pairs[f"sae__{r}"])[idx], e_tot[idx],
                                      showers=sp.pair_dyads(idx), seed=(42, 14, singles.SERIES_CODE[r], c))
            name = f"{c}%+" if c == OVERLAP_CLASSES[-1] else f"{c}%"
            extra_c: dict[str, Any] = {"species": sname, "readout": r, "overlap_class": c}
            if refs is not None:
                extra_c.update(reference=refs[j], reference_source=REFERENCE_SOURCE,
                               difference=None if form_a.value is None else form_a.value - refs[j])
            nb.add(SLIDE_MAE, f"mae_w60.{sname}.{r}.overlap{c}",
                   f"{sname} {schema.READOUT_LABELS[r]} MAE_w60, overlap class {name}", form_a, n_pairs=form_a.n,
                   definition=typographic(f"As MAE_w60 (the mean over pairs), on the pairs of overlap class {name} "
                                          "(the tables' overlap column) only; seeds (42, 14, readout code, class)."),
                   **extra_c)


# ------------------------------------------------------------------------------------------------------ make --

def build_cards(sp: aggregates.Species, metric: str = "median_rel") -> list[ClassCard]:
    """The three classes' cards with their payloads (the shared y range applied); nothing is written."""
    if metric not in METRICS:
        raise ValueError(f"metric must be one of {METRICS}, got {metric!r}")
    cards = [build_card(class_rows(sp, i)) for i in range(len(CLASSES))]
    for card, y_max in zip(cards, shared_y_max(cards)):
        card.payload = payload_of(card, y_max, metric)
    return cards


def make(sp: aggregates.Species, out_dir: Path, nb: numbers.Numbers, metric: str = "median_rel") -> list[Path]:
    render = _render_module().render
    out = Path(out_dir)
    cards = build_cards(sp, metric)
    paths: list[Path] = []
    for card in cards:
        res = render({"by_momentum_bin": card.payload}, out / f"f3_{sp.name}_{card.rows.name}", quantity=metric,
                     shower="both")
        svg = Path(res["svg"]).read_text()
        if "network" in svg.lower():
            raise RuntimeError(f"F3 {card.rows.name}: the SVG says 'network'")
        paths += [Path(res["svg"]), Path(res["png"]), Path(res["payload"])]
    add_numbers(sp, cards, nb)
    return paths
