"""F7: files, text sizes, the three quantities' points, the position panel's selection, the grid's shared rows."""
import copy

import numpy as np
import pytest

from ai4eic import aggregates, fig_f1, fig_f7, numbers, schema, singles, stats, style

SPECIES = ("proton", "pion", "electron")


@pytest.fixture(scope="module")
def pion_sp(synth_aggregates):
    return aggregates.load(synth_aggregates, "pion")


@pytest.fixture(scope="module")
def pion(pion_sp):
    return fig_f7.prepare(pion_sp)


def _drawable_bins(ctx, r="60"):
    return [b for b, e in enumerate(ctx.est["position"][r]) if e.drawable]


def test_files(synth_aggregates, tmp_path):
    sps = [aggregates.load(synth_aggregates, n) for n in SPECIES]
    nb = numbers.Numbers()
    names = set()
    for sp in sps:
        names |= {p.name for p in fig_f7.make(sp, tmp_path, nb)}
    names |= {p.name for p in fig_f7.make_grid(sps, tmp_path, nb)}
    stems = [f"f7_{n}" for n in SPECIES] + ["f7_grid"]
    for stem in stems:
        for ext in ("pdf", "svg", "png"):
            assert f"{stem}.{ext}" in names
        assert style.LAYOUT_REPORT[stem] == [], stem


def test_text_and_ranges(pion):
    fig, rec = fig_f7.build_species(pion)
    assert style.check_min_text(fig) == []
    for q, p in rec["panels"].items():
        assert p["ylim"][0] == 0
        for s in p["series"].values():
            if s["hi"].size:
                assert p["ylim"][1] >= s["hi"].max() - 1e-9


def test_energy_and_angle_points(pion_sp, pion):
    f1 = fig_f1.prepare(pion_sp)
    for r in pion.readouts:
        for b, est in enumerate(pion.est["energy"][r]):
            ref = f1.per_bin[r][b].sigma68
            assert est.value == ref.value and est.lo == ref.lo and est.hi == ref.hi
    ang = singles.angle_residuals_mrad(pion.ss)
    for r in pion.readouts:
        ref = singles.per_bin(ang[r], pion.ss.bins, pion.n_bins, singles.SERIES_CODE["angle:" + r])
        for b, e in enumerate(pion.est["angle"][r]):
            assert e.value == ref[b].sigma68.value
    fig, rec = fig_f7.build_species(pion)
    s = rec["panels"]["energy"]["series"]["60"]
    assert np.allclose(s["y"], [pion.est["energy"]["60"][b].value * 100 for b in s["drawn"]])


def test_only_close_pairs_enter(pion_sp, pion):
    d = pion_sp.slot("d")[pion.pos_slots]
    assert np.all(np.isfinite(d)) and np.all(d < 100)
    assert pion.pos_slots.size == np.count_nonzero(pion_sp.d_class_mask(0, 100) & (pion_sp.slot("p") > 0)
                                                   & (pion_sp.slot("e_vis") > 0))


def test_perfect_centroid_gives_zero(pion_sp):
    sp = copy.deepcopy(pion_sp)
    for a in "xy":
        sp.slots[f"c_split_{a}__60"] = sp.slots[f"c_true_{a}"].copy()
    ctx = fig_f7.prepare(sp)
    vals = [e.value for e in ctx.est["position"]["60"] if e.value is not None]
    assert vals and all(v == 0 for v in vals)


def test_nan_centroids_left_out_and_counted(pion_sp):
    sp = copy.deepcopy(pion_sp)
    base = fig_f7.prepare(pion_sp)
    close = np.flatnonzero(sp.d_class_mask(0, 100) & (sp.slot("p") > 0))
    hit = close[:25]
    sp.slots["c_split_x__hw1"] = sp.slots["c_split_x__hw1"].copy()
    sp.slots["c_split_x__hw1"][hit] = np.nan
    ctx = fig_f7.prepare(sp)
    inb = int(np.count_nonzero(stats.bin_index(sp.slot("p")[hit]) >= 0))
    assert ctx.pos_missing["hw1"].sum() - base.pos_missing["hw1"].sum() == inb
    assert ctx.pos_missing["60"].sum() == base.pos_missing["60"].sum()
    assert [e.n for e in ctx.est["position"]["60"]] == [e.n for e in base.est["position"]["60"]]


def test_empty_state(pion_sp):
    sp = copy.deepcopy(pion_sp)
    sp.slots["d"] = np.full_like(sp.slots["d"], np.nan, dtype=float)
    ctx = fig_f7.prepare(sp)
    fig, rec = fig_f7.build_species(ctx)
    assert rec["panels"]["position"]["empty"]
    assert any("no bin reaches 20 pairs" in t.get_text() for t in fig.axes[1].texts)
    assert style.check_min_text(fig) == []


def test_grid_rows_share_range(synth_aggregates):
    ctxs = [fig_f7.prepare(aggregates.load(synth_aggregates, n)) for n in SPECIES]
    fig, rec = fig_f7.build_grid(ctxs)
    assert style.check_min_text(fig) == []
    for q in fig_f7.QUANTITIES:
        ylims = {rec["panels"][(q, c.sp.name)]["ylim"] for c in ctxs}
        assert len(ylims) == 1
        top = ylims.pop()
        assert top[0] == 0
        for c in ctxs:
            for s in rec["panels"][(q, c.sp.name)]["series"].values():
                if s["hi"].size:
                    assert s["hi"].max() <= top[1] + 1e-9


def test_drawn_bins_drawable(pion):
    fig, rec = fig_f7.build_species(pion)
    for q, p in rec["panels"].items():
        for r, s in p["series"].items():
            for b in s["drawn"]:
                e = pion.est[q][r][b]
                assert e.drawable and e.lo is not None
                assert e.n_gate >= 20


def test_angle_reference_covers_every_species_and_readout():
    assert set(fig_f7.ANGLE_REFERENCE) == set(schema.SPECIES)
    for refs in fig_f7.ANGLE_REFERENCE.values():
        assert set(refs) == set(schema.READOUTS)
        assert refs["60"] < refs["hw1"] < refs["epic7"]   # his table: every readout loses angle


def test_numbers(pion_sp, pion):
    nb = numbers.Numbers()
    fig_f7.add_numbers(pion, nb)
    byk = {i.key: i for i in nb.items}
    for r, ref in (("60", 0.861), ("hw1", 1.025), ("epic7", 1.163)):
        n9 = byk[f"f7.angle.sigma68.pion.{r}.0-80"]
        assert n9.slide == "9" and n9.extra["reference"] == ref
        assert n9.extra["reference_source"] == fig_f7.ANGLE_REFERENCE_SOURCE
        assert n9.extra["difference"] == pytest.approx(n9.value - ref)
        # only the full range carries the table's value: his σ68 is over 0–80 GeV/c
        assert "reference" not in byk[f"f7.angle.sigma68.pion.{r}.5-80"].extra
    r = byk["f7.position.r68.pion.60.D<100.all-p"]
    assert r.n_pairs is not None and r.n is not None
    assert any(k.startswith("f7.depth.sigma68.pion") for k in byk)
    assert "f7.no_centroid.pion.60" in byk
    assert all(k.startswith("f7.") for k in byk)


def test_an_empty_slot_is_counted_apart_from_lost_splits(pion_sp):
    sp = copy.deepcopy(pion_sp)
    base = fig_f7.prepare(pion_sp)
    close = np.flatnonzero(sp.d_class_mask(0, 100) & (sp.slot("p") > 0) & (sp.slot("e_vis") > 0))
    hit = close[:4]
    sp.slots["e_vis"] = sp.slots["e_vis"].copy()
    sp.slots["e_vis"][hit] = 0.0
    for a in "xy":
        sp.slots[f"c_true_{a}"] = sp.slots[f"c_true_{a}"].copy()
        sp.slots[f"c_true_{a}"][hit] = np.nan          # no deposit, no true centroid
    ctx = fig_f7.prepare(sp)
    assert ctx.pos_empty == base.pos_empty + 4 and ctx.pos_slots.size == base.pos_slots.size - 4
    assert not np.isin(hit, ctx.pos_slots).any()
    for r in ctx.readouts:                               # not counted as a lost split
        assert ctx.pos_missing[r].sum() == base.pos_missing[r].sum()
    nb = numbers.Numbers()
    fig_f7.add_numbers(ctx, nb)
    assert {i.key: i for i in nb.items}["f7.empty_slots.pion"].value == ctx.pos_empty


def test_position_intervals_are_two_way(pion):
    assert pion.pos_cq.two_way
    drawn = [e for r in pion.readouts for e in pion.est["position"][r] if e.lo is not None]
    assert drawn and all(e.inflation is not None for e in drawn)
