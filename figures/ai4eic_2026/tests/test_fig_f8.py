"""F8: files and text sizes, 1:1 maps that show their window, the bands, the windows, the colours and the enrichment."""
import dataclasses
import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from ai4eic import aggregates, fig_f8, numbers, style

SPECIES = ("proton", "pion", "electron")
MAP_STEMS = ("f8_truth_xz_{}", "f8_truth_yz_{}", "f8_attention_xz_{}", "f8_attention_yz_{}")
REPO = Path(__file__).resolve().parents[3]


def _snapshot(fig) -> dict:
    """What a test checks of a figure, taken just before it is saved (and closed)."""
    fig.canvas.draw()
    W, H = fig.get_size_inches()
    axes = []
    for ax in fig.axes:
        pos = ax.get_position()
        axes.append({"xlim": ax.get_xlim(), "ylim": ax.get_ylim(), "w_in": pos.width * W, "h_in": pos.height * H})
    return {"small": style.check_min_text(fig), "axes": axes, "size_in": (W, H)}


@pytest.fixture(scope="module")
def drawn(synth_aggregates, tmp_path_factory):
    """Every species' F8 drawn once, each figure's snapshot taken as it is saved."""
    out = tmp_path_factory.mktemp("f8")
    nb = numbers.Numbers()
    seen: dict[str, dict] = {}
    files: list[Path] = []
    original = style.save

    def save(fig, out_dir, stem):
        seen[stem] = _snapshot(fig)
        return original(fig, out_dir, stem)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(style, "save", save)
        sps = {n: aggregates.load(synth_aggregates, n) for n in SPECIES}
        for sp in sps.values():
            files += fig_f8.make(sp, out, nb)
    return {"seen": seen, "files": {p.name for p in files}, "nb": nb, "sps": sps}


def test_files_text_and_layout(drawn):
    for sp in SPECIES:
        for stem in (f"f8_bands_{sp}",) + tuple(s.format(sp) for s in MAP_STEMS):
            for ext in ("pdf", "svg", "png"):
                assert f"{stem}.{ext}" in drawn["files"], stem
            assert style.LAYOUT_REPORT[stem] == [], (stem, style.LAYOUT_REPORT[stem])
            assert drawn["seen"][stem]["small"] == [], stem


def test_maps_are_isometric_and_show_their_whole_window(drawn):
    for name, sp in drawn["sps"].items():
        sh = fig_f8.choose_shower(sp.attention)
        assert sh is not None
        for version in ("truth", "attention"):
            for axis in ("x", "y"):
                snap = drawn["seen"][f"f8_{version}_{axis}z_{name}"]
                lay = fig_f8.layout(sp, sh, axis)
                assert snap["size_in"][1] < 7.5, "the figure no longer fits a 16:9 slide"
                for m in snap["axes"][:2]:
                    assert m["xlim"] == pytest.approx((0.0, lay.z_end))
                    per_in_z = (m["xlim"][1] - m["xlim"][0]) / m["w_in"]
                    per_in_t = (m["ylim"][1] - m["ylim"][0]) / m["h_in"]
                    assert per_in_t == pytest.approx(per_in_z, rel=5e-3), "the map is not 1:1"
                    assert m["ylim"][0] <= lay.win.centre - lay.win.half + 1e-6
                    assert m["ylim"][1] >= lay.win.centre + lay.win.half - 1e-6
                share = 100.0 * sh.e_layer / sh.e_layer.sum()
                tops = [share.max()]
                if version == "attention":
                    tops += [float(np.max(c)) for net, _ in fig_f8.COLUMNS for c in fig_f8.attention_shares(sh, net)
                             if c is not None]
                for p in snap["axes"][2:4]:
                    assert p["ylim"][0] == 0.0
                    assert p["ylim"][1] >= max(tops) - 1e-9, "a profile leaves the top"
                    assert p["xlim"] == pytest.approx((0.0, lay.z_end))


def test_the_band_figure_holds_every_drawn_interval(drawn):
    for name, sp in drawn["sps"].items():
        A = sp.attention
        ax = drawn["seen"][f"f8_bands_{name}"]["axes"]
        his = [e.hi for band in ("middle", "end") for net in ("energy", "angle") for meas in fig_f8.MEASURE_STYLE
               for b in range(A["g_n"].shape[0])
               for e in [fig_f8.enrichment(A, net, meas, band, b)] if e.drawable and e.hi is not None]
        assert his
        for a in ax[:2]:
            assert a["ylim"][0] == 0.0 and a["ylim"][1] >= max(his + [1.0])


def test_numbers_are_recorded(drawn):
    keys = {i.key for i in drawn["nb"].items}
    for sp in SPECIES:
        for k in (f"f8.enrichment.{sp}.energy.abs_shap.middle.40", f"f8.enrichment.{sp}.angle.grad.end.40",
                  f"f8.depth.{sp}.40", f"f8.example.{sp}.energy.middle", f"f8.example.{sp}.angle.end",
                  f"f8_truth_xz_{sp}.outside", f"f8_attention_yz_{sp}.angle.outside",
                  f"f8.enrichment.{sp}.hw1.energy.abs_shap.end.pooled",
                  f"f8.enrichment.{sp}.epic7.segmentation.grad.middle.pooled"):
            assert k in keys, k
    item = next(i for i in drawn["nb"].items if i.key == "f8.enrichment.proton.energy.abs_shap.middle.40")
    assert item.value is not None and item.lo <= item.value <= item.hi and item.n >= 20


def test_the_example_is_the_one_closest_to_the_mean_profile(drawn):
    A = drawn["sps"]["pion"].attention
    sh = fig_f8.choose_shower(A)
    prof = fig_f8.mean_profile(A, sh.bin)
    idx, layer, energy = A["ex_index"], A["ex_row_layer"].astype(int), A["ex_row_energy"].astype(float)
    dist = {}
    for i in np.flatnonzero(A["ex_bin"] == sh.bin):
        m = idx == i
        e = np.bincount(layer[m], weights=energy[m], minlength=prof.size)
        dist[int(i)] = np.abs(e / e.sum() - prof).sum()
    assert len(dist) >= 2
    assert sh.index == min(dist, key=dist.get)
    assert sh.distance == pytest.approx(min(dist.values()))
    assert sh.bin == fig_f8.bin_of(A, fig_f8.DEFAULT_BIN_GEV)


def test_bands_follow_the_energy_midpoints():
    e = np.array([0, 0, 1, 2, 4, 2, 1, 0, 0], dtype=float)
    front = np.arange(9) * 20.5
    bands = fig_f8.bands_of(e, front, 20.5)
    assert bands["front"].layers.tolist() == [2, 3]        # the empty layers before the shower are left out
    assert bands["middle"].layers.tolist() == [4]
    assert bands["end"].layers.tolist() == [5, 6]          # and those after it
    assert [bands[b].energy_share for b in ("front", "middle", "end")] == pytest.approx([0.3, 0.4, 0.3])
    assert (bands["middle"].z_lo, bands["middle"].z_hi) == pytest.approx((82.0, 102.5))
    assert (bands["end"].z_lo, bands["end"].z_hi) == pytest.approx((102.5, 143.5))


def test_the_window_is_calosrvs(rng=np.random.default_rng(7)):
    from calosrv.query import event_inspector as ei
    for _ in range(50):
        v = rng.normal(rng.uniform(-1500, 1500), rng.uniform(5, 400), size=int(rng.integers(2, 400)))
        w = rng.exponential(1.0, size=v.size)
        halves, centres = ei._window_per_axis({"x": v}, w, (), {"x": 48.6})
        assert fig_f8.window(v, w, 48.6) == pytest.approx((centres["x"], halves["x"]))


def _shower(x, y, layer, energy) -> fig_f8.Shower:
    return fig_f8.Shower(index=0, bin=0, p=10.0, theta=0.1, event=1, origin=0, x=np.asarray(x, float),
                         y=np.asarray(y, float), energy=np.asarray(energy, float), layer=np.asarray(layer, int),
                         maps={}, n_layers=60, distance=0.0, n_candidates=1)


FRONT = np.arange(60) * 20.5 + 3.15


def test_a_short_narrow_shower_gets_a_short_z_axis_and_its_whole_window():
    rng = np.random.default_rng(3)
    n = 400
    sh = _shower(rng.normal(250, 30, n), rng.normal(-600, 30, n), rng.integers(0, 15, n), rng.exponential(1, n))
    z_end = fig_f8.z_extent(sh, FRONT, 20.5)
    last_back = FRONT[sh.layer.max()] + 20.5
    widest = max(fig_f8.rule_window(sh, a)[1] for a in "xy")
    assert z_end == math.ceil(max(last_back + 20.5, 2 * widest / fig_f8.MAX_MAP_RATIO) / 20 - 1e-9) * 20
    assert z_end < 1240
    for a in "xy":
        win = fig_f8.map_window(sh, a, z_end)
        assert not win.cut and (win.centre, win.half) == fig_f8.rule_window(sh, a)
        assert 2 * win.half <= fig_f8.MAX_MAP_RATIO * z_end + 1e-9


def test_a_wide_window_is_cut_about_the_median_and_said_so():
    rng = np.random.default_rng(5)
    n = 3000
    x = np.r_[rng.normal(900, 60, n), rng.uniform(200, 1700, 200)]
    sh = _shower(x, rng.normal(0, 60, x.size), rng.integers(0, 60, x.size), rng.exponential(1, x.size))
    z_end = fig_f8.z_extent(sh, FRONT, 20.5)
    assert z_end == 1240                       # the detector's depth: the Z axis cannot grow further
    win = fig_f8.map_window(sh, "x", z_end)
    assert win.cut and win.rule_half > win.half == 340.0
    assert win.centre == round(fig_f8.weighted_median(sh.x, sh.energy) / 20) * 20
    proj = fig_f8.project(sh, win, sh.energy)
    inside = np.abs(sh.x - win.centre) < win.half - 48.27 / 2
    assert proj.outside > 0 and proj.outside < 1 - sh.energy[inside].sum() / sh.energy.sum() + 1e-12


def test_the_splat_conserves_what_it_keeps():
    layer = np.array([0, 0, 3])
    t = np.array([0.0, 37.0, -12.5])
    v = np.array([1.0, 2.0, -3.0])
    img = fig_f8.splat(t, 48.27, layer, v, -200.0, 10.0, 40, 5)
    assert img.sum() == pytest.approx(v.sum()) and img[3].sum() == pytest.approx(-3.0)
    part = fig_f8.splat(np.array([0.0]), 48.0, np.array([0]), np.array([1.0]), -10.0, 10.0, 2, 1)
    assert part.sum() == pytest.approx(20.0 / 48.0)        # [−10, 10) of [−24, 24)
    assert part[0] == pytest.approx([0.5 * 20 / 48, 0.5 * 20 / 48])


def test_colours_floor_and_ends():
    peak = 2.0
    rgba = fig_f8.energy_rgba(np.array([peak, peak * 10 ** -2.2, peak * 1.0001e-3, peak * 0.9e-3, 0.0]), peak)
    assert rgba[0, :3] == pytest.approx(np.array(fig_f8.VIRIDIS_LIGHT_ANCHORS[-1]) / 255, abs=0.6 / 255)
    assert rgba[0, 3] == 1.0 and rgba[1, 3] == pytest.approx(1.0)
    assert 0 < rgba[2, 3] < 0.01 and rgba[3, 3] == 0 and rgba[4, 3] == 0
    s = fig_f8.signed_rgba(np.array([peak, -peak, 0.5e-3 * peak, -0.5e-3 * peak, 0.0]), peak)
    assert s[0, :3] == pytest.approx(np.array([96, 59, 145]) / 255)
    assert s[1, :3] == pytest.approx(np.array([127, 59, 8]) / 255)
    assert s[:2, 3].tolist() == [1.0, 1.0] and s[2:, 3].tolist() == [0.0, 0.0, 0.0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node missing")
def test_the_ramps_are_the_dashboards():
    """The light viridis table and the light PuOr arms equal calosrv's palette.js entry by entry."""
    palette = REPO / "calosrv" / "static" / "js" / "palette.js"
    js = (f"import {{ lookupTable }} from '{palette.as_posix()}';"
          "console.log(JSON.stringify([Array.from(lookupTable('viridis_light')), "
          "Array.from(lookupTable('puor_light'))]));")
    out = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
    viridis, puor = (np.asarray(t, dtype=float).reshape(256, 3) for t in json.loads(out.stdout))
    assert np.abs(fig_f8.VIRIDIS_LIGHT * 255 - viridis).max() <= 0.51
    i = np.arange(256)
    neg = fig_f8.arm_colour(fig_f8.ARM_NEG_LIGHT, (127 - i[:128]) / 127)
    pos = fig_f8.arm_colour(fig_f8.ARM_POS_LIGHT, (i[128:] - 128) / 127)
    assert np.abs(np.vstack([neg, pos]) * 255 - puor).max() <= 0.51


def _fake(a, e, n):
    """An attention dict of one bin, one band slot filled (middle), for the enrichment's arithmetic."""
    G = len(a)
    arr = lambda v: np.stack([np.zeros(G), np.asarray(v, float), np.zeros(G)], axis=1)[None]  # (1, G, 3)
    return {"g_a_band__energy__abs_shap__60": arr(a), "g_e_band_def__energy__abs_shap__60": arr(e),
            "g_a_n__energy__abs_shap__60": np.asarray(n, int)[None]}


def test_enrichment_is_the_ratio_of_the_means_with_its_jackknife():
    rng = np.random.default_rng(11)
    n = rng.integers(1, 5, 32)
    e = n * 0.5 + rng.normal(0, 0.05, 32)
    a = n * 0.3 + rng.normal(0, 0.05, 32)
    est = fig_f8.enrichment(_fake(a, e, n), "energy", "abs_shap", "middle", 0)
    assert est.value == pytest.approx(a.sum() / e.sum())
    loo = (a.sum() - a) / (e.sum() - e)
    se = math.sqrt(31 / 32 * ((loo - loo.mean()) ** 2).sum())
    assert est.se == pytest.approx(se) and est.lo < est.value < est.hi and est.n == n.sum()
    same = fig_f8.enrichment(_fake(e, e, n), "energy", "abs_shap", "middle", 0)
    assert (same.value, same.lo, same.hi) == pytest.approx((1.0, 1.0, 1.0))
    m = fig_f8.share_mean(_fake(a, e, n), "energy", "abs_shap", "middle", 0, "e")
    assert m.value == pytest.approx(e.sum() / n.sum())
    few = fig_f8.enrichment(_fake(a[:3], e[:3], [5, 5, 5]), "energy", "abs_shap", "middle", 0)
    assert few.value is not None and few.lo is None and not few.drawable     # N = 15 < 20: a value, no interval


def test_the_middle_band_holds_about_half_the_energy(drawn):
    A = drawn["sps"]["proton"].attention
    for b in range(A["g_n"].shape[0]):
        if A["g_n"][b].sum() >= 20:
            m = fig_f8.share_mean(A, "energy", "abs_shap", "middle", b, "e").value
            end = fig_f8.share_mean(A, "energy", "abs_shap", "end", b, "e").value
            assert 0.35 < m < 0.65 and 0.1 < end < 0.4


# ------------------------------------------------------------------------------------------- edge cases --

def _capture(monkeypatch) -> dict:
    """style.save replaced: each figure's texts, and how many lines and patches hold a coordinate that is not finite."""
    seen: dict[str, dict] = {}
    original = style.save

    def save(fig, out_dir, stem):
        fig.canvas.draw()
        texts = [t.get_text() for t in fig.texts]
        bad = 0
        for ax in fig.axes:
            texts += [ax.get_title(loc=loc) for loc in ("left", "center", "right")]
            bad += sum(not np.isfinite(np.asarray(ln.get_xydata(), float)).all() for ln in ax.lines)
            bad += sum(not np.isfinite(np.asarray(pt.get_verts(), float)).all() for pt in ax.patches)
        seen[stem] = {"texts": texts, "bad": bad}
        return original(fig, out_dir, stem)

    monkeypatch.setattr(style, "save", save)
    return seen


def _end_holding(sh: fig_f8.Shower, share: float) -> fig_f8.Shower:
    """The shower with its last populated layer holding ``share`` of the energy, its other layers unchanged."""
    last = sh.layer == sh.layer[sh.energy > 0].max()
    e = sh.energy.astype(np.float64)
    e[last] *= share / (1.0 - share) * e[~last].sum() / e[last].sum()
    return dataclasses.replace(sh, energy=e)


def test_an_empty_band_is_said_and_not_drawn(synth_aggregates, tmp_path, monkeypatch):
    seen = _capture(monkeypatch)
    sp = aggregates.load(synth_aggregates, "proton")
    sh = _end_holding(fig_f8.choose_shower(sp.attention), 0.6)     # its last layer's midpoint: 0.7, in the middle
    front, pitch = fig_f8._depth(sp.attention)
    bands = fig_f8.bands_of(sh.e_layer, front, pitch)
    assert bands["end"].layers.size == 0 and bands["middle"].layers.size > 0
    nb = numbers.Numbers()
    fig_f8.make_truth(sp, sh, "x", tmp_path, nb)
    fig_f8.make_attention(sp, sh, "x", tmp_path, nb)
    for stem in ("f8_truth_xz_proton", "f8_attention_xz_proton"):
        assert seen[stem]["bad"] == 0, stem
        assert any(t == "end: holds no whole layer" for t in seen[stem]["texts"])
        assert style.LAYOUT_REPORT[stem] == [], style.LAYOUT_REPORT[stem]
    item = next(i for i in nb.items if i.key == "f8.example.proton.angle.end")
    assert not item.available and item.value is None
    assert all(b.layers.size == 0 for b in fig_f8.bands_of(np.zeros(front.size), front, pitch).values())


def test_a_map_that_is_zero_everywhere_has_no_shares(synth_aggregates, tmp_path, monkeypatch):
    seen = _capture(monkeypatch)
    sp = aggregates.load(synth_aggregates, "proton")
    sh = fig_f8.choose_shower(sp.attention)
    shap, grad = f"energy_shapcam__{fig_f8.READOUT}", f"angle_gradcam__{fig_f8.READOUT}"
    one_signed = dataclasses.replace(sh, maps={**sh.maps, shap: -np.abs(sh.maps[shap]) - 1e-6})
    pos, neg, _ = fig_f8.attention_shares(one_signed, "energy")
    assert not pos.any() and neg.sum() == pytest.approx(100.0)
    zero = dataclasses.replace(sh, maps={**sh.maps, shap: np.zeros_like(sh.maps[shap]),
                                         grad: np.zeros_like(sh.maps[grad])})
    assert fig_f8.attention_shares(zero, "energy")[:2] == (None, None)
    assert fig_f8.attention_shares(zero, "angle")[2] is None
    nb = numbers.Numbers()
    fig_f8.make_attention(sp, zero, "x", tmp_path, nb)
    snap = seen["f8_attention_xz_proton"]
    assert snap["bad"] == 0 and style.LAYOUT_REPORT["f8_attention_xz_proton"] == []
    assert any("|φ| none (zero map)" in t for t in snap["texts"])
    assert any("Grad-CAM none (zero map)" in t for t in snap["texts"])
    for key in ("f8.example.proton.energy.middle", "f8_attention_xz_proton.energy.outside"):
        item = next(i for i in nb.items if i.key == key)
        assert not item.available and item.value is None, key
    angle = next(i for i in nb.items if i.key == "f8.example.proton.angle.end")
    assert angle.available and "none of its Grad-CAM" in angle.definition


def test_older_aggregates_are_refused_and_a_missing_example_is_said(synth_aggregates, tmp_path, monkeypatch):
    seen = _capture(monkeypatch)
    sp = aggregates.load(synth_aggregates, "pion")
    old = dataclasses.replace(sp, attention={k: v for k, v in sp.attention.items() if not k.startswith("g_a_band")})
    with pytest.raises(ValueError, match="lacks F8's arrays"):
        fig_f8.make(old, tmp_path, numbers.Numbers())
    bare = dataclasses.replace(sp, attention={k: v for k, v in sp.attention.items() if not k.startswith("ex_")})
    nb = numbers.Numbers()
    paths = fig_f8.make(bare, tmp_path, nb)
    assert {p.stem for p in paths} == {"f8_bands_pion"} and set(seen) == {"f8_bands_pion"}
    item = next(i for i in nb.items if i.key == "f8.example.pion")
    assert not item.available


def test_the_nearest_bin_with_an_example_stands_in(drawn):
    A = drawn["sps"]["proton"].attention
    b = fig_f8.bin_of(A, fig_f8.DEFAULT_BIN_GEV)
    have = sorted({int(v) for v in A["ex_bin"]})
    assert b in have and len(have) > 1
    sh = fig_f8.choose_shower({**A, "ex_bin": np.where(A["ex_bin"] == b, -1, A["ex_bin"])})
    assert sh.bin == min((x for x in have if x != b), key=lambda x: (abs(x - b), x))


def test_an_undefined_interval_is_counted_apart(drawn, tmp_path, monkeypatch):
    seen = _capture(monkeypatch)
    sp = drawn["sps"]["proton"]
    A = dict(sp.attention)
    b = next(b for b in range(A["g_n"].shape[0]) if A["g_n"][b].sum() >= 20)
    key, j = f"g_e_band_def__energy__abs_shap__{fig_f8.READOUT}", fig_f8.BAND_INDEX["middle"]
    e = A[key].copy()
    g0 = int(np.argmax(e[b, :, j]))
    keep = e[b, g0, j]
    e[b, :, j] = 0.0
    e[b, g0, j] = keep                         # one group of showers holds all of the band's energy in this bin
    A[key] = e
    est = fig_f8.enrichment(A, "energy", "abs_shap", "middle", b)
    assert est.value is not None and est.drawable and est.lo is None
    fig_f8.make_bands(dataclasses.replace(sp, attention=A), tmp_path, numbers.Numbers())
    texts = seen["f8_bands_proton"]["texts"]
    assert any("1 value whose interval is undefined" in t for t in texts), texts
