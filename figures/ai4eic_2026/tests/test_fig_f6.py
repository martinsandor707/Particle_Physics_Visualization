"""F6 (slide 15): files, ranges, drawn bins, the isolated shower against F1's, lost splits, the text boxes."""
import copy

import numpy as np
import pytest

from ai4eic import aggregates, fig_f6, numbers, singles, stats, style

SPECIES = ("proton", "pion", "electron")


@pytest.fixture(scope="module")
def pion_ctx(synth_aggregates):
    return fig_f6.prepare(aggregates.load(synth_aggregates, "pion"))


@pytest.fixture(scope="module")
def built(pion_ctx):
    fig, rec = fig_f6.build(pion_ctx)
    yield fig, rec
    import matplotlib.pyplot as plt
    plt.close(fig)


@pytest.mark.parametrize("name", SPECIES)
def test_files(synth_aggregates, tmp_path, name):
    sp = aggregates.load(synth_aggregates, name)
    nb = numbers.Numbers()
    paths = fig_f6.make(sp, tmp_path, nb)
    names = {p.name for p in paths}
    for stem in (f"f6_{name}", f"f6_{name}_fit_terms"):
        for ext in ("pdf", "svg", "png"):
            assert f"{stem}.{ext}" in names
        assert style.LAYOUT_REPORT[stem] == [], stem
    assert all(p.exists() and p.stat().st_size > 0 for p in paths)
    keys = {i.key for i in nb.items}
    assert all(k.startswith("f6.") for k in keys)
    assert f"f6.{name}.0-100.epic7.excess" in keys and f"f6.{name}.all.hw1.bias_median" in keys


def test_text_and_ranges(built):
    fig, rec = built
    assert style.check_min_text(fig) == []
    axes = rec["axes"]
    tops = [axes[0, c].get_ylim() for c in range(3)]
    bots = [axes[1, c].get_ylim() for c in range(3)]
    assert len(set(tops)) == 1 and len(set(bots)) == 1
    assert tops[0][0] == 0 and bots[0][0] == 0
    assert bots[0][1] > 1.0                     # the ratio panels' y = 1 rule lies inside them (style.ratio_top)
    for p in rec["panels"]:
        for part, lim in (("series", tops[0][1]), ("ratio", bots[0][1])):
            for s in p[part].values():
                assert (s["hi"] <= lim + 1e-9).all()
    assert [p["clipped"] for p in rec["panels"]]


def test_drawn_bins_are_drawable(pion_ctx, built):
    _, rec = built
    for c, p in enumerate(rec["panels"]):
        cr = pion_ctx.classes[c]
        for k, s in p["series"].items():
            assert len(s["drawn"]) == s["x"].size
            for b in s["drawn"]:
                assert cr.sigma[k][b].drawable and cr.sigma[k][b].n_gate >= 20
        for k, s in p["ratio"].items():
            for b in s["drawn"]:
                assert cr.ratio[k][b].drawable and cr.ratio[k][b].n_gate >= 20


def test_fits_and_excess_use_no_training_edge(pion_ctx):
    for cr in pion_ctx.classes:
        for fit in cr.fits.values():
            if fit is not None:
                assert all(cr.positions.edges[b] < 70.0 for b in fit.bins)
        for r, ex in cr.excess.items():
            if ex is None:
                continue
            for b in ex["bins"]:
                assert 5.0 <= cr.positions.edges[b] < 70.0
                assert cr.ratio[r][b].n_gate >= 20


def test_isolated_equals_f1_sampling_fraction_sum(synth_aggregates):
    """F6's isolated single pion is F1's sampling-fraction sum on the same showers (the same out-of-fold f)."""
    sp = aggregates.load(synth_aggregates, "pion")
    ctx = fig_f6.prepare(sp)
    f1 = singles.energy_residuals(ctx.ss, singles.calibration(ctx.ss), ctx.sf)["sf"]
    kept = np.flatnonzero(ctx.keep)
    pos = np.searchsorted(kept, ctx.ss.slot)
    inside = (pos < kept.size) & (kept[np.minimum(pos, kept.size - 1)] == ctx.ss.slot)
    assert inside.any()
    assert np.allclose(ctx.res[fig_f6.ISO][pos[inside]], f1[inside], rtol=0, atol=1e-12)
    # the same key gives the same value wherever it sits
    keys = sp.key[kept]
    for j in np.flatnonzero(inside)[::max(1, int(inside.sum()) // 20)]:
        same = np.flatnonzero((keys == keys[pos[j]]).all(axis=1))
        assert np.allclose(ctx.res[fig_f6.ISO][same], f1[j])


def test_only_pairs_with_both_showers_contained_enter(synth_aggregates):
    sp = aggregates.load(synth_aggregates, "pion")
    ctx = fig_f6.prepare(sp)
    from ai4eic import containment
    c = containment.of_species(sp).contained
    kept = np.flatnonzero(ctx.keep)
    assert np.all(c[kept] & c[kept ^ 1])
    assert ctx.n_not_contained > 0


def test_lost_splits_stay(synth_aggregates):
    sp = aggregates.load(synth_aggregates, "pion")
    base = fig_f6.prepare(sp)
    sp2 = copy.deepcopy(sp)
    arr = np.array(sp2.slots["e_split__hw1"], dtype=np.float64)
    kept = np.flatnonzero(base.keep)
    hit = kept[:10]
    arr[hit[:5]] = 0.0
    arr[hit[5:]] = -1.0
    sp2.slots["e_split__hw1"] = arr
    ctx = fig_f6.prepare(sp2)
    kidx = np.searchsorted(kept, hit)
    assert (ctx.res["hw1"][kidx] == -1.0).all()
    allc = ctx.classes[-1]
    assert allc.n_slots == base.classes[-1].n_slots
    in_all = allc.mask[kidx]
    assert allc.lost["hw1"] >= int(in_all.sum())
    assert allc.lost["hw1"] - base.classes[-1].lost["hw1"] == int((in_all & (base.e_hat["hw1"][kidx] > 0)).sum())


def test_text_boxes_cover_no_point(built):
    fig, rec = built
    axes = rec["axes"]
    assert rec["box_hits"] == []
    for c in range(3):
        assert fig_f6.box_hits(axes[0, c], rec["boxes"][c], rec["panels"][c]) == []


def test_empty_panels_say_so(built):
    fig, rec = built
    for c, p in enumerate(rec["panels"]):
        texts = [t.get_text() for t in rec["axes"][0, c].texts]
        assert (fig_f6.NO_BIN in texts) == p["empty"]


def test_self_ratio_is_one():
    rng = np.random.default_rng(1)
    reps = np.abs(rng.normal(1.0, 0.1, 500))
    est = stats.ratio_estimate(0.9, reps, 0.9, reps, 100, "m", n_clusters=50)
    assert est.value == 1.0 and est.lo == est.hi == 1.0


def test_signed_prints_a_rounded_zero_unsigned():
    assert fig_f6._signed(-0.0338, 1) == "0.0" and fig_f6._signed(0.04, 1) == "0.0"
    assert fig_f6._signed(3.8, 1) == "+3.8" and fig_f6._signed(-3.8, 1) == f"{style.MINUS}3.8"


def test_fits_are_drawn_over_their_fitted_bins(pion_ctx, built):
    _, rec = built
    seen = 0
    for c, p in enumerate(rec["panels"]):
        cr = pion_ctx.classes[c]
        for k, f in p["fits"].items():
            if not len(f["x"]):
                continue
            e = cr.positions.e[sorted(cr.fits[k].bins)]
            assert f["x"][0] == pytest.approx(e.min()) and f["x"][-1] == pytest.approx(e.max())
            seen += 1
        assert isinstance(p["clipped_curves"], dict)
    assert seen


def test_bins_not_drawn_are_counted(pion_ctx, built):
    _, rec = built
    nb = numbers.Numbers()
    fig_f6.add_numbers(pion_ctx, nb, rec)
    items = {i.key: i for i in nb.items}
    total = 0
    for c, (key, _lo, _hi) in enumerate(fig_f6.PANELS):
        cr = pion_ctx.classes[c]
        for s, k in enumerate(pion_ctx.keys):
            it = items[f"f6.pion.{key}.{k}.not_drawn"]
            want = [b for b in range(fig_f6.N_BINS) if cr.cq.n[s, b] > 0 and not fig_f6.is_drawn(cr.sigma[k][b])]
            assert it.value == len(want) == len(it.extra["bins"])
            assert not set(rec["panels"][c]["series"][k]["drawn"]) & set(want)
            for row in it.extra["bins"]:
                assert row["n_pairs"] <= row["n"] and row["why"]
            total += it.value
        assert f"f6.pion.{key}.clipped_curves" in items
    assert items["f6.pion.box_overlap"].value == 0
    assert total, "the synthetic pion data leave some bin below 20 pairs"


def test_a_box_that_cannot_clear_is_reported(synth_aggregates, tmp_path, monkeypatch):
    sp = aggregates.load(synth_aggregates, "pion")
    monkeypatch.setattr(fig_f6, "box_hits", lambda ax, text, record, pad_px=7.0: ["epic7 bin 3"])
    nb = numbers.Numbers()
    fig_f6.make(sp, tmp_path, nb)
    assert any("still cover epic7 bin 3" in m for m in style.LAYOUT_REPORT["f6_pion"])
    item = {i.key: i for i in nb.items}["f6.pion.box_overlap"]
    assert item.value == 3 and item.extra["raises"] == 12


def test_two_way_intervals_reach_the_payload(pion_ctx):
    cr = pion_ctx.classes[0]
    assert cr.cq.two_way and cr.cq.replicates.shape[-1] == 2 * stats.CLUSTER_REPLICATES
    widened = [e for k in pion_ctx.keys for e in cr.sigma[k] if e.lo is not None]
    assert widened and all(e.inflation is not None and e.inflation >= 1.0 for e in widened)


def test_the_box_takes_the_drawn_bins_and_never_divides_by_zero():
    from types import SimpleNamespace
    nbins, B = fig_f6.N_BINS, 1000
    rng = np.random.default_rng(31)

    def est(v, interval=True):
        return stats.Estimate(v, v - 0.05 if interval else None, v + 0.05 if interval else None,
                              0.02 if interval else None, 100, "m", 40)

    ests = [stats.Estimate(None, n=0, method="m")] * nbins
    ests[1], ests[2], ests[3] = est(1.1), est(1.2), est(1.3)
    ests[4] = est(5.0, interval=False)                  # 40 pairs, but its interval was withheld: not drawn
    reps = np.ones((2, nbins, 2 * B))
    reps[0] = rng.normal(1.2, 0.02, (nbins, 2 * B))
    args = {"cq": SimpleNamespace(method="two-way bootstrap", two_way=True),
            "bins": np.repeat(np.arange(nbins), 30), "pair": np.arange(30 * nbins),
            "pos": SimpleNamespace(in_training_edge=lambda: np.zeros(nbins, bool))}
    ex = fig_f6._excess(None, args, 0, 1, None, reps, ests)
    assert ex["bins"] == [1, 2, 3]
    assert ex["est"].value == pytest.approx(0.2) and ex["est"].lo is not None
    # an isolated σ68 of 0 makes its replicates undefined, never infinite: 3% of them withhold the interval
    reps[1, 2, :30] = 0.0
    ex0 = fig_f6._excess(None, args, 0, 1, None, reps, ests)
    assert ex0["est"].value == pytest.approx(0.2) and ex0["est"].lo is None
    assert "3.0% of the replicates undefined" in ex0["est"].method
