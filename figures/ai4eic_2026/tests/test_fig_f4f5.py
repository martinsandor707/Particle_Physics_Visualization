"""Tests of F4 (the η landscape, slide 13) and F5 (which layers matter, slide 14) on the shared synthetic aggregates."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

pytest.importorskip("matplotlib")

from ai4eic import aggregates, colour, fig_f4, fig_f5, numbers, oracle_view as ov, partitions, schema, style  # noqa: E402
from ai4eic.accum_oracle import interval_minima  # noqa: E402

STEMS = ("f4_{s}", "f4_{s}_by_d", "f5_{s}", "f5_{s}_layouts")


@pytest.fixture(scope="module")
def proton(synth_aggregates):
    return aggregates.load(synth_aggregates, "proton")


@pytest.fixture(scope="module")
def f4_rec(proton):
    return fig_f4.analyse(proton)


def _with_oracle(sp, **changes):
    """A copy of ``sp`` whose oracle arrays are replaced (the fixture stays read-only)."""
    o = {k: np.array(v, copy=True) for k, v in sp.oracle.items()}
    o.update(changes)
    return dataclasses.replace(sp, oracle=o)


# ---------------------------------------------------------------------------------------------- outputs --

def test_every_species_writes_every_figure(synth_aggregates, tmp_path):
    nb = numbers.Numbers()
    for s in schema.SPECIES:
        sp = aggregates.load(synth_aggregates, s)
        paths = fig_f4.make(sp, tmp_path, nb) + fig_f5.make(sp, tmp_path, nb)
        for stem in STEMS:
            for fmt in style.FORMATS:
                p = tmp_path / f"{stem.format(s=s)}.{fmt}"
                assert p in paths and p.stat().st_size > 0
            assert style.LAYOUT_REPORT[stem.format(s=s)] == [], stem.format(s=s)
    slides = {i.slide for i in nb.items}
    assert slides == {"13", "14"}


def test_no_text_below_eleven_points(proton, f4_rec):
    for fig, _ in (fig_f4.build_landscape(proton, f4_rec), fig_f4.build_by_d(proton, f4_rec),
                   fig_f5.build_f5(proton), fig_f5.build_layouts(proton)):
        assert style.check_min_text(fig) == []


# -------------------------------------------------------------------------------------------- landscape --

def test_the_landscape_counts_every_partition(f4_rec):
    land = f4_rec["landscape"]
    L = f4_rec["n_layers"]
    assert land.total == math.comb(L - 1, 12) and int(land.counts.sum()) == land.total
    if L == 60:
        assert land.total == 1_119_487_075_980


def test_named_eta_lie_in_the_unit_interval_and_the_optimum_is_smallest(f4_rec):
    etas = {k: e.value for k, e in f4_rec["eta"].items()}
    assert all(v is not None and -1e-12 <= v <= 1 + 1e-12 for v in etas.values())
    thirteen = [v for k, v in etas.items() if ov.NAMED_STYLE[k].channels13]
    assert etas["optimum"] <= min(thirteen) + 1e-12
    assert f4_rec["landscape"].eta_min == pytest.approx(etas["optimum"], abs=1e-12)
    for k, w in f4_rec["named"].items():
        assert sum(w) == f4_rec["n_layers"]
        assert len(w) == (13 if ov.NAMED_STYLE[k].channels13 else len(w))


def test_epic_readouts_carry_no_percentile(proton, f4_rec):
    assert f4_rec["percentile"]["epic7"] is None and f4_rec["percentile"]["epic8"] is None
    for k, p in f4_rec["percentile"].items():
        if ov.NAMED_STYLE[k].channels13:
            assert 0.0 <= p["below"] <= p["mid"] <= p["below_or_in_bin"] <= 1.0
    nb = numbers.Numbers()
    fig_f4.add_numbers(nb, proton, f4_rec)
    by_key = {i.key: i for i in nb.items}
    assert by_key["proton.eta.epic7.all"].extra["percentile"] is None
    assert "no percentile" in by_key["proton.eta.epic8.all"].note
    assert by_key["proton.eta.optimum.all"].extra["percentile"] is not None
    assert by_key["proton.eta.hw1.all"].extra["reference"] == 0.240
    assert by_key["proton.eta.epic7.all"].extra["reference"] == 0.476


def test_label_rows_never_put_a_label_over_a_line():
    rng = np.random.default_rng(3)
    for _ in range(50):
        xs = list(rng.uniform(0, 1, 9))
        xs[3] = xs[2]                                   # two lines at one place
        ends = [x + rng.uniform(0.05, 0.4) for x in xs]
        rows = fig_f4.assign_rows(xs, ends)
        for j in range(len(xs)):
            for k in range(len(xs)):
                if k != j and xs[j] <= xs[k] <= ends[j]:
                    assert rows[k] != rows[j]
                    if xs[k] > xs[j]:
                        assert rows[k] < rows[j]


# ------------------------------------------------------------------------------------- classes and gates --

def test_a_merged_class_is_the_sum_of_its_fine_classes(proton):
    o = proton.oracle
    fine = ov.fine_classes(o["d_edges_mm"], 0, 50)
    assert fine == [0, 1, 2, 3]                          # 0-10, 10-20, 20-30, 30-50
    sel = ov.select(o, 0, 50)
    np.testing.assert_allclose(sel.W, o["W"][fine].sum(axis=0))
    assert sel.M == int(o["M"][fine].sum())
    np.testing.assert_allclose(sel.lf, o["layer_frac_sum"][fine].sum(axis=0))
    np.testing.assert_allclose(sel.Wg, o["W_groups"][fine].sum(axis=0))
    top = ov.select(o, 500, None)
    assert top.classes == [k for k in range(len(schema.D_EDGES_MM) - 1) if schema.D_EDGES_MM[k] >= 500]
    allp = ov.select_all(o)
    assert allp.M == int(o["M"].sum()) == proton.n_pairs
    assert allp.classes[-1] == o["M"].size - 1          # the D-undefined class is in "all pairs"
    with pytest.raises(ValueError):
        ov.fine_classes(o["d_edges_mm"], 0, 40)


def _synthetic_oracle(identical: bool, L: int = 60, G: int = 32, seed: int = 5) -> dict:
    rng = np.random.default_rng(seed)
    l = np.arange(L)

    def prof(n):
        a = rng.uniform(1.5, 4, n)[:, None]
        b = rng.uniform(0.2, 0.6, n)[:, None]
        return (b * l) ** (a - 1) * np.exp(-b * l) * rng.gamma(2, 1, (n, L)) + 1e-3

    if identical:
        one = np.triu(interval_minima(prof(50), prof(50)).sum(0), 1)
        wg = np.repeat(one[None], G, axis=0)
    else:
        wg = np.stack([np.triu(interval_minima(prof(50), prof(50)).sum(0), 1) for _ in range(G)])
    k = len(schema.D_EDGES_MM)
    Wg = np.zeros((k, G, L + 1, L + 1))
    Wg[0] = wg
    Mg = np.zeros((k, G), np.int64)
    Mg[0] = 50
    lfg = np.zeros((k, G, L))
    lfg[0] = 50.0 / L
    # Shower groups: pair group g's two showers fall in shower groups g and g + 1, so every pair touches two.
    nxt = np.roll(np.arange(G), -1)
    Wt, Mt, lft = Wg + Wg[:, nxt], Mg + Mg[:, nxt], lfg + lfg[:, nxt]
    M = Mg.sum(1)
    return {"W": Wg.sum(1), "M": M, "layer_frac_sum": lfg.sum(1), "W_groups": Wg, "M_groups": Mg,
            "layer_frac_sum_groups": lfg, "d_edges_mm": np.asarray(schema.D_EDGES_MM), "n_groups": np.array(G),
            "pairs_with_shared_tower": M.copy(), "W_touch_groups": Wt, "M_touch_groups": Mt,
            "layer_frac_sum_touch_groups": lft, "pairs_in_two_shower_groups": M.copy()}


def test_the_jackknife_holds_its_value_and_vanishes_for_identical_groups():
    sel = ov.select_all(_synthetic_oracle(identical=False))
    assert sel.has_shower_groups and sel.n_mixing == sel.M == 50 * 32
    e = sel.jackknife(ov.eta_of(partitions.HW1))
    assert e.lo < e.value < e.hi and e.hi - e.lo > 0
    assert e.inflation is not None and e.inflation >= 1.0 and "dyadic-robust" in e.method
    v = sel.jackknife_vec(lambda W, M, lf: partitions.layer_mixing(W))
    ok = np.isfinite(v["lo"])
    assert ok.any() and np.all(v["lo"][ok] <= v["value"][ok] + 1e-15) and np.all(v["value"][ok] <= v["hi"][ok] + 1e-15)
    same = ov.select_all(_synthetic_oracle(identical=True))
    e0 = same.jackknife(ov.eta_of(partitions.HW1))
    assert e0.hi - e0.lo == pytest.approx(0.0, abs=1e-12) and e0.lo == pytest.approx(e0.value, abs=1e-12)
    assert ov.pm_text(e0).endswith("± < 0.001")


def test_a_class_below_twenty_pairs_is_not_drawn_and_is_counted(proton):
    fine = ov.fine_classes(proton.oracle["d_edges_mm"], 500, None)
    keep = fine[0]
    Wn, Mn = np.array(proton.oracle["W"]), np.array(proton.oracle["M"])
    Wg, Mg = np.array(proton.oracle["W_groups"]), np.array(proton.oracle["M_groups"])
    lf, lfg = np.array(proton.oracle["layer_frac_sum"]), np.array(proton.oracle["layer_frac_sum_groups"])
    Wt, Mt = np.array(proton.oracle["W_touch_groups"]), np.array(proton.oracle["M_touch_groups"])
    lft = np.array(proton.oracle["layer_frac_sum_touch_groups"])
    mix = np.array(proton.oracle["pairs_with_shared_tower"])
    for c in fine:                                       # D >= 500 mm keeps 7 pairs of its first fine class
        if c != keep:
            Wn[c] = 0; Mn[c] = 0; Wg[c] = 0; Mg[c] = 0; lf[c] = 0; lfg[c] = 0
            Wt[c] = 0; Mt[c] = 0; lft[c] = 0; mix[c] = 0
    g = np.flatnonzero(Mg[keep] > 0)
    Mg[keep] = 0
    Mg[keep, g[0]] = 7
    Mt[keep] = 0
    Mt[keep, g[0]] = 7
    Mn[keep] = 7
    mix[keep] = 7
    sp = _with_oracle(proton, W=Wn, M=Mn, W_groups=Wg, M_groups=Mg, layer_frac_sum=lf, layer_frac_sum_groups=lfg,
                      W_touch_groups=Wt, M_touch_groups=Mt, layer_frac_sum_touch_groups=lft,
                      pairs_with_shared_tower=mix)
    rec = fig_f5.analyse(sp)
    row = rec["classes"]["d500_inf"]
    assert row["n"] == 7 and row["n_mixing"] == 7 and not row["drawable"] and "< 20" in row["reason"]
    assert ("d500_inf", 7, 7, row["reason"]) in rec["not_drawn"]
    fig, _ = fig_f5.build_f5(sp, rec)
    assert style.check_min_text(fig) == []
    if "eta" in row:                                     # reported from 2 pairs, never with an interval below 20
        assert row["eta"].lo is None and row["eta"].n == 7
    f4 = fig_f4.analyse(sp)
    assert not f4["by_class"]["d1000_inf"]["drawable"] or f4["by_class"]["d1000_inf"]["n"] >= 20
    _, out = fig_f4.build_by_d(sp, f4)
    gated = [c for c, r in f4["by_class"].items() if not r["drawable"]]
    assert [c for c, *_ in out["not_drawn"]] == gated
    for k, classes in out["drawn"].items():
        assert not set(classes) & set(gated)


def test_nothing_mixing_leaves_eta_undefined_never_zero(proton):
    W = np.array(proton.oracle["W"])
    Wg = np.array(proton.oracle["W_groups"])
    fine = ov.fine_classes(proton.oracle["d_edges_mm"], 0, 50)
    W[fine] = 0.0
    Wg[fine] = 0.0
    sp = _with_oracle(proton, W=W, W_groups=Wg)
    sel = ov.select(sp.oracle, 0, 50)
    assert not sel.defined()
    assert sel.jackknife(ov.eta_of(partitions.HW1)).value is None
    rec = fig_f5.analyse(sp)
    row = rec["classes"]["d0_50"]
    assert "eta" not in row and "nothing mixes" in row["reason"]
    nb = numbers.Numbers()
    fig_f5.add_numbers(nb, sp, rec)
    item = {i.key: i for i in nb.items}["proton.f5.optimum.d0_50"]
    assert not item.available and item.value is None
    f4 = fig_f4.analyse(sp)
    assert f4["by_class"]["d0_20"]["eta"]["optimum"].value is None


def test_an_all_pairs_oracle_with_no_mixing_draws_nothing(proton, tmp_path):
    sp = _with_oracle(proton, W=np.zeros_like(proton.oracle["W"]), W_groups=np.zeros_like(proton.oracle["W_groups"]))
    nb = numbers.Numbers()
    paths = fig_f4.make(sp, tmp_path, nb) + fig_f5.make(sp, tmp_path, nb)
    assert len(paths) == 4 * len(style.FORMATS)
    assert any(not i.available for i in nb.items)


# ---------------------------------------------------------------------------------------------- colours --

def test_the_named_lines_are_measured_apart():
    rep = ov.colour_report()
    assert rep["worst_pair_de2000"] >= 12.0
    assert min(rep["contrast_face"].values()) >= 3.0 and min(rep["contrast_fill"].values()) >= 3.0
    f5 = fig_f5.colour_report()
    assert f5["worst_pair_de2000"] >= 12.0 and min(f5["contrast_face"].values()) >= 3.0
    assert f5["layout_shades_contrast"] >= 3.0 and f5["layout_dark_on_face"] >= 3.0
    assert colour.contrast(ov.OUTLINE, style.FACE) >= 3.0


def test_f5_numbers_name_the_layout_and_the_front_layers(proton):
    rec = fig_f5.analyse(proton)
    nb = numbers.Numbers()
    fig_f5.add_numbers(nb, proton, rec)
    for k, row in rec["classes"].items():
        if "eta" not in row:
            continue
        assert sum(row["widths"]) == rec["n_layers"] and len(row["widths"]) == 13
        assert np.nansum(row["mixing"]["value"]) == pytest.approx(1.0)
        assert row["front_layers_50"] <= row["front_layers_80"]
    keys = {i.key for i in nb.items}
    assert {f"proton.f5.optimum.{k}" for k in rec["classes"]} <= keys


def _texts(fig) -> list[str]:
    from matplotlib.text import Text
    return [t.get_text() for t in fig.findobj(Text)]


def test_aggregates_without_shower_groups_fall_back_to_pair_groups(proton):
    sp = dataclasses.replace(proton, oracle={k: v for k, v in proton.oracle.items() if "touch" not in k})
    rec = fig_f4.analyse(sp)
    e = rec["eta"]["hw1"]
    assert rec["shower_groups"] is False and e.lo is not None
    assert e.inflation is None and "dyadic-robust" not in e.method and "groups of pairs" in e.method
    fig, _ = fig_f4.build_by_d(sp, rec)
    assert any("(pairs only)" in t for t in _texts(fig))
    fig, _ = fig_f4.build_landscape(sp, rec)
    assert any("(pairs only)" in t for t in _texts(fig))
    f5 = fig_f5.analyse(sp)
    assert f5["shower_groups"] is False
    fig, _ = fig_f5.build_f5(sp, f5)
    assert any("over pairs only" in t for t in _texts(fig))
    assert not any("over pairs and showers" in t for t in _texts(fig))


def test_a_class_whose_jackknife_gives_no_interval_is_said_and_counted(proton, f4_rec, tmp_path):
    rec = dict(f4_rec)
    rec["by_class"] = {c: dict(r) for c, r in f4_rec["by_class"].items()}
    c = next(c for c, r in rec["by_class"].items() if r["drawable"] and r["defined"])
    why = "θ is undefined with 1 of 32 shower groups left out"
    row = rec["by_class"][c]
    row["eta"] = {k: dataclasses.replace(e, lo=None, hi=None, method=f"{e.method}; no interval: {why}")
                  for k, e in row["eta"].items()}
    fig, out = fig_f4.build_by_d(proton, rec)
    series = [k for k in ("optimum", "hw1", "epic7") if k in rec["named"]]
    assert sorted(out["no_interval"]) == sorted((k, c, why) for k in series)
    assert all(c not in classes for classes in out["drawn"].values())
    assert "no interval: not drawn" in _texts(fig)
    style.save(fig, tmp_path, "f4_no_interval")
    assert style.LAYOUT_REPORT["f4_no_interval"] == []
