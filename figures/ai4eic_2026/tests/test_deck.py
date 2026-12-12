"""The deck builder: the draft's slides with this package's figures in place of the old ones.

Needs the Keynote draft at the repository root and a set of figures: the full run's by default
(data/dev/scratch_ai4eic/h200/{out_full3,full2,f2_full2}); AI4EIC_DECK_FIGURES, AI4EIC_DECK_AGG and AI4EIC_DECK_F2
name others. Skipped where any is absent, or PyMuPDF is: the draft is not in the repository, and the figures are
made by plot.py and render_dframe.py.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")
pytest.importorskip("fontTools")

from synth_helper import PACKAGE_ROOT  # noqa: E402

REPO = PACKAGE_ROOT.parents[1]
DRAFT = REPO / "CalorimeterAIDukeNovitzky_draft.pdf"
RUN = REPO / "data" / "dev" / "scratch_ai4eic" / "h200"
FIGURES = Path(os.environ.get("AI4EIC_DECK_FIGURES", RUN / "out_full3"))
AGG = Path(os.environ.get("AI4EIC_DECK_AGG", RUN / "full2"))
F2 = Path(os.environ.get("AI4EIC_DECK_F2", RUN / "f2_full2"))

pytestmark = [
    pytest.mark.skipif(not DRAFT.is_file(), reason="the Keynote draft is not at the repository root"),
    pytest.mark.skipif(not (FIGURES / "f8").is_dir() or not (AGG / "provenance.json").is_file()
                       or not (F2 / "proton").is_dir(),
                       reason="no figures to build the deck from (AI4EIC_DECK_FIGURES, AI4EIC_DECK_AGG, "
                              "AI4EIC_DECK_F2)"),
]

DECK_DIR = PACKAGE_ROOT / "deck"
if str(DECK_DIR) not in sys.path:
    sys.path.insert(0, str(DECK_DIR))

import build_deck as bd  # noqa: E402
import pdfstream  # noqa: E402

N_PAGES = 32
#: New-deck positions of the slides that show one of this package's figures.
FIGURE_PAGES = {6, 10, 11, 12, 13, 14, 16, 17, 18, 19, 20, 21, 22, 27, 28, 29, 30, 31, 32}
#: New-deck position -> draft page, for the slides taken from the draft.
FROM_DRAFT = {**{n: n for n in range(1, 10)}, 15: 10, 16: 11, 17: 12, 18: 13, 19: 14,
              22: 15, 23: 16, 24: 17, 25: 18, 26: 19}
#: The new slides of F8, by position.
F8_PAGES = {11: "f8/f8_pion_single_energy_xz.pdf", 12: "f8/f8_pion_single_energy_xy.pdf",
            13: "f8/f8_pion_single_angle_xz.pdf", 14: "f8/f8_pion_single_angle_xy.pdf",
            21: "f8/f8_pion_pair_xz.pdf", 31: "f8/f8_pion_single_energy_event_xz.pdf",
            32: "f8/f8_pion_single_angle_event_xz.pdf"}
NOTE_6 = "Above: all showers, contained and leaking"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _provenance(folder: Path, synthetic: bool) -> Path:
    """A copy of the run's provenance whose tables all say ``synthetic``."""
    record = json.loads((AGG / "provenance.json").read_text())
    for species in record["species"].values():
        for table in species["tables"].values():
            table["synthetic"] = synthetic
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "provenance.json").write_text(json.dumps(record))
    return folder


@pytest.fixture(scope="module")
def synthetic_deck(tmp_path_factory):
    """The deck built once from the figures with synthetic provenance, and its check."""
    root = tmp_path_factory.mktemp("deck_synthetic")
    before = _sha(DRAFT)
    result = bd.build(DRAFT, FIGURES, F2, _provenance(root / "agg", True), root / "deck.pdf")
    ok, rows = bd.check(DRAFT, result)
    assert _sha(DRAFT) == before, "the build wrote to the draft"
    return result, ok, rows


@pytest.fixture(scope="module")
def real_deck(tmp_path_factory):
    """The same deck with provenance that names no synthetic table."""
    root = tmp_path_factory.mktemp("deck_real")
    result = bd.build(DRAFT, FIGURES, F2, _provenance(root / "agg", False), root / "deck.pdf")
    ok, rows = bd.check(DRAFT, result)
    return result, ok, rows


# ------------------------------------------------------------------------------------------------ the plan --

def test_plan_is_the_slide_plan():
    assert len(bd.PLAN) == N_PAGES
    drafts = [e["draft"] for e in bd.PLAN if "draft" in e]
    assert drafts == list(range(1, 20)), "every draft page is kept, in order"
    assert {i + 1: e["draft"] for i, e in enumerate(bd.PLAN) if "draft" in e} == FROM_DRAFT
    assert {i + 1 for i, e in enumerate(bd.PLAN) if e.get("figures")} == FIGURE_PAGES
    new = {i + 1: e["new"] for i, e in enumerate(bd.PLAN) if "new" in e}
    assert new[10] == "Energy, position and angle against particle energy"
    assert new[20] == "Which layers matter for two nearby showers"
    assert sorted(new) == [10, 11, 12, 13, 14, 20, 21, *range(27, 33)]
    assert all(new[n].startswith("Backup: ") for n in range(27, 33))
    f8 = {i + 1: f["file"] for i, e in enumerate(bd.PLAN) for f in e.get("figures", []) if f["file"].startswith("f8/")}
    assert f8 == F8_PAGES
    assert [n["text"] for e in bd.PLAN for n in e.get("notes", [])] == [NOTE_6] and bd.PLAN[5].get("notes")


def test_new_text_is_plain_english_with_no_ascii_minus():
    texts = ([e["new"] for e in bd.PLAN if "new" in e] + [bd.SYNTHETIC_LABEL]
             + [n["text"] for e in bd.PLAN for n in e.get("notes", [])])
    for text in texts:
        assert "-" not in text, f"{text!r}: a minus is U+2212 and a dash is a dash, never the ASCII hyphen"
        assert all(ord(c) < 128 or c in "—−" for c in text)


def test_f2_slide_uses_the_screenshots_not_the_exports():
    files = [f["file"] for e in bd.PLAN for f in e.get("figures", []) if f.get("root") == "f2"]
    assert files == [f"proton/f2_proton_{view}.png" for view in ("far_xy", "far_xz", "close_xy", "close_xz")]
    assert not any("_export" in f["file"] for e in bd.PLAN for f in e.get("figures", []))


def test_label_rule():
    assert bd.LABEL_SIZE >= 22.0
    assert bd.contrast_on_white(bd.LABEL_COLOUR) >= 4.5
    assert bd.contrast_on_white(bd.NOTE_COLOUR) >= 4.5
    assert "Synthetic preview data" in bd.SYNTHETIC_LABEL and "not a result" in bd.SYNTHETIC_LABEL


def test_fit_keeps_the_aspect_ratio_inside_the_box():
    box = (100.0, 200.0, 900.0, 500.0)
    for aspect in (0.5, 1.5, 4.0):
        for anchor in ("c", "n", "s", "w", "e"):
            x0, y0, x1, y1 = bd.fit(box, aspect, anchor)
            assert (x1 - x0) / (y1 - y0) == pytest.approx(aspect)
            assert x0 >= box[0] - 1e-9 and y0 >= box[1] - 1e-9 and x1 <= box[2] + 1e-9 and y1 <= box[3] + 1e-9
            assert x1 - x0 == pytest.approx(box[2] - box[0]) or y1 - y0 == pytest.approx(box[3] - box[1])


def test_a_stroke_along_its_clip_edge_counts_as_seen():
    """The draft's old vector figure draws each axis spine on its panel's clip edge: a clip rule that called such
    a line hidden left the spines on the slide beside the new figure."""
    stream = b"q 10 10 100 50 re W n 0 0 1 RG 110 10 m 110 60 l S 300 10 m 300 60 l S Q"
    parsed = pdfstream.parse(stream, 100.0)
    spine, outside = [p for p in parsed.paints if p.op == b"S"]
    assert spine.visible is not None and pdfstream.inside(spine.visible, (0.0, 0.0, 120.0, 100.0))
    assert outside.visible is None


# ----------------------------------------------------------------------------------------------- the build --

def test_page_count_and_size(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(result.out) as deck:
        assert deck.page_count == N_PAGES
        assert all(tuple(page.rect)[2:] == bd.PAGE_SIZE for page in deck)


def test_every_page_prints_its_own_number(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(result.out) as deck:
        for position, page in enumerate(deck, start=1):
            assert bd.printed_numbers(page) == [str(position)], f"page {position}"


def test_fidelity_to_the_draft(synthetic_deck):
    """Outside the replaced rectangles a rebuilt slide is its draft page pixel for pixel, and inside them nothing
    of an old figure is left beside the new one."""
    result, ok, rows = synthetic_deck
    assert ok, [(r["page"], r["problems"]) for r in rows if not r["ok"]]
    by_page = {r["page"]: r for r in rows}
    for position, draft_page in FROM_DRAFT.items():
        row = by_page[position]
        assert row["source"] == f"draft {draft_page}"
        assert row["max_diff"] == 0 and row["n_diff"] == 0 and row["n_remnant"] == 0, row
    untouched = [by_page[n]["masked_share"] for n in range(1, 10) if n != 6]
    assert untouched == [0.0] * 8, "pages 1 to 5 and 7 to 9 keep their figures and their numbers"
    # A slide that only changes its number masks the number alone.
    assert all(by_page[n]["masked_share"] < 0.005 for n in (15, 23, 24, 25, 26))


def test_untouched_pages_keep_their_content_streams(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(DRAFT) as draft, pymupdf.open(result.out) as deck:
        for n in (1, 2, 3, 4, 5, 7, 8, 9):
            assert deck[n - 1].read_contents() == draft[n - 1].read_contents(), f"page {n}"


def test_old_figure_text_is_gone_and_slide_text_is_kept(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(DRAFT) as draft, pymupdf.open(result.out) as deck:
        assert any(page.search_for("Moriczka") for page in draft), "the draft no longer holds the word"
        assert not any(page.search_for("Moriczka") for page in deck)
        kept = {16: ["4.3%", "34%", "share a tower"], 17: ["0-20mm", "20-50mm", "500-1000mm", "Closer shower",
                                                           "Better resolution"],
                22: ["By applying a more data-driven summing"]}
        for position, texts in kept.items():
            words = " ".join(deck[position - 1].get_text().split())
            before = " ".join(draft[FROM_DRAFT[position] - 1].get_text().split())
            for text in texts:
                assert text in before, f"the draft's page {FROM_DRAFT[position]} no longer reads {text!r}"
                assert text in words, f"page {position} lost {text!r}"


def test_new_slides_carry_title_logo_and_figure(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(result.out) as deck:
        for report in result.pages:
            if report.draft_page is not None:
                continue
            page = deck[report.number - 1]
            assert report.title in " ".join(page.get_text().split())
            assert any(pdfstream.inside(tuple(i["bbox"]), (0, bd.PAGE_SIZE[1] - 120, 420, bd.PAGE_SIZE[1]))
                       for i in page.get_image_info()), f"page {report.number} has no logo"
            assert report.figures, f"page {report.number} shows no figure"


def test_the_note_on_slide_6_is_a_caption_under_tamas_table(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(result.out) as deck:
        page = deck[5]
        spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines", []) for s in line["spans"]
                 if s["text"].strip() == NOTE_6]
        assert len(spans) == 1 and spans[0]["size"] >= 22.0
        assert bd.contrast_on_white("#{:06X}".format(spans[0]["color"])) >= 4.5
        caption = page.search_for("Locked test set")
        assert caption and spans[0]["bbox"][1] >= caption[0].y1 - 1.0        # under the draft's own caption
        report = result.pages[5]
        assert not any(bd.overlap(tuple(spans[0]["bbox"]), rect) > 1.0 for _n, rect in report.figures)


def test_figures_stay_on_the_page_and_keep_their_aspect(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    for report in result.pages:
        for name, (x0, y0, x1, y1) in report.figures:
            assert 0 <= x0 < x1 <= bd.PAGE_SIZE[0] and 0 <= y0 < y1 <= bd.PAGE_SIZE[1], (report.number, name)
            path = (F2 / name) if name.startswith("proton/") else FIGURES / name
            figure = bd.Figure(path, [])
            try:
                assert (x1 - x0) / (y1 - y0) == pytest.approx(figure.aspect, rel=1e-6), (report.number, name)
            finally:
                if figure.doc is not None:
                    figure.doc.close()


def test_vector_figures_are_placed_as_vectors(synthetic_deck):
    """A PDF figure arrives as a form XObject, never as a page-sized picture."""
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(result.out) as deck:
        for report in result.pages:
            if not report.figures or not all(name.endswith(".pdf") for name, _r in report.figures):
                continue
            page = deck[report.number - 1]
            for _name, rect in report.figures:
                big = [i for i in page.get_image_info()
                       if bd.overlap(tuple(i["bbox"]), rect) > 0.5 * (rect[2] - rect[0]) * (rect[3] - rect[1])]
                assert not big, f"page {report.number}: a raster covers the figure at {rect}"
                assert len(page.get_text("words", clip=pymupdf.Rect(rect))) > 5, f"page {report.number}: no live text"


def test_label_on_every_synthetic_figure_slide_and_nowhere_else(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    assert result.synthetic is True
    with pymupdf.open(result.out) as deck:
        labelled = {n for n, page in enumerate(deck, start=1) if page.search_for(bd.SYNTHETIC_LABEL)}
        assert labelled == FIGURE_PAGES
        for report in result.pages:
            if report.number not in FIGURE_PAGES:
                continue
            page = deck[report.number - 1]
            spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])
                     for s in line["spans"] if s["text"].strip() == bd.SYNTHETIC_LABEL]
            assert len(spans) == 1, f"page {report.number}"
            assert spans[0]["size"] >= 22.0
            colour = "#{:06X}".format(spans[0]["color"])
            assert bd.contrast_on_white(colour) >= 4.5
            assert not any(bd.overlap(tuple(spans[0]["bbox"]), rect) > 1.0 for _n, rect in report.figures), \
                f"page {report.number}: the label lies over a figure"


def test_no_label_when_the_provenance_is_not_synthetic(real_deck):
    result, ok, rows = real_deck
    assert result.synthetic is False
    assert ok, [(r["page"], r["problems"]) for r in rows if not r["ok"]]
    with pymupdf.open(result.out) as deck:
        assert deck.page_count == N_PAGES
        assert not any(page.search_for("Synthetic") for page in deck)
        assert all(report.label is None for report in result.pages)


# ------------------------------------------------------------------------------------------------ refusals --

def _figures_without(tmp_path: Path, missing: str) -> Path:
    """A figures folder of links to the real ones, with one file left out; its ``f2`` is F2's screenshots."""
    root = tmp_path / "figures"
    folders = [(p.name, p) for p in sorted(FIGURES.iterdir()) if p.is_dir() and p.name != "f2"] + [("f2", F2)]
    for name, folder in folders:
        if name != Path(missing).parts[0]:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).symlink_to(folder, target_is_directory=True)
            continue
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            relative = Path(name) / path.relative_to(folder)
            if relative.as_posix() != missing:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).symlink_to(path)
    return root


@pytest.mark.parametrize("missing", ["f7/f7_grid.pdf", "f3/f3_proton_d20-50.svg", "f2/proton/f2_proton_close_xz.png"])
def test_a_missing_figure_is_an_error_naming_the_file(tmp_path, missing):
    figures = _figures_without(tmp_path, missing)
    out = tmp_path / "deck.pdf"
    with pytest.raises(bd.DeckError, match="missing figure") as caught:
        bd.build(DRAFT, figures, figures / "f2", AGG, out)
    assert Path(missing).name in str(caught.value)
    assert not out.exists(), "nothing is written when an input is missing"


def test_no_provenance_no_deck(tmp_path, capsys):
    out = tmp_path / "deck.pdf"
    (tmp_path / "agg").mkdir()
    with pytest.raises(bd.DeckError, match="no provenance"):
        bd.build(DRAFT, FIGURES, F2, tmp_path / "agg", out)
    (tmp_path / "agg" / "provenance.json").write_text("{}")
    with pytest.raises(bd.DeckError, match="no provenance"):
        bd.build(DRAFT, FIGURES, F2, tmp_path / "agg", out)
    code = bd.main(["--draft", str(DRAFT), "--figures", str(FIGURES), "--f2", str(F2), "--agg", str(tmp_path / "agg"),
                    "--out", str(out)])
    assert code == 2 and "no provenance" in capsys.readouterr().err
    assert not out.exists()


def test_the_draft_is_never_the_output(tmp_path):
    copy = tmp_path / "draft.pdf"
    shutil.copyfile(DRAFT, copy)
    before = _sha(copy)
    with pytest.raises(bd.DeckError, match="overwrite the draft"):
        bd.build(copy, FIGURES, F2, AGG, copy)
    assert _sha(copy) == before


def _plan_with_note(**where) -> list:
    """The deck's plan with slide 6's note moved to ``where``."""
    plan = copy.deepcopy(bd.PLAN)
    entry = next(e for e in plan if e.get("draft") == 6)
    entry["notes"] = [{**entry["notes"][0], **where}]
    return plan


def test_a_note_over_the_slide_a_figure_or_off_the_page_is_refused(tmp_path):
    with pymupdf.open(DRAFT) as draft:
        caption = draft[5].search_for("Locked test set")[0]
    out = tmp_path / "deck.pdf"
    for where, refusal in (({"x": caption.x0, "y": caption.y1 - 2.0}, "lies over"),       # the draft's own caption
                           ({"x": 200.0, "y": 600.0}, "lies over the figure f1/f1_pion.pdf"),
                           ({"x": 1800.0}, "leaves the page")):
        with pytest.raises(bd.DeckError, match=refusal):
            bd.build(DRAFT, FIGURES, F2, AGG, out, plan=_plan_with_note(**where))
        assert not out.exists(), "nothing is written when a note is refused"


def test_cli_builds_and_checks(tmp_path, capsys):
    out = tmp_path / "cli" / "deck.pdf"
    code = bd.main(["--draft", str(DRAFT), "--figures", str(FIGURES), "--f2", str(F2), "--agg", str(AGG),
                    "--out", str(out), "--check", "--pages", str(tmp_path / "pages")])
    printed = capsys.readouterr().out
    assert code == 0, printed
    assert out.is_file() and "FAILED" not in printed
    assert sorted(p.name for p in (tmp_path / "pages").glob("page-*.png")) == [f"page-{n:02d}.png"
                                                                             for n in range(1, N_PAGES + 1)]
    assert (tmp_path / "pages" / "contact_sheet.png").is_file()


def test_the_check_fails_on_a_slide_that_drifted(synthetic_deck, tmp_path):
    """The check is not a formality: a mark drawn on a kept part of a slide fails it."""
    result, _ok, _rows = synthetic_deck
    spoiled = tmp_path / "spoiled.pdf"
    with pymupdf.open(result.out) as deck:
        deck[2].draw_line((900, 600), (1000, 600), color=(0, 0, 0), width=2)
        deck.save(spoiled)
    other = bd.BuildResult(spoiled, result.pages, result.synthetic, result.fonts, result.notes)
    ok, rows = bd.check(DRAFT, other)
    assert not ok
    assert [r["page"] for r in rows if not r["ok"]] == [3]
