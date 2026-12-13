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


def _panels(rec: dict) -> list[dict]:
    """A record's columns (build_main: contained and leaking) or the record itself (build_vs_literature)."""
    return list(rec["columns"].values()) if "columns" in rec else [rec]


@pytest.mark.parametrize("builder", ("build_main", "build_vs_literature"))
def test_text_and_ranges(pion, builder):
    fig, rec = getattr(fig_f1, builder)(pion)
    assert style.check_min_text(fig) == []
    for col in _panels(rec):
        assert col["top_ylim"][0] == 0 and col["bottom_ylim"][0] == 0
        top = max((s["hi"].max() for s in col["series"].values() if s["hi"].size), default=0)
        assert col["top_ylim"][1] >= top - 1e-9
        bt = max((s["hi"].max() for s in col["ratio"].values() if s["hi"].size), default=0)
        assert col["bottom_ylim"][1] >= bt - 1e-9
        assert col["bottom_ylim"][1] > 1.0                  # the y = 1 rule lies inside the panel, not on its frame
        for part in (col["series"], col["ratio"]):
            for k, s in part.items():
                assert len(s["drawn"]) == s["x"].size
    if "columns" in rec:                                     # the two columns share their ratio axis
        assert len({c["bottom_ylim"] for c in rec["columns"].values()}) == 1


def test_the_columns_split_the_showers_by_containment(pion):
    m = pion.masks
    assert not np.any(m["contained"] & m["leaking"]) and np.all(m["contained"] | m["leaking"])
    np.testing.assert_array_equal(m["contained"], pion.ss.contained)
    fig, rec = fig_f1.build_main(pion)
    assert set(rec["columns"]) == set(fig_f1.SUBSETS)
    assert rec["columns"]["contained"]["share"] == pytest.approx(m["contained"].mean())


def test_drawn_bins_are_drawable(pion):
    fig, rec = fig_f1.build_main(pion)
    for sub, col in rec["columns"].items():
        for k, s in col["series"].items():
            for b in s["drawn"]:
                assert pion.per_bin[sub][k][b].sigma68.drawable and pion.per_bin[sub][k][b].n >= 20
        for k, s in col["ratio"].items():
            for b in s["drawn"]:
                assert pion.ratio_sf[sub][k][b].drawable


@pytest.mark.parametrize("key", fig_f1.DRAWN)
def test_the_drawn_series_match_singles(pion, key):
    fig, rec = fig_f1.build_main(pion)
    for sub, col in rec["columns"].items():
        ref = singles.per_bin(pion.res[key], pion.ss.bins, pion.n_bins, singles.SERIES_CODE[key], sub,
                              pion.masks[sub])
        s = col["series"][key]
        assert np.allclose(s["y"], [ref[b].sigma68.value * 100 for b in s["drawn"]])
        assert np.allclose(s["hi"], [ref[b].sigma68.hi * 100 for b in s["drawn"]])


def test_tamas_sum_is_in_the_numbers_only(pion):
    """Martin, 2026-12-13: Tamás's calibrated sum is drawn on no F1 figure; its σ68, medians and gains stay in the
    numbers, which slide 6's table quotes."""
    from matplotlib.text import Text

    assert "sum" not in fig_f1.DRAWN and "sum" in pion.keys
    for builder in ("build_main", "build_vs_literature"):
        fig, rec = getattr(fig_f1, builder)(pion)
        assert not any("Tamás" in t.get_text() for t in fig.findobj(Text)), builder
        for col in _panels(rec):
            assert "sum" not in col["series"] and "sum" not in col["ratio"], builder
            assert "sum" not in col.get("fits", {}), builder
    nb = numbers.Numbers()
    fig_f1.add_numbers(pion, nb)
    keys = {i.key for i in nb.items}
    assert "sigma68.pion.sum.0-80" in keys and "gain.pion.60.0-80" in keys
    assert not any(k.startswith("not_drawn.") and k.endswith(".sum") for k in keys)


def test_the_sampling_fraction_sum_is_the_energy_sum_over_f(pion):
    sf = pion.sf
    want = pion.ss.e_vis / sf.of(pion.ss.fold) / pion.ss.p - 1.0
    np.testing.assert_allclose(pion.res["sf"], want, rtol=0, atol=1e-12)
    for k in (0, 1):
        m = (pion.ss.fold == k) & pion.ss.contained & (pion.ss.e_vis > 0)
        assert sf.f[k] == pytest.approx(np.median(pion.ss.e_vis[m] / pion.ss.p[m]))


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
    assert rec["columns"]["leaking"]["fits"] == {}              # fitted on the contained showers only
    seen = 0
    for k, f in rec["columns"]["contained"]["fits"].items():
        fit = pion.fits[k]
        if not len(f["x"]):
            assert fit is None or not fit.converged
            continue
        e = pion.positions["contained"].e[sorted(fit.bins)]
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
        where, curve = name.split(":", 1)
        assert where in (*fig_f1.SUBSETS, "vs_literature")
        assert curve == "literature" or curve.startswith("fit:")
        assert c["peak"] > 0 and c["p_above_top"][0] <= c["p_above_top"][1]
