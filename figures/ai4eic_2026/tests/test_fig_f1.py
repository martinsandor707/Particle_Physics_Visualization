"""F1 (slide 6 left): files, text sizes, drawn bins, ranges, and the numbers, on the synthetic aggregates."""
import numpy as np
import pytest

from ai4eic import aggregates, fig_f1, numbers, singles, stats, style

SPECIES = ("proton", "pion", "electron")


@pytest.fixture(scope="module")
def pion(synth_aggregates):
    sp = aggregates.load(synth_aggregates, "pion")
    return fig_f1.prepare(sp)


@pytest.mark.parametrize("name", SPECIES)
def test_files(synth_aggregates, tmp_path, name):
    sp = aggregates.load(synth_aggregates, name)
    nb = numbers.Numbers()
    paths = fig_f1.make(sp, tmp_path, nb)
    names = {p.name for p in paths}
    for stem in (f"f1_{name}", f"f1_{name}_vs_literature", f"f1_{name}_fit_terms"):
        for ext in ("pdf", "svg", "png"):
            assert f"{stem}.{ext}" in names
    assert all(p.exists() and p.stat().st_size > 0 for p in paths)
    assert any(i.key.startswith("sigma68.") for i in nb.items)
    for stem in (f"f1_{name}", f"f1_{name}_vs_literature", f"f1_{name}_fit_terms"):
        assert style.LAYOUT_REPORT[stem] == [], stem


@pytest.mark.parametrize("builder", ("build_main", "build_vs_literature"))
def test_text_and_ranges(pion, builder):
    fig, rec = getattr(fig_f1, builder)(pion)
    assert style.check_min_text(fig) == []
    assert rec["top_ylim"][0] == 0 and rec["bottom_ylim"][0] == 0
    top = max((s["hi"].max() for s in rec["series"].values() if s["hi"].size), default=0)
    assert rec["top_ylim"][1] >= top - 1e-9
    bt = max((s["hi"].max() for s in rec["ratio"].values() if s["hi"].size), default=0)
    assert rec["bottom_ylim"][1] >= bt - 1e-9
    for part in (rec["series"], rec["ratio"]):
        for k, s in part.items():
            assert len(s["drawn"]) == s["x"].size


def test_drawn_bins_are_drawable(pion):
    fig, rec = fig_f1.build_main(pion)
    for k, s in rec["series"].items():
        for b in s["drawn"]:
            assert pion.per_bin[k][b].sigma68.drawable and pion.per_bin[k][b].n >= 20
    for k, s in rec["ratio"].items():
        for b in s["drawn"]:
            assert pion.ratio_sum[k][b].drawable


def test_sum_values_match_singles(pion):
    fig, rec = fig_f1.build_main(pion)
    ref = singles.per_bin(pion.res["sum"], pion.ss.bins, pion.n_bins, singles.SERIES_CODE["sum"])
    s = rec["series"]["sum"]
    assert np.allclose(s["y"], [ref[b].sigma68.value * 100 for b in s["drawn"]])
    assert np.allclose(s["hi"], [ref[b].sigma68.hi * 100 for b in s["drawn"]])


def test_numbers(synth_aggregates):
    sp = aggregates.load(synth_aggregates, "pion")
    ctx = fig_f1.prepare(sp)
    nb = numbers.Numbers()
    fig_f1.add_numbers(ctx, nb)
    byk = {i.key: i for i in nb.items}
    for k in ("sum", "60", "hw1", "epic7"):
        for lo, hi in fig_f1.RANGES:
            assert f"sigma68.pion.{k}.{lo:g}-{hi:g}" in byk
            assert f"median.pion.{k}.{lo:g}-{hi:g}" in byk
            assert byk[f"sigma68.pion.{k}.{lo:g}-{hi:g}"].definition
    assert byk["sigma68.pion.60.0-80"].extra["reference"] == 8.10
    for k in ("60", "hw1", "epic7"):
        for lo, hi in fig_f1.RANGES:
            g = byk[f"gain.pion.{k}.{lo:g}-{hi:g}"]
            s = byk[f"sigma68.pion.sum.{lo:g}-{hi:g}"].value
            n = byk[f"sigma68.pion.{k}.{lo:g}-{hi:g}"].value
            assert g.value == pytest.approx(s / n, rel=1e-9)
