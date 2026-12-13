"""F3: the split-deposit card per separation class, its two-way intervals, its shared y range and its numbers."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

from ai4eic import aggregates, fig_f3, numbers, schema, stats
from calosrv.query import performance_bins as pb

RENDER = bool(shutil.which("node") and shutil.which("rsvg-convert"))
needs_render = pytest.mark.skipif(not RENDER, reason="node or rsvg-convert missing")
#: The card's faded bar: shower A's fill 0.78 × 0.45 with a dashed outline (perf_bins.js).
FADED = re.compile(r'<path [^>]*fill-opacity="0\.351[0-9]*"[^>]*stroke-dasharray="2,2"')
SOLID = re.compile(r'<path [^>]*fill-opacity="0\.78"')


@pytest.fixture(scope="module")
def proton(synth_aggregates) -> aggregates.Species:
    return aggregates.load(synth_aggregates, "proton")


@pytest.fixture(scope="module")
def cards(proton):
    return fig_f3.build_cards(proton)


def _fresh_calosrv(rows: fig_f3.ClassRows) -> dict:
    """calosrv's own payload of the same columns, its i.i.d. intervals untouched."""
    return pb.build(rows.columns(), fig_f3.bin_axis(), "energy", fig_f3.FRAMES, ("a",)).as_dict()


def _weak_bars(payload: dict, quantity: str) -> tuple[int, int]:
    """(faded bars, solid bars) the card draws: a bar without an interval is faded, a one-shower point is a dot."""
    faded = solid = 0
    for s in payload["series"]:
        for v, lo, hi, n in zip(s[quantity], s[f"{quantity}_lo"], s[f"{quantity}_hi"], s["n"]):
            if v is None or n == 1:
                continue
            if lo is None or hi is None:
                faded += 1
            else:
                solid += 1
    return faded, solid


# ----------------------------------------------------------------------------------------------- the payload --

def test_cluster_points_equal_calosrv(cards):
    for card in cards:
        ref = _fresh_calosrv(card.rows)
        for ours, theirs in zip(card.payload["series"], ref["series"]):
            assert ours["n"] == theirs["n"]
            for q in fig_f3.METRICS:
                for a, b in zip(ours[q], theirs[q]):
                    assert (a is None) == (b is None)
                    if a is not None:
                        assert a == pytest.approx(b, rel=1e-12, abs=0)


def test_mismatch_raises(proton, monkeypatch):
    rows = fig_f3.class_rows(proton, 2)
    real = fig_f3.ClassRows.rel
    monkeypatch.setattr(fig_f3.ClassRows, "rel", lambda self, r: real(self, r) * 1.01)
    with pytest.raises(RuntimeError, match="differs from calosrv"):
        fig_f3.build_card(rows)


def test_labels_and_truthful_payload(cards):
    for card in cards:
        p = card.payload
        assert [s["label"] for s in p["series"]] == [schema.READOUT_LABELS[r] for r in ("epic7", "hw1", "60")]
        assert [s["network"]["frame"] for s in p["series"]] == ["absolute", "trans", "local"]
        assert p["quantities"]["median_rel"]["label"] == "Median |Ê − E|/E of the split deposit"
        assert p["quantities"]["rmse"]["label"] == "RMSE of the split deposit"
        assert set(p["quantities"]) == {"median_rel", "rmse"} and set(p["y_max"]) == {"median_rel", "rmse"}
        for s in p["series"]:
            assert "mae" not in s and "bias" not in s
        for q in fig_f3.METRICS:
            assert "two-way bootstrap" in p["quantities"][q]["interval"]
        text = json.dumps(p["notes"], ensure_ascii=False)
        for stale in ("e1_bin", "Showers A and B are separate", "predict the momentum scale"):
            assert stale not in text
        assert p["bootstrap"]["replicates"] == stats.CLUSTER_REPLICATES
        assert p["bootstrap"]["pigeonhole_seed"] == [42, 12, card.rows.index, stats.PIGEONHOLE_SEED_TAG]
        assert p["separation"]["class"] == card.rows.name
        assert p["separation"]["shower_reuse"]["pairs"] == card.rows.n_pairs


def test_pairs_gate(cards):
    seen_strong = seen_weak = 0
    for card in cards:
        for s in card.payload["series"]:
            for q in fig_f3.METRICS:
                npairs = s[f"{q}_n_pairs"]
                for i, v in enumerate(s[q]):
                    if v is None:
                        continue
                    has = s[f"{q}_lo"][i] is not None
                    assert has == (npairs[i] >= fig_f3.MIN_PAIRS), (card.rows.name, q, i)
                    assert s[f"{q}_method"][i] == (fig_f3.METHOD if has else None)
                    seen_strong += has
                    seen_weak += not has
            assert s["drives_scale"] == [v >= fig_f3.MIN_PAIRS for v in s["median_rel_n_pairs"]]
            assert all(np_ <= n for np_, n in zip(s["n_pairs"], s["n"]))
    assert seen_strong and seen_weak


def _same_bin_rows(n_pairs: int, seed: int = 3) -> fig_f3.ClassRows:
    """Pairs whose two showers share one bin: N showers = 2 · N pairs."""
    rng = np.random.default_rng(seed)
    pair = np.repeat(np.arange(n_pairs), 2)
    bins = np.full(2 * n_pairs, 4, np.int64)
    true = rng.uniform(5, 10, 2 * n_pairs)
    split = {r: true * (1 + rng.normal(0, 0.05 * (k + 1), 2 * n_pairs)) for k, r in enumerate(("epic7", "hw1", "60"))}
    return fig_f3.ClassRows("d0-20", 0, 0.0, 20.0, np.arange(2 * n_pairs), pair, bins, true, split)


def test_shower_count_above_floor_pairs_below_gets_no_interval():
    """15 pairs, 30 showers in one bin: calosrv's card gives an interval, the pair gate takes it away."""
    rows = _same_bin_rows(15)
    ref = _fresh_calosrv(rows)
    assert ref["series"][0]["n"][4] == 30 and ref["series"][0]["median_rel_lo"][4] is not None
    card = fig_f3.build_card(rows)
    card.payload = fig_f3.payload_of(card, fig_f3.shared_y_max([card])[0], "median_rel")
    for s in card.payload["series"]:
        assert s["n"][4] == 30 and s["n_pairs"][4] == 15
        assert s["median_rel_lo"][4] is None and s["rmse_lo"][4] is None
        assert s["drives_scale"][4] is False
    y = card.payload["y_max"]["median_rel"]
    assert y["provisional"] is True and "N_pairs = 20" in y["note"]


# ----------------------------------------------------------------------------------------------- the y range --

def test_shared_y_max(cards):
    for q in fig_f3.METRICS:
        tops = {c.payload["y_max"][q]["value"] for c in cards}
        assert len(tops) == 1
        strong = [hi for c in cards for s in c.payload["series"]
                  for hi, npr in zip(s[f"{q}_hi"], s[f"{q}_n_pairs"]) if npr >= fig_f3.MIN_PAIRS and hi is not None]
        assert tops.pop() == pytest.approx(pb.nice_top(max(strong)))


def test_overflow_constructed():
    m = fig_f3.Mark
    a = [m("absolute:a", 0, 50, 0.20, 0.18, 0.23, True, 40), m("absolute:a", 1, 12, 0.10, None, None, False, 11)]
    b = [m("trans:a", 0, 30, 0.40, None, None, False, 15), m("trans:a", 3, 5, 0.30, None, None, False, 4),
         m("trans:a", 5, 1, 0.24, None, None, False, 1)]
    top, prov = fig_f3.shared_top([a, b])
    assert top == 0.25 and prov is False
    ya = fig_f3.y_block(a, top, prov, floor=20, count="N_pairs")
    yb = fig_f3.y_block(b, top, prov, floor=20, count="N_pairs")
    assert ya["value"] == yb["value"] == 0.25 and ya["n_overflow"] == 0 and "note" not in ya
    assert yb["n_overflow"] == 2
    assert [(o["bin"], o["value"], o["n_pairs"]) for o in yb["overflow"]] == [(0, 0.4, 15), (3, 0.3, 4)]
    assert yb["note"] == "2 under-powered points (N_pairs < 20) exceed the range: clipped, with the true values listed."
    # nothing strong anywhere: provisional from the weak values
    top, prov = fig_f3.shared_top([b])
    assert prov is True and top == 0.4
    assert fig_f3.y_block(b, top, prov)["n_overflow"] == 0


@pytest.mark.parametrize("sparse", [False, True])
def test_y_block_reproduces_calosrv(sparse):
    rng = np.random.default_rng(7)
    n = 160 if sparse else 3000
    bins = rng.integers(0, 16, n).astype(float)
    if not sparse:
        bins[(bins >= 12) & (rng.random(n) < 0.95)] = np.nan      # weak top bins
    true = 2.5 + 5.0 * np.nan_to_num(bins) + rng.random(n)
    cols = {"bin_a": bins, "true_a": true}
    for i, f in enumerate(fig_f3.FRAMES):
        width = 0.05 + 0.02 * i + np.where(np.nan_to_num(bins) >= 12, 0.8, 0.0)
        cols[f"pred_a_{f}"] = true * (1 + rng.normal(0, width, n))
    axis = fig_f3.bin_axis()
    rep = pb.build(cols, axis, "energy", fig_f3.FRAMES, ("a",))
    for q in fig_f3.METRICS:
        theirs = pb.y_axis(rep.series, axis, q)
        marks = fig_f3.marks_of(rep.series, axis, q, strong=lambda s, i, p: p.drives_scale)
        top, prov = fig_f3.shared_top([marks])
        assert fig_f3.y_block(marks, top, prov) == theirs
        if not sparse and q == "median_rel":
            assert theirs["n_overflow"] > 0          # the case exercises the overflow list


# ------------------------------------------------------------------------------------------------- rendering --

@needs_render
@pytest.mark.parametrize("metric", ["median_rel", "rmse"])
def test_files_and_svg(proton, tmp_path, metric):
    nb = numbers.Numbers()
    paths = fig_f3.make(proton, tmp_path, nb, metric=metric)
    names = {p.name for p in paths}
    for cls, *_ in fig_f3.CLASSES:
        for ext in (".svg", ".png", ".payload.json"):
            assert f"f3_proton_{cls}{ext}" in names
    title = fig_f3.QUANTITY_LABELS[metric]
    for cls, *_ in fig_f3.CLASSES:
        svg = (tmp_path / f"f3_proton_{cls}.svg").read_text()
        for lab in schema.READOUT_LABELS.values():
            assert lab in svg
        assert title in svg
        assert "network" not in svg.lower()
        assert "#7570b3" not in svg.lower() and "#2a78d6" in svg.lower()
        payload = json.loads((tmp_path / f"f3_proton_{cls}.payload.json").read_text())["by_momentum_bin"]
        faded, solid = _weak_bars(payload, metric)
        assert len(FADED.findall(svg)) == faded
        assert len(SOLID.findall(svg)) == solid
    assert any(i.key.startswith("split_median_rel.proton.") for i in nb.items)


@needs_render
def test_faded_bar_in_svg_for_pair_gate(tmp_path):
    """The 30-shower, 15-pair bin is drawn faded, though calosrv's card would draw it solid."""
    import importlib.util
    path = Path(fig_f3.__file__).resolve().parents[1] / "dashboard_look" / "render_perf_bins.py"
    spec = importlib.util.spec_from_file_location("rpb", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = _same_bin_rows(15)
    card = fig_f3.build_card(rows)
    card.payload = fig_f3.payload_of(card, fig_f3.shared_y_max([card])[0], "median_rel")
    res = mod.render({"by_momentum_bin": card.payload}, tmp_path / "gate")
    svg = Path(res["svg"]).read_text()
    assert len(FADED.findall(svg)) == 3 and len(SOLID.findall(svg)) == 0
    ref = mod.render({"by_momentum_bin": _fresh_calosrv(rows)}, tmp_path / "ref")
    assert len(SOLID.findall(Path(ref["svg"]).read_text())) == 3


# --------------------------------------------------------------------------------------------------- numbers --

def test_split_family_against_numpy(proton):
    nb = numbers.Numbers()
    fig_f3.add_numbers(proton, fig_f3.build_cards(proton), nb)
    got = {i.key: i for i in nb.items if i.slide == "11"}
    s14 = {i.key: i for i in nb.items if i.slide == "14"}
    shared = proton.pairs["n_shared_towers"] > 0
    k = np.arange(proton.n_pairs)
    slot = 2 * k + proton.pairs["smaller"].astype(int)
    e = proton.slots["e_true_share"][slot].astype(float)
    for r in ("60", "hw1", "epic7"):
        s = proton.slots[f"e_split__{r}"][slot].astype(float)
        v = np.abs(s / e - 1.0)
        for tag, sel in (("shared", shared), ("all", np.ones_like(shared))):
            item = got[f"smaller_split_error.proton.{r}.{tag}"]
            ok = sel & (e > 0)
            assert item.value == pytest.approx(100 * np.median(v[ok]), rel=1e-12)
            assert item.n == item.n_pairs == int(ok.sum())
            assert item.lo < item.value < item.hi
        sae = proton.pairs[f"sae__{r}"].astype(float)
        et = proton.pairs["e_tot"].astype(float)
        x = sae / et
        a = got[f"mae_w60.proton.{r}"]
        assert a.value == pytest.approx(x.mean(), rel=1e-12)
        assert a.lo < a.value < a.hi and "two-way bootstrap" in a.method
        assert a.extra["dyadic_inflation"] >= 1.0
        assert a.extra["reference"] == fig_f3.MAE_REFERENCE["proton"][r]
        b = got[f"mae_w60.proton.{r}.ratio_of_sums"]
        assert b.value == pytest.approx(sae.sum() / et.sum(), rel=1e-12)
        assert b.lo < b.value < b.hi
        # Tamás's form: shower A (slot 2k) over the pairs with a shared tower, against his table
        e_a = proton.slots["e_true_share"][2 * k].astype(float)
        s_a = proton.slots[f"e_split__{r}"][2 * k].astype(float)
        ok = shared & (e_a > 0)
        item = got[f"a_split_error.proton.{r}.shared"]
        assert item.value == pytest.approx(100 * np.median(np.abs(s_a[ok] / e_a[ok] - 1.0)), rel=1e-12)
        assert item.n == item.n_pairs == int(ok.sum()) and item.unit == "%"
        assert item.extra["reference"] == fig_f3.A_SHARED_REFERENCE["proton"][r]
        assert item.extra["difference"] == pytest.approx(item.value - item.extra["reference"], rel=1e-12)
        # MAE_w60 per overlap class, each against its own column of the table
        for j, c in enumerate(fig_f3.OVERLAP_CLASSES):
            m = proton.pairs["overlap"] == c
            cls = s14[f"mae_w60.proton.{r}.overlap{c}"]
            assert cls.extra["reference"] == fig_f3.MAE_BY_OVERLAP_REFERENCE["proton"][r][j]
            if m.sum() >= 2:
                assert cls.value == pytest.approx(x[m].mean(), rel=1e-12) and cls.n == int(m.sum())
            else:
                assert cls.value is None
    assert len({int(c) for c in proton.pairs["overlap"]} & set(fig_f3.OVERLAP_CLASSES)) >= 3   # the test sees classes
    assert {i.key for i in nb.items if i.slide == "14" and ".overlap" not in i.key} == \
        {k for k in got if k.startswith("mae_w60.")}
    # slide 12: the class medians over all p equal numpy's over the pooled showers
    s12 = {i.key: i for i in nb.items if i.slide == "12"}
    for idx, (cls, lo, hi) in enumerate(fig_f3.CLASSES):
        rows = fig_f3.class_rows(proton, idx)
        for r in ("60", "hw1", "epic7"):
            item = s12[f"split_median_rel.proton.{cls}.{r}"]
            rel = rows.rel(r)
            assert item.value == pytest.approx(100 * np.nanmedian(rel), rel=1e-12)
            assert item.n_pairs == np.unique(rows.pair[np.isfinite(rel)]).size


def _tiny_species(e_true: np.ndarray, e_split: np.ndarray, d: np.ndarray, p: np.ndarray, smaller, sae, e_tot,
                  shared) -> aggregates.Species:
    n_pairs = len(d)
    k = np.arange(2 * n_pairs, dtype=np.float64)
    slots = {"event": np.repeat(np.arange(n_pairs), 2), "p": p, "d": np.repeat(d, 2), "e_true_share": e_true,
             "theta": 0.1 + 1e-3 * k, "phi": -1.0 + 1e-3 * k}
    for r in ("60", "hw1", "epic7"):
        slots[f"e_split__{r}"] = e_split
    pairs = {"event": np.arange(n_pairs), "d": d, "smaller": np.asarray(smaller, np.int8),
             "n_shared_towers": np.asarray(shared), "e_tot": np.asarray(e_tot, float),
             "overlap": np.zeros(n_pairs, np.int16)}
    for r in ("60", "hw1", "epic7"):
        pairs[f"sae__{r}"] = np.asarray(sae, float)
    return aggregates.Species("proton", Path("."), {"readouts": ["60", "hw1", "epic7"]}, slots, pairs, {}, {})


def test_hand_made_answers():
    # pair 0: A 4 GeV (split 3), B 6 GeV (split 7) -> smaller A, |3/4 - 1| = 0.25; pair 1: A 2 (split 2.5), B 8 -> 0.25
    # pair 2: A 5 (split 4), B 1 (split 2): smaller B, |2/1 - 1| = 1.0
    e_true = np.array([4.0, 6.0, 2.0, 8.0, 5.0, 1.0])
    e_split = np.array([3.0, 7.0, 2.5, 7.5, 4.0, 2.0])
    sp = _tiny_species(e_true, e_split, d=np.array([10.0, 15.0, 600.0]), p=np.full(6, 12.0), smaller=[0, 0, 1],
                       sae=[1.0, 0.5, 2.0], e_tot=[10.0, 10.0, 4.0], shared=[3, 0, 1])
    assert fig_f3.smaller_split_error(sp, "60") == pytest.approx([0.25, 0.25, 1.0])
    assert fig_f3.a_split_error(sp, "60") == pytest.approx([0.25, 0.25, 0.2])
    a, b = fig_f3.mae_w60_forms(sp.pairs["sae__60"], sp.pairs["e_tot"])
    assert a.value == pytest.approx((0.1 + 0.05 + 0.5) / 3) and a.lo is None and a.n == 3
    assert b.value == pytest.approx(3.5 / 24) and b.lo is None
    nb = numbers.Numbers()
    cards = fig_f3.build_cards(sp)
    fig_f3.add_numbers(sp, cards, nb)
    got = {i.key: i for i in nb.items}
    assert got["smaller_split_error.proton.60.shared"].value == pytest.approx(100 * np.median([0.25, 1.0]))
    assert got["smaller_split_error.proton.60.all"].value == pytest.approx(25.0)
    # shower A of the two pairs with a shared tower (pairs 0 and 2): |3/4 − 1| and |4/5 − 1|
    assert got["a_split_error.proton.60.shared"].value == pytest.approx(100 * np.median([0.25, 0.2]))
    assert got["a_split_error.proton.60.shared"].extra["reference"] == 4.7
    # every pair is in overlap class 0: its MAE_w60 is the overall one, and the empty classes report nothing
    assert got["mae_w60.proton.60.overlap0"].value == pytest.approx((0.1 + 0.05 + 0.5) / 3)
    assert got["mae_w60.proton.60.overlap40"].value is None and got["mae_w60.proton.60.overlap40"].n == 0
    # two pairs in d0-20: the median of their four showers; one pair in d500-1000: below the 2-pair report floor
    assert got["split_median_rel.proton.d0-20.60"].value == pytest.approx(100 * np.median([0.25, 1 / 6, 0.25, 0.0625]))
    assert got["split_median_rel.proton.d0-20.60"].n_pairs == 2
    assert got["split_median_rel.proton.d500-1000.60"].value is None
    assert got["split_median_rel.proton.d100-200.60"].n == 0
    assert got["split_excluded_d.proton"].value == 0
    # the card itself still shows a value from one pair (calosrv reports from N = 1), with no interval
    s = cards[2].payload["series"][2]
    assert s["median_rel"][2] == pytest.approx(np.median([0.2, 1.0])) and s["median_rel_lo"][2] is None


def test_identical_split_gives_zero_error():
    rng = np.random.default_rng(5)
    n_pairs = 60
    e_true = rng.uniform(1, 10, 2 * n_pairs)
    sp = _tiny_species(e_true, e_true.copy(), d=np.full(n_pairs, 10.0), p=rng.uniform(0, 80, 2 * n_pairs),
                       smaller=np.zeros(n_pairs), sae=np.zeros(n_pairs), e_tot=np.full(n_pairs, 5.0),
                       shared=np.ones(n_pairs))
    card = fig_f3.build_cards(sp)[0]
    for s in card.payload["series"]:
        assert all(v in (None, 0.0) for v in s["median_rel"]) and all(v in (None, 0.0) for v in s["rmse"])
    assert fig_f3.smaller_split_error(sp, "hw1") == pytest.approx(np.zeros(n_pairs))
    a, b = fig_f3.mae_w60_forms(sp.pairs["sae__hw1"], sp.pairs["e_tot"])
    assert a.value == 0.0 and b.value == 0.0


def test_shared_showers_widen_the_card_intervals():
    """60 pairs drawn from 12 showers whose split errors are their own: the two-way interval widens, and says so."""
    rng = np.random.default_rng(8)
    n_pairs, n_showers = 60, 12
    a = rng.integers(0, n_showers, n_pairs)
    b = (a + rng.integers(1, n_showers, n_pairs)) % n_showers
    shower = np.column_stack([a, b]).ravel()                       # each slot's shower
    err = rng.normal(0.0, 0.2, n_showers)
    true = 5.0 + shower.astype(float)
    split = {r: true * (1.0 + err[shower] + rng.normal(0, 0.01, shower.size)) for r in ("epic7", "hw1", "60")}
    pair = np.repeat(np.arange(n_pairs), 2)
    bins = np.full(2 * n_pairs, 4, np.int64)
    dyads = np.column_stack([a, b])[pair]
    shared = fig_f3.ClassRows("d0-20", 0, 0.0, 20.0, np.arange(2 * n_pairs), pair, bins, true, split, dyads=dyads)
    alone = fig_f3.ClassRows("d0-20", 0, 0.0, 20.0, np.arange(2 * n_pairs), pair, bins, true, split)
    widths = []
    for rows in (shared, alone):
        card = fig_f3.build_card(rows)
        card.payload = fig_f3.payload_of(card, fig_f3.shared_y_max([card])[0], "median_rel")
        s = card.payload["series"][2]
        assert s["median_rel"][4] is not None and s["median_rel_lo"][4] is not None
        widths.append((s["median_rel_hi"][4] - s["median_rel_lo"][4], s["median_rel_dyadic_inflation"][4]))
    (w_shared, f_shared), (w_alone, f_alone) = widths
    assert f_shared > 1.5 and w_shared > 1.5 * w_alone
    assert f_alone >= 1.0


def test_reference_tables_cover_every_species_and_readout():
    """Tamás's references exist for every species and readout, and each per-class row has one value per class."""
    for sp in schema.SPECIES:
        for r in ("60", "hw1", "epic7"):
            assert fig_f3.MAE_REFERENCE[sp][r] > 0 and fig_f3.A_SHARED_REFERENCE[sp][r] > 0
            row = fig_f3.MAE_BY_OVERLAP_REFERENCE[sp][r]
            assert len(row) == len(fig_f3.OVERLAP_CLASSES) and all(v > 0 for v in row)
