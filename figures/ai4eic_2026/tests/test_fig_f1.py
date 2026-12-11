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
    assert rec["bottom_ylim"][1] > 1.0                      # the y = 1 rule lies inside the panel, not on its frame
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


def test_fits_are_drawn_over_their_fitted_bins_only(pion):
    fig, rec = fig_f1.build_main(pion)
    seen = 0
    for k, f in rec["fits"].items():
        fit = pion.fits[k]
        if not len(f["x"]):
            assert fit is None or not fit.converged
            continue
        e = pion.ss.positions.e[sorted(fit.bins)]
        assert f["x"][0] == pytest.approx(e.min()) and f["x"][-1] == pytest.approx(e.max())
        assert f["x"][0] > fig_f1.FIT_E_LO              # the first bin's position, never the 5 GeV/c edge
        seen += 1
    assert seen


def test_a_curve_above_the_top_gets_a_caret_and_its_peak():
    import matplotlib.pyplot as plt
    x = np.linspace(5, 80, 200)
    y = 30.0 / np.sqrt(x)                                # 13.4 at 5, 6.0 at 25
    assert style.curve_clipped(x, y, 20.0) is None
    info = style.curve_clipped(x, y, 6.0)
    assert info["peak"] == pytest.approx(y[0]) and info["x_peak"] == 5.0
    assert info["edge_x"] == [pytest.approx(25.0, abs=0.2)]      # where 30/√x meets 6
    assert info["x_over"][0] == 5.0 and info["x_over"][1] < 25.0
    every = style.curve_clipped(x, y + 100.0, 6.0)
    assert every["edge_x"] == [5.0]                      # wholly above: the caret at its peak
    fig, ax = plt.subplots()
    ax.set_ylim(0, 6.0)
    n_lines = len(ax.lines)
    got = fig_f1.mark_curves(ax, {"fit:sum": {"x": x, "y": y, "colour": "#666666"},
                                  "fit:60": {"x": x, "y": y / 10, "colour": "#2a78d6"}}, 6.0)
    assert set(got) == {"fit:sum"} and len(ax.lines) == n_lines + 1
    plt.close(fig)


def test_clipped_curves_are_counted(synth_aggregates, tmp_path):
    sp = aggregates.load(synth_aggregates, "proton")
    nb = numbers.Numbers()
    fig_f1.make(sp, tmp_path, nb)
    item = {i.key: i for i in nb.items}["clipped_curves.proton"]
    assert item.value == len(item.extra["curves"])
    for name, c in item.extra["curves"].items():
        assert name == "literature" or name.startswith("fit:")
        assert c["peak"] > 0 and c["p_above_top"][0] <= c["p_above_top"][1]
