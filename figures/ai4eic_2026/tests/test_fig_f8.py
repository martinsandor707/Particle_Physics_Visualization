"""F8: the Local-frame geometry, the splat, the windows, the encodings, the files and the numbers."""
import logging
import math
import shutil

import numpy as np
import pytest

pq = pytest.importorskip("pyarrow.parquet")
pa = pytest.importorskip("pyarrow")

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.transforms import Bbox  # noqa: E402

from ai4eic import aggregates, f8_local, f8_select, fig_f8, numbers, schema, style  # noqa: E402

SPECIES = ("proton", "pion", "electron")
#: The u–w view only (Martin, 2026-12-13: the transverse u–v view is left out).
SINGLE_STEMS = tuple(f"f8_{{}}_single_{net}{ev}_xz" for net in ("energy", "angle") for ev in ("", "_event"))


def _snapshot(fig) -> dict:
    """What a test checks of a figure, taken just before it is saved (and closed)."""
    fig.canvas.draw()
    W, H = fig.get_size_inches()
    axes = []
    for ax in fig.axes:
        if not ax.images:
            continue
        pos = ax.get_position()
        axes.append({"xlim": ax.get_xlim(), "ylim": ax.get_ylim(), "w_in": pos.width * W, "h_in": pos.height * H,
                     "lines": [(tuple(l.get_xdata()), tuple(l.get_ydata()), l.get_color()) for l in ax.lines]})
    return {"small": style.check_min_text(fig), "axes": axes, "size_in": (W, H)}


@pytest.fixture(scope="module")
def drawn(synth_aggregates, tmp_path_factory):
    """Every species' F8 drawn once, each figure's snapshot taken as it is saved."""
    out = tmp_path_factory.mktemp("f8")
    nb = numbers.Numbers()
    seen: dict[str, dict] = {}
    files = []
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


@pytest.fixture(scope="module")
def pion_single(synth_aggregates):
    sp = aggregates.load(synth_aggregates, "pion")
    sel = fig_f8.selection(sp)
    return fig_f8.single_context(sp, sel)


# ------------------------------------------------------------------------------------------- geometry --

@pytest.mark.parametrize("theta,phi", [(0.2, 0.0), (0.37, 2.5), (0.05, -1.9), (0.5, math.pi)])
def test_layer_planes_are_the_seam_lines_in_the_local_frame(theta, phi, rng=np.random.default_rng(3)):
    """A point of the plane z = z_P₀ + s lies on w = s/cos θ + u tan θ in the frame, whatever its x, y and φ."""
    p0 = np.array([-812.0, 433.0, 3662.4])
    m = f8_local.Motion(f8_local.rotation(theta, phi), p0)
    for s in (-10.25, 0.0, 92.25, 1219.75):
        pts = np.column_stack([rng.uniform(-3000, 3000, 50), rng.uniform(-3000, 3000, 50), np.full(50, p0[2] + s)])
        loc = m.apply(pts)
        assert loc[:, 2] == pytest.approx(f8_local.seam_w(s, theta, loc[:, 0]), abs=1e-7)


def test_the_frame_puts_the_direction_along_w():
    from calosrv.grid import frame as fr

    for theta, phi in ((0.3, 1.0), (0.1, -2.0)):
        d = f8_local.rotation(theta, phi) @ fr.unit_direction(theta, phi)
        assert d == pytest.approx([0.0, 0.0, 1.0], abs=1e-12)


def test_seams_sit_between_the_stored_layers_and_the_faces_half_a_pitch_out():
    lz = 3662.4 + 20.5 * np.arange(60)
    s = f8_local.seam_depths(lz, fig_f8.readout_edges("hw1"), lz[0])
    assert s.size == 12
    assert s[0] == pytest.approx(2.5 * 20.5) and s[-1] == pytest.approx(51.5 * 20.5)
    assert f8_local.seam_depths(lz, fig_f8.readout_edges("epic7"), lz[0]).size == 6
    assert f8_local.faces(lz, lz[0]) == pytest.approx((-10.25, 59 * 20.5 + 10.25))


def test_seam_spread_is_the_largest_offset_over_the_window():
    s = np.array([100.0, 1000.0])
    lo, hi, c = math.radians(20.5), math.radians(21.5), math.radians(21.0)
    got = f8_local.seam_spread(s, lo, hi, c, 400.0)
    u = np.linspace(-400, 400, 801)
    want = max(np.abs(f8_local.seam_w(x, t, u) - f8_local.seam_w(x, c, u)).max() for x in s for t in (lo, hi))
    assert got == pytest.approx(want)


# ---------------------------------------------------------------------------------------------- splat --

def _grid(lo, hi, axes=(0, 2)):
    e = np.arange(lo, hi + 10.0, 20.0)
    return f8_local.Grid(axes, (e, e.copy()))


def test_splat_conserves_every_weight_and_counts_what_falls_outside(rng=np.random.default_rng(5)):
    n = 400
    xyz = np.column_stack([rng.normal(0, 60, n), rng.normal(0, 60, n), 3662.4 + 20.5 * rng.integers(0, 60, n)])
    m = f8_local.Motion(f8_local.rotation(0.35, 0.7), np.array([0.0, 0.0, 3662.4]))
    w = {"e": rng.uniform(0.0, 1.0, n), "signed": rng.normal(0.0, 1.0, n)}
    big = f8_local.splat(xyz, m, w, _grid(-2000, 2000), chunk=97)
    for k in w:
        assert big.maps[k].sum() == pytest.approx(w[k].sum())
        assert big.outside[k] == pytest.approx(0.0, abs=1e-9)
    small = f8_local.splat(xyz, m, w, _grid(-100, 100))
    for k in w:
        assert small.maps[k].sum() + small.outside[k] == pytest.approx(w[k].sum())
    assert small.outside["e"] > 0


def test_splat_with_a_motion_per_hit_equals_one_motion_per_shower(rng=np.random.default_rng(9)):
    """Chunks of a per-hit motion take their own hits' rotations (a chunk smaller than a shower)."""
    xyz = np.column_stack([rng.normal(0, 40, 300), rng.normal(0, 40, 300), 3662.4 + 20.5 * rng.integers(0, 60, 300)])
    shower = np.repeat([0, 1, 2], 100)
    th, ph = np.array([0.2, 0.4, 0.3]), np.array([0.5, -1.0, 2.0])
    p0 = np.array([[10.0, -5.0, 3662.4], [-30.0, 20.0, 3662.4], [0.0, 0.0, 3662.4]])
    w = {"e": rng.uniform(0.1, 1.0, 300)}
    per_hit = f8_local.Motion(f8_local.rotation(th, ph)[shower], p0[shower])
    a = f8_local.splat(xyz, per_hit, w, _grid(-1500, 1500), chunk=37).maps["e"]
    b = sum(f8_local.splat(xyz[shower == s], f8_local.Motion(f8_local.rotation(th[s], ph[s]), p0[s]),
                           {"e": w["e"][shower == s]}, _grid(-1500, 1500)).maps["e"] for s in range(3))
    assert a == pytest.approx(b)


def test_crop_and_hold():
    acc = _grid(-200, 200)
    win = f8_local.Grid((0, 2), (np.arange(-60.0, 61.0, 20.0), np.arange(-60.0, 61.0, 20.0)))
    r0, r1 = acc.crop(win)
    assert (r0.start, r0.stop, r1.start, r1.stop) == (7, 13, 7, 13)
    strong = np.zeros(acc.shape, dtype=bool)
    strong[2, 15] = True                         # u in [-160, -140), w in [100, 120)
    held = fig_f8.hold(win, acc, strong, (True, False))
    assert (held.edges[0][0], held.edges[0][-1]) == (-160.0, 160.0)      # u kept symmetric
    assert (held.edges[1][0], held.edges[1][-1]) == (-60.0, 120.0)
    acc.crop(held)
    with pytest.raises(ValueError):
        acc.crop(f8_local.Grid((0, 2), (np.arange(-55.0, 6.0, 20.0), win.edges[1])))


def test_a_short_narrow_shower_ends_its_depth_window_where_both_readouts_channels_close(rng=np.random.default_rng(11)):
    """The electrons' case (README, Deviations): a full-depth u–w window would draw panels shorter than MIN_PANEL_H,
    so w ends one layer past where the channel holding the upper quantile has closed in both summed readouts."""
    lz = schema.Z_FIRST_MM + schema.LAYER_PITCH_MM * np.arange(schema.N_LAYERS)
    theta, n = math.radians(21.0), 4000
    local = np.column_stack([rng.normal(0.0, 15.0, n), rng.normal(0.0, 15.0, n), rng.uniform(0.0, 300.0, n)])
    weights = [np.ones(n)]
    full = fig_f8.window_grid(local, weights, "xz", theta, lz, lz[0], crop_depth=False)
    cut = fig_f8.window_grid(local, weights, "xz", theta, lz, lz[0])

    def span(g, a):
        return float(g.edges[a][-1] - g.edges[a][0])

    assert span(full, 0) / span(full, 1) < fig_f8.MIN_ASPECT          # the full depth is too long for the width
    c, pitch = math.cos(theta), float(lz[1] - lz[0])
    q_hi = fig_f8.union_quantiles(local[:, 2], weights, fig_f8.WINDOW_PROBS)[1]
    s_end = fig_f8.depth_end(q_hi * c, lz, lz[0])
    assert s_end < f8_local.faces(lz, lz[0])[1]
    seams = {r: f8_local.seam_depths(lz, fig_f8.readout_edges(r), lz[0]) for r in ("hw1", "epic7")}
    for r, s in seams.items():                                         # both channels holding q_hi have closed
        assert s[s >= q_hi * c][0] <= s_end + 1e-9, r
    assert any(np.isclose(s, s_end).any() for s in seams.values())     # and one of them closes exactly there
    assert cut.edges[1][-1] == f8_local.snap_out(0.0, max(q_hi, s_end / c) + pitch)[1]
    assert cut.edges[1][0] == full.edges[1][0] and cut.edges[1][-1] < full.edges[1][-1]


def test_a_cropped_depth_names_the_front_face_alone_and_says_where_the_back_face_is(pion_single, monkeypatch):
    def legend_labels(scene):
        fig = Figure()
        fig_f8._legend(fig, scene)
        return [t.get_text() for leg in fig.legends for t in leg.get_texts()]

    monkeypatch.setattr(fig_f8, "MIN_ASPECT", 10.0)                    # any window is then too long for its width
    sc = fig_f8.single_scene(pion_single, "energy", "xz")
    d = sc.info["depth"]
    assert d["cropped"] and d["window_end_w_mm"] < d["back_face_w_mm"] and not d["back_face_drawn"]
    note = fig_f8.colour_note(sc)
    assert note.startswith("Drawn until both readouts' channels close past 99%")
    assert f"the back face is at w = {d['back_face_w_mm']:.0f} mm" in note
    labels = legend_labels(sc)
    assert fig_f8.FACE_LABEL_FRONT in labels and fig_f8.FACE_LABEL not in labels
    d["back_face_drawn"] = True                  # a cut window the slanted back face still enters names both faces
    labels = legend_labels(sc)
    assert fig_f8.FACE_LABEL in labels and fig_f8.FACE_LABEL_FRONT not in labels
    monkeypatch.setattr(fig_f8, "MIN_ASPECT", 0.0)                     # never too long: the full depth
    sc = fig_f8.single_scene(pion_single, "energy", "xz")
    assert not sc.info["depth"]["cropped"] and sc.info["depth"]["window_end_w_mm"] >= sc.info["depth"]["back_face_w_mm"]
    assert sc.info["depth"]["back_face_drawn"]
    assert not fig_f8.colour_note(sc).startswith("Drawn until")
    labels = legend_labels(sc)
    assert fig_f8.FACE_LABEL in labels and fig_f8.FACE_LABEL_FRONT not in labels


def test_union_quantiles_take_the_widest_of_the_weights():
    v = np.arange(101, dtype=float)
    narrow = np.where(np.abs(v - 50) <= 5, 1.0, 0.0)
    wide = np.ones_like(v)
    assert fig_f8.union_quantiles(v, [narrow], (0.01, 0.99))[1] < 56
    lo, hi = fig_f8.union_quantiles(v, [narrow, wide, np.zeros_like(v)], (0.01, 0.99))
    assert lo < 2 and hi > 98
    with pytest.raises(ValueError):
        fig_f8.union_quantiles(v, [np.zeros_like(v)], (0.01, 0.99))


# ------------------------------------------------------------------------------------------ encodings --

def test_grad_cam_is_relative_to_the_peak_and_blank_below_the_floor():
    v = np.array([[1.0, 0.5, 0.0009, 0.0, -0.2]])
    data, left = fig_f8.relative(v, 1.0, "gradcam")
    assert data[0, :2].tolist() == [1.0, 0.5]
    assert data.mask[0, 2:].all()
    assert left == 2                                     # the bin below the floor and the negative one, not the zero


def test_shap_cam_takes_a_signed_log_of_its_peak():
    v = np.array([[2.0, -2.0, 0.02, -0.002, 0.0019, 0.0]])
    data, left = fig_f8.relative(v, 2.0, "shapcam")
    assert data[0, :4].tolist() == pytest.approx([1.0, -1.0, 1.0 / 3.0, 0.0], abs=1e-12)
    assert data.mask[0, 4:].all()
    assert left == 1


# ------------------------------------------------------------------------------------------ selection --

def test_selection_is_checked_against_the_extracted_events(synth_aggregates, tmp_path):
    root = tmp_path / "agg"
    shutil.copytree(synth_aggregates, root)
    sp = aggregates.load(root, "pion")
    fig_f8.selection(sp)
    t = pq.read_table(root / "pion" / "f8_events.parquet").to_pydict()
    pq.write_table(pa.table({"event_number": pa.array(t["event_number"][1:], pa.int32()),
                             "origin": pa.array(t["origin"][1:], pa.int8()),
                             "kind": pa.array(t["kind"][1:], pa.string())}), root / "pion" / "f8_events.parquet")
    with pytest.raises(ValueError, match="differs from the extracted events"):
        fig_f8.selection(sp)


def test_members_start_in_the_first_layer_and_share_its_z(pion_single):
    c = pion_single
    assert c.members.size >= 1
    assert (c.first[c.members] == 0).all()
    assert c.p0[c.members, 2] == pytest.approx(c.layer_z[0], abs=1e-3)
    assert c.info["n_members"] + c.info["dropped_first_layer_not_0"] == c.info["n_selected"]
    assert c.hits.key[c.pick] // 2 == c.info["pick"]["event"]


def test_p0_offsets_are_measured_from_the_true_entry_point(pion_single):
    c = pion_single
    sp = c.sp
    ex, ey = f8_select.entry_points(sp)
    k = int(c.hits.key[c.pick])
    slot = int(np.flatnonzero((np.asarray(sp.slots["event"]) == k // 2) & (np.arange(sp.n_slots) % 2 == k % 2))[0])
    want = math.hypot(c.p0[c.pick, 0] - ex[slot], c.p0[c.pick, 1] - ey[slot])
    assert c.p0_offset[c.pick] == pytest.approx(want)
    assert c.info["p0_offset_members"]["n"] == c.members.size


# ------------------------------------------------------------------------------------------- figures --

def test_files_text_and_layout(drawn):
    unavailable = {i.key for i in drawn["nb"].items if not i.available}
    for sp in SPECIES:
        for stem in (s.format(sp) for s in SINGLE_STEMS):
            for ext in ("pdf", "svg", "png"):
                assert f"{stem}.{ext}" in drawn["files"], stem
            assert style.LAYOUT_REPORT[stem] == [], (stem, style.LAYOUT_REPORT[stem])
            assert drawn["seen"][stem]["small"] == [], stem
            assert drawn["seen"][stem]["size_in"][1] <= fig_f8.FIG_H_MAX + 0.01
        pair = f"f8_{sp}_pair_xz"
        if f"{pair}.png" in drawn["files"]:
            assert style.LAYOUT_REPORT[pair] == []
        else:
            assert f"f8.{pair}.n" in unavailable, sp
    assert "f8_pion_pair_xz.png" in drawn["files"], "the synthetic pion pair no longer meets the pick rule"


def test_the_columns_are_the_summed_readouts_and_the_view_is_u_w():
    """Martin, 2026-12-13: the 60-layer network's column and the transverse view are left out."""
    assert fig_f8.READOUTS == ("hw1", "epic7") and fig_f8.NCOL == 2
    assert fig_f8.SEAMS_ON == {"hw1": ("hw1",), "epic7": ("epic7",)}
    assert set(fig_f8.COLUMN_TITLE) == set(fig_f8.READOUTS)
    lz = 3662.4 + 20.5 * np.arange(60)
    local = np.column_stack([np.linspace(-50, 50, 40), np.zeros(40), np.linspace(0, 600, 40)])
    with pytest.raises(ValueError, match="u–w view"):
        fig_f8.window_grid(local, [np.ones(40)], "xy", 0.2, lz, lz[0])
    with pytest.raises(ValueError, match="u–w view"):
        fig_f8._view_name("xy")


def test_a_long_legend_entry_breaks_after_its_colon_else_its_first_comma():
    """The legend's column at the panels' right holds about 34 characters a line (LEGEND_WRAP)."""
    assert fig_f8.legend_label(fig_f8.FACE_LABEL) == fig_f8.FACE_LABEL                  # 32 characters: one line
    assert fig_f8.legend_label(fig_f8.SEAM_LABEL["hw1"]) == "hw#1 channel boundary:\n13 channels, data-driven layout"
    assert fig_f8.legend_label(fig_f8.AXIS_LABEL_PAIR) == "each shower's true axis,\nfrom the front face"
    assert fig_f8.legend_label("x" * 40) == "x" * 40                                    # nowhere to break: whole


def test_a_column_title_on_two_lines_breaks_after_network():
    for r in fig_f8.READOUTS:
        one, two = fig_f8.column_title(r), fig_f8.column_title(r, two_lines=True)
        assert one == fig_f8.COLUMN_TITLE[r] and "\n" not in one
        assert two.startswith("network,\n") and two.count("\n") == 1 and two.replace("\n", " ") == one


def _bare_figure(aspect: float, size: tuple):
    """F8's two rows of NCOL 1:1 panels, titled as its columns, at a panel aspect (height / width), with no data."""
    fig, axes = style.new_figure(size, nrows=2, ncols=fig_f8.NCOL, sharex=True, sharey=True, squeeze=False)
    for ax in axes.flat:
        ax.set_xlim(0.0, 100.0)
        ax.set_ylim(0.0, 100.0 * aspect)
        ax.set_aspect("equal")
    for c, r in enumerate(fig_f8.READOUTS):
        axes[0, c].set_title(fig_f8.COLUMN_TITLE[r], fontsize=style.LABEL_PT)
    style.suptitle(fig, "title")
    return fig, axes


def _layout_with_a_memory(fig, axes, monkeypatch, start_h: float):
    """A layout whose column is wider after a short state than after a tall one (3.3956 against 3.3577 in, as the
    pion energy one-event figure measured), the slot growing 0.45 in per inch of figure height: between the two
    fits, at 5.69–5.77 in, the history decides. fit_figure's draws are skipped; its one measurement per round
    (``get_position`` of the first panel) is scripted, and the last state is returned."""
    state = {"short": True}

    def get_position(original=False):
        w, h = fig.get_size_inches()
        cw = 3.3956 if state["short"] else 3.3577
        ch = 0.45 * (h - 2.0)
        state["short"] = ch < cw * 0.5
        return Bbox.from_bounds(0.1, 0.1, cw / w, ch / h)

    fig.set_size_inches(fig_f8.FIG_W, start_h)
    monkeypatch.setattr(fig.canvas, "draw", lambda *a, **k: None)
    monkeypatch.setattr(axes[0, 0], "get_position", get_position)
    return state


def test_fit_figure_ends_on_a_height_measured_tall_enough(monkeypatch, caplog):
    """Antigravity's round-2 case: a height measured tall from a tall state and short from a short one. Arriving
    there from below once the bracket had closed, the loop used to stop on its short measurement (at 5.7308 in from
    4.931 in); it now drops that height from the bracket and ends where the panels fill their columns."""
    fig, axes = _bare_figure(0.5, (fig_f8.FIG_W, 4.931))
    try:
        state = _layout_with_a_memory(fig, axes, monkeypatch, 4.931)
        with caplog.at_level(logging.WARNING):
            fig_f8.fit_figure(fig, axes, 0.5, "title", "subtitle")
        assert not state["short"], fig.get_size_inches()
        assert fig.get_size_inches()[1] == pytest.approx(5.7361, abs=1e-3)
        assert not [r for r in caplog.records if "no fit" in r.getMessage()]
    finally:
        plt.close(fig)


def test_fit_figure_says_when_it_runs_out_of_rounds(monkeypatch, caplog):
    fig, axes = _bare_figure(0.5, (fig_f8.FIG_W, 4.931))
    try:
        _layout_with_a_memory(fig, axes, monkeypatch, 4.931)
        with caplog.at_level(logging.WARNING):
            fig_f8.fit_figure(fig, axes, 0.5, "title", "subtitle", iterations=3)
        assert [r for r in caplog.records if "no fit within 3 iterations" in r.getMessage()]
    finally:
        plt.close(fig)


def test_fit_figure_keeps_tall_panels_beside_the_room_and_the_legend():
    """Panels twenty times taller than wide would shrink the figure to almost nothing: it stops at MIN_FIG_W, which
    still holds the room and the legend's column, the panels letterboxed in their columns and their titles, wider
    than the panels, on two lines."""
    assert fig_f8.MIN_FIG_W > fig_f8.ROOM_W + fig_f8.LEGEND_W
    fig, axes = _bare_figure(20.0, (fig_f8.FIG_W, 4.0))
    try:
        before = [_title(ax) for ax in axes[0, :]]
        fig_f8.fit_figure(fig, axes, 20.0, "title", "subtitle")
        w, h = fig.get_size_inches()
        assert w == pytest.approx(fig_f8.MIN_FIG_W) and h == pytest.approx(fig_f8.FIG_H_MAX)
        assert before == [fig_f8.COLUMN_TITLE[r] for r in fig_f8.READOUTS]
        assert [_title(ax) for ax in axes[0, :]] == [fig_f8.column_title(r, two_lines=True) for r in fig_f8.READOUTS]
    finally:
        plt.close(fig)


def _title(ax) -> str:
    """An axes' title wherever it is set: the deck's style sets it at the left (``axes.titlelocation``)."""
    return "".join(ax.get_title(loc=loc) for loc in ("left", "center", "right"))


def test_panels_are_isometric(drawn):
    assert not any("_xy" in name for name in drawn["files"])
    for stem, snap in drawn["seen"].items():
        assert len(snap["axes"]) == 2 * fig_f8.NCOL, stem
        for m in snap["axes"]:
            per_in_x = (m["xlim"][1] - m["xlim"][0]) / m["w_in"]
            per_in_y = (m["ylim"][1] - m["ylim"][0]) / m["h_in"]
            assert per_in_y == pytest.approx(per_in_x, rel=5e-3), stem


def test_each_column_draws_its_readouts_boundaries(drawn):
    hw1, epic7 = (style.READOUT_STYLE[r].colour for r in ("hw1", "epic7"))
    for stem, snap in drawn["seen"].items():
        for i, m in enumerate(snap["axes"]):
            colours = [c for _, _, c in m["lines"]]
            readout = fig_f8.READOUTS[i % fig_f8.NCOL]
            assert colours.count(hw1) == (12 if readout == "hw1" else 0), (stem, i)
            assert colours.count(epic7) == (6 if readout == "epic7" else 0), (stem, i)
            assert colours.count(style.INK) >= 2, (stem, i)   # the faces (and a pair's axes)


def test_the_window_holds_every_strong_bin(pion_single):
    for net in fig_f8.SINGLE_NETWORKS:
        for event in (False, True):
            sc = fig_f8.single_scene(pion_single, net, "xz", event=event)
            for b in sc.beyond.values():
                assert b["max_rel"] < fig_f8.HOLD_REL
            assert 0.0 <= sc.energy_outside < 0.2
            assert sc.grid.edges[1][0] <= f8_local.faces(sc.layer_z, sc.z_ref)[0] / math.cos(sc.theta)
            u = sc.grid.edges[0]
            assert u[0] == -u[-1]


def test_the_pair_axes_pass_through_the_true_centroids_from_the_front_face(synth_aggregates):
    sp = aggregates.load(synth_aggregates, "pion")
    ctx = fig_f8.pair_context(sp, fig_f8.selection(sp))
    sc = fig_f8.pair_scene(ctx)
    m = f8_local.frame_of_shower(ctx.hits, ctx.p0, ctx.frame)
    assert [name for name, _, _ in sc.axes_lines] == [ctx.info["frame_shower"], ctx.info["partner_shower"]]
    s_front = f8_local.faces(ctx.layer_z, sc.z_ref)[0]
    for (name, (u, w), (du, dw)), s in zip(sc.axes_lines, (ctx.frame, ctx.partner)):
        c = m.apply(ctx.centroid[s][None, :])[0]
        t = (c[2] - w) / dw
        assert u + t * du == pytest.approx(c[0], abs=1e-6), name           # through the true centroid
        assert w == pytest.approx(f8_local.seam_w(s_front, sc.theta, u), abs=1e-6), name   # on the front face


def test_without_a_pair_the_single_figures_are_drawn_and_the_pair_is_said_unavailable(synth_aggregates, tmp_path,
                                                                                         monkeypatch):
    def no_pair(*_a, **_k):
        raise fig_f8.NoPair("pion: no pair here")

    monkeypatch.setattr(fig_f8, "pair_context", no_pair)
    monkeypatch.setattr(fig_f8, "SINGLE_NETWORKS", ("energy",))
    nb = numbers.Numbers()
    files = {p.name for p in fig_f8.make(aggregates.load(synth_aggregates, "pion"), tmp_path, nb)}
    assert {f"f8_pion_single_energy{ev}_xz.pdf" for ev in ("", "_event")} <= files
    assert not any("pair" in f or "_xy" in f for f in files)
    item = next(i for i in nb.items if i.key == "f8.f8_pion_pair_xz.n")
    assert not item.available and item.note == "pion: no pair here"
    assert next(i for i in nb.items if i.key == "f8.pion.selection").extra["pair"] is None


def test_numbers_are_recorded(drawn):
    keys = {i.key for i in drawn["nb"].items}
    for sp in SPECIES:
        stem = f"f8_{sp}_single_energy_xz"
        for k in (f"f8.{stem}.n", f"f8.{stem}.peak.gradcam", f"f8.{stem}.beyond.shapcam.hw1",
                  f"f8.{stem}.not_drawn.gradcam.epic7", f"f8.{stem}.energy_outside", f"f8.{stem}.comb",
                  f"f8.{sp}.selection"):
            assert k in keys, k
    sel = next(i for i in drawn["nb"].items if i.key == "f8.pion.selection")
    assert sel.extra["singles"]["n_members"] == sel.value
    comb = next(i for i in drawn["nb"].items if i.key == "f8.f8_pion_single_energy_xz.comb")
    assert set(comb.extra["comb"]) == {"along_u", "along_w"}
