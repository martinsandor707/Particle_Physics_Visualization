"""Tests of ai4eic/style.py, colour.py and numbers.py: the deck's colours measured, type sizes, output files."""

from __future__ import annotations

import json

import numpy as np
import pytest

pytest.importorskip("matplotlib")

from ai4eic import colour, numbers, stats, style  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402


def test_de2000_matches_the_published_reference_pairs():
    # Sharma, Wu & Dalal (2005), pairs 1, 7 and 17 of their test data.
    pairs = [((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
             ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
             ((50.0, 2.5, 0.0), (73.0, 25.0, -18.0), 27.1492)]
    for lab1, lab2, want in pairs:
        assert colour.de2000(lab1, lab2) == pytest.approx(want, abs=1e-4)


def test_every_series_clears_three_to_one_on_the_figure_face():
    for c in style.figure_colours():
        assert colour.contrast(c, style.FACE) >= 3.0, c
        assert colour.contrast(c, "#ffffff") >= 3.0, c


def test_the_colours_sharing_a_figure_stay_apart_in_three_visions():
    """Measured 2026-12-12 (CIEDE2000, Machado 2009): the closest pair is the two no-ML greys, the sampling-fraction sum
    against Tamás's calibrated sum (14.2, normal vision), told apart by a filled against an open marker; then Tamás's
    sum against ePIC 7 under deuteranopia (14.6) and hw#1 against ePIC 7 under protanopia (18.8), also told apart by
    marker. Ink, the literature curves' colour, is at least 14.8 from every series (the sampling-fraction sum's dark
    grey; dotted against its dashed fit)."""
    worst, (a, b, vision) = colour.worst_pair(style.figure_colours())
    assert worst == pytest.approx(14.2, abs=0.1)
    assert {a, b} == {style.SF_STYLE.colour, style.SUM_STYLE.colour} and vision == "normal"
    no_sf = [c for c in style.figure_colours() if c != style.SF_STYLE.colour]
    w1, (a1, b1, v1) = colour.worst_pair(no_sf)
    assert w1 == pytest.approx(14.6, abs=0.1)
    assert {a1, b1} == {style.SUM_STYLE.colour, style.READOUT_STYLE["epic7"].colour} and v1 == "deuteranopia"
    ro = [s.colour for s in style.READOUT_STYLE.values()]
    w2, (a2, b2, v2) = colour.worst_pair(ro)
    assert w2 == pytest.approx(18.8, abs=0.1) and {a2, b2} == {"#d95f02", "#1b9e77"} and v2 == "protanopia"
    series = ro + [style.SUM_STYLE.colour, style.SF_STYLE.colour]
    ink = min(colour.distance(style.INK, c, v) for c in series for v in colour.CVD)
    assert ink == pytest.approx(14.86, abs=0.05)
    assert min(colour.distance(style.INK, c, v) for c in ro + [style.SUM_STYLE.colour] for v in colour.CVD) >= 28.7


def test_markers_and_dashes_tell_the_series_apart_without_colour():
    markers = [s.marker for s in style.READOUT_STYLE.values()]
    assert len(set(markers)) == 3 and None not in markers
    assert style.SF_STYLE.linestyle == "--" and style.LITERATURE_STYLE.linestyle == ":"
    assert style.SUM_STYLE.linestyle == "none" and style.SUM_STYLE.marker == "o"
    assert style.LW_STYLE.marker not in markers + [style.SF_STYLE.marker]


def test_no_text_below_eleven_points_and_the_check_catches_one():
    fig, ax = style.new_figure(style.HALF)
    ax.plot([5, 80], [1, 2], **style.READOUT_STYLE["60"].line_kw())
    ax.set_xlabel("p [GeV/c]")
    ax.set_ylabel("σ/E (%)")
    ax.set_title("a title")
    style.legend_below(fig, *ax.get_legend_handles_labels())
    style.draw_literature(ax, style.LITERATURE["pi"], 5, 80)
    assert style.check_min_text(fig) == []
    ax.text(0.5, 0.5, "tiny", fontsize=8)
    assert style.check_min_text(fig) == ["'tiny' at 8 pt"]


def test_save_writes_three_stable_files(tmp_path):
    def draw():
        fig, ax = style.new_figure(style.HALF)
        ax.plot([5, 80], [-1, 2])
        return fig
    a = style.save(draw(), tmp_path / "a", "fig")
    b = style.save(draw(), tmp_path / "b", "fig")
    assert [p.suffix for p in a] == [".pdf", ".svg", ".png"]
    for pa, pb in zip(a, b):
        assert pa.read_bytes() == pb.read_bytes(), pa.name
    import matplotlib.image as mpimg
    h, w = mpimg.imread(a[2]).shape[:2]
    assert (w, h) == (round(6.2 * 300), round(4.6 * 300))


def test_layout_check_finds_overlaps_and_clipped_text_and_save_reports_them(tmp_path):
    fig, ax = style.new_figure(style.HALF)
    ax.plot([5, 80], [1, 2])
    ax.set_xlabel("p [GeV/c]")
    ax.set_ylabel("σ/E (%)")
    assert style.layout_problems(fig) == []
    ax.text(0.5, 0.5, "first label", transform=ax.transAxes)
    ax.text(0.5, 0.5, "second label", transform=ax.transAxes)
    fig.text(1.02, 0.5, "beyond the edge")   # a figure text: constrained layout never moves one
    found = style.layout_problems(fig)
    assert any("'first label' overlaps text 'second label'" in m for m in found)
    assert any("figure text 'beyond the edge' leaves the canvas" in m for m in found)
    style.save(fig, tmp_path, "crowded")
    report = style.LAYOUT_REPORT["crowded"]
    # save checks the layouts the files have, a PDF's and an SVG's at 72 dpi and the PNG's at 300.
    assert sorted(m.rsplit(" (at ", 1)[0] for m in report) == sorted(found)
    assert all(m.endswith(" (at 72 and 300 dpi)") for m in report)


def test_layout_check_ignores_tick_labels_matplotlib_does_not_draw():
    """Locators may place ticks beyond the view limits; their label objects exist but are never drawn."""
    fig, (top, bot) = style.new_figure(style.HALF, nrows=2, sharex=True)
    for ax in (top, bot):
        ax.plot([0, 80], [0, 1])
        ax.set_xlim(0, 80)
        ax.set_ylim(0, 1)
    bot.set_xlabel("p [GeV/c]")
    assert style.layout_problems(fig) == []


def test_layout_check_ignores_undrawn_ticks_on_a_log_axis():
    """A log axis up to 10¹⁰ keeps a 10⁻² label object below its view; it is not drawn, so a legend under the axes
    never overlaps it (the check once took a tolerance relative to the largest value, 10, and counted it)."""
    fig, ax = style.new_figure(style.FULL)
    ax.step(np.linspace(0.3, 1.0, 50), np.logspace(0, 9.5, 50))
    ax.set_yscale("log")
    ax.set_ylim(0.6, 1.0e10)
    ax.set_xlabel("η of the partition")
    style.legend_below(fig, [Line2D([], [], color=style.INK)], ["partitions per η bin (1,024 equal bins in O)"])
    texts = [t.get_text() for t, kind in style._drawn_texts(fig) if kind == "tick"]
    assert not any("10^{-2}" in t for t in texts)
    assert style.layout_problems(fig) == []


def test_subtitle_sits_under_the_title_without_a_second_reservation():
    """The subtitle is placed in the room it reserves: under the title, above the panel titles, and the gap between
    it and the panels is small (the title's own reservation is counted once)."""
    fig, axes = style.new_figure(style.FULL, ncols=3)
    for ax in axes:
        ax.plot([0, 1], [0, 1])
        ax.set_title("Two pions, D ≥ 500 mm")
    style.suptitle(fig, "Pion energy resolution with a second particle in the detector")
    sub = style.subtitle(fig, "Segmented visible-energy sum, single-pion calibration")
    assert style.layout_problems(fig) == []
    r = fig.canvas.get_renderer()
    sup, sb = fig._suptitle.get_window_extent(r), sub.get_window_extent(r)
    panel_top = max(ax.title.get_window_extent(r).y1 for ax in axes)
    assert sup.y0 >= sb.y1 - 1.0 and sb.y0 > panel_top
    assert sb.y0 - panel_top < 2.5 * sb.height


def test_a_multi_line_subtitle_keeps_one_line_gaps():
    """The gaps above and below the subtitle scale with one line, so three lines sit as close to the title and to the
    panels as one line does."""
    gaps = []
    for text in ("One line.", "First line.\nSecond line.\nThird line."):
        fig, axes = style.new_figure(style.FULL, ncols=3)
        for ax in axes:
            ax.plot([0, 1], [0, 1])
            ax.set_title("a panel")
        style.suptitle(fig, "A title")
        sub = style.subtitle(fig, text)
        assert style.layout_problems(fig) == []
        r = fig.canvas.get_renderer()
        sup, sb = fig._suptitle.get_window_extent(r), sub.get_window_extent(r)
        panel_top = max(ax.title.get_window_extent(r).y1 for ax in axes)
        gaps.append((sup.y0 - sb.y1, sb.y0 - panel_top))
    assert gaps[1][0] == pytest.approx(gaps[0][0], abs=2.0)
    assert gaps[1][1] == pytest.approx(gaps[0][1], abs=3.0)


def test_freeze_ticks_fixes_every_automatic_locator_at_the_ticks_it_drew():
    """A linear and a log locator that follow the axis length become fixed at the ticks drawn; a locator already
    fixed is left alone, and the layout no longer moves between draws."""
    import matplotlib.ticker as mticker
    fig, (lin, log) = style.new_figure(style.HALF, nrows=2)
    lin.set_xlim(0, 80)
    lin.set_xticks([0, 40, 80])
    lin.set_ylim(0, 12)
    log.set_yscale("log")
    log.set_ylim(1, 1e6)
    fig.canvas.draw()
    before = [list(ax.get_xticks()) + list(ax.get_yticks()) for ax in fig.axes]
    replaced = style.freeze_ticks(fig)
    assert len(replaced) == 3                    # lin's y, log's x and y; lin's x was already fixed
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            assert isinstance(axis.get_major_locator(), mticker.FixedLocator)
    assert [list(ax.get_xticks()) + list(ax.get_yticks()) for ax in fig.axes] == before
    where = [ax.get_position().bounds for ax in fig.axes]
    fig.canvas.draw()
    assert [ax.get_position().bounds for ax in fig.axes] == where
    assert style.freeze_ticks(fig) == []
    style.thaw_ticks(replaced)
    assert [type(a.get_major_locator()) for a, _ in replaced] == [type(old) for _, old in replaced]
    lin.set_ylim(0, 1)                           # a thawed axis takes ticks of its own range again
    fig.canvas.draw()
    assert max(lin.get_yticks()) <= 1.0 + 1e-12


def test_save_checks_the_layout_at_each_resolution_and_restores_the_figure_dpi(tmp_path):
    """Each problem names the resolutions it was found at, save reports exactly those, and the figure keeps its dpi."""
    fig, ax = style.new_figure(style.HALF)
    ax.plot([0, 1], [0, 1])
    original = fig.dpi
    found = style.layout_problems_at(fig, (72, 300))
    assert found == [] and fig.dpi == original
    fig.text(0.999, 0.5, "x", ha="left")      # its box starts 0.1% inside the right edge
    found = style.layout_problems_at(fig, (72, 300))
    assert found == ["figure text 'x' leaves the canvas (at 72 and 300 dpi)"]
    assert fig.dpi == original
    style.save(fig, tmp_path, "edge")
    assert style.LAYOUT_REPORT["edge"] == found


def test_layout_check_sees_the_figure_title():
    fig, ax = style.new_figure(style.HALF)
    ax.plot([0, 1], [0, 1])
    style.suptitle(fig, "a title far too long for a half-width figure, so that it runs off the right edge of the canvas")
    assert any("figure title" in m and "leaves the canvas" in m for m in style.layout_problems(fig))


def test_helpers():
    assert style.num(-1.234, 1) == "−1.2" and style.num(None) == "–" and style.num(float("nan")) == "–"
    assert style.d_label(0, 20) == "D < 20 mm" and style.d_label(500, None) == "D ≥ 500 mm"
    assert style.d_label(20, 50) == "D 20–50 mm" and style.d_label(0, 100) == "D < 100 mm"
    assert style.d_label(0, None) == "any D" and style.d_label(0, float("inf")) == "any D"
    assert style.num(-0.04, 1) == "0.0" and style.num(-0.06, 1) == "−0.1" and style.num(-0.0) == "0.00"
    assert style.nice_top(0.37) == 0.4 and style.nice_top(11.0) == 12.0 and style.nice_top(0.0) == 1.0
    # a ratio panel always holds its y = 1 rule inside: 1.2 when nothing reaches above 1
    assert style.ratio_top(0.75) == 1.2 and style.ratio_top(1.0) == 1.2 and style.ratio_top(0.0) == 1.2
    assert style.ratio_top(1.36) == 1.5 and style.ratio_top(2.1) == 2.5
    assert style.dodge(0, 3) == -0.6 and style.dodge(1, 3) == 0.0 and style.dodge(2, 4) == pytest.approx(0.3)
    lit = style.LITERATURE["pi"]
    assert lit.sigma_over_e(np.array([1.0]))[0] == pytest.approx(np.hypot(0.272, 0.010))


def test_terms_table(tmp_path):
    paths = style.terms_table([["60 layers", "45.1 ± 1.2", "3.1 ± 0.4"], ["hw#1 (13 ch)", "48.0 ± 1.3", "0 (held)"]],
                              ["series", "a (%·√GeV)", "b (%)"], tmp_path, "f1_terms", title="a/√E ⊕ b")
    assert all(p.is_file() and p.stat().st_size > 0 for p in paths)
    assert style.LAYOUT_REPORT["f1_terms"] == []


def test_numbers_files(tmp_path):
    nb = numbers.Numbers()
    est = stats.Estimate(-0.0123, -0.02, -0.004, 0.004, 812, "cluster bootstrap over pairs, B = 1,000, seed 42")
    nb.add("15", "plus_x.pion.hw1", "+x% vs single π (hw#1)", est, unit="%", scale=100.0, n_pairs=406,
           definition="median over the 5–70 GeV/c bins of (ratio − 1)")
    nb.unavailable("11", "was_21", "was 21.4%", "the old 3-D network (issue #3); v3 holds no such output")
    pj, pm = nb.write(tmp_path)
    d = json.loads(pj.read_text())
    assert d["numbers"][0]["value"] == pytest.approx(-1.23) and d["numbers"][0]["lo"] == pytest.approx(-2.0)
    assert d["numbers"][1]["available"] is False
    md = pm.read_text()
    assert "−1.23%" in md and "(406 pairs)" in md and "not available" in md and "## Slide 15" in md


def test_counts_print_as_integers_and_a_withheld_interval_says_why(tmp_path):
    nb = numbers.Numbers()
    nb.add("6", "nd", "bins not drawn", 0, definition="bins with N < 20.")
    nb.add("6", "big", "slots", np.int64(12345), definition="slots.")
    nb.add("6", "frac", "a share", 0.5, unit="%", scale=100.0)
    gone = stats.Estimate(0.25, n=500, method="two-way bootstrap; no interval: 3.0% of the replicates undefined",
                          n_clusters=250)
    nb.add("6", "gone", "a value without an interval", gone)
    d = nb.as_dict()["numbers"]
    assert d[0]["value"] == 0 and isinstance(d[0]["value"], int) and d[1]["value"] == 12345
    assert d[2]["value"] == pytest.approx(50.0)
    md = nb.markdown()
    assert "| bins not drawn | 0 |" in md and "| slots | 12,345 |" in md and "| a share | 50.00% |" in md
    assert "No interval: 3.0% of the replicates undefined." in md


def test_a_curve_beside_an_undefined_sample_crosses_at_a_sample():
    x = np.arange(6, dtype=float)
    y = np.array([1.0, np.nan, 9.0, 9.0, 2.0, 1.0])
    info = style.curve_clipped(x, y, 5.0)
    assert all(np.isfinite(info["edge_x"]))
    assert info["edge_x"][0] == 2.0 and info["edge_x"][1] == pytest.approx(3 + 4 / 7)
