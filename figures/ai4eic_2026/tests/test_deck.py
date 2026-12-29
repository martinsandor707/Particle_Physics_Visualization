"""The deck builder: the draft's slides with this package's figures in place of the old ones.

Needs the Keynote draft at the repository root and a set of figures: the full run's by default
(data/dev/scratch_ai4eic/h200/{out_full5,full2,f2_full2}); AI4EIC_DECK_FIGURES, AI4EIC_DECK_AGG and AI4EIC_DECK_F2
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
FIGURES = Path(os.environ.get("AI4EIC_DECK_FIGURES", RUN / "out_full5"))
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

N_PAGES = 30
#: New-deck positions of the slides that show one of this package's figures.
FIGURE_PAGES = {6, 10, 11, 12, 14, 15, 16, 17, 18, 19, 20, 25, 26, 27, 28, 29, 30}
#: New-deck position -> draft page, for the slides taken from the draft.
FROM_DRAFT = {**{n: n for n in range(1, 10)}, 13: 10, 14: 11, 15: 12, 16: 13, 17: 14,
              20: 15, 21: 16, 22: 17, 23: 18, 24: 19}
#: The new slides of F8, by position: the u–w view only (Martin, 2026-12-13: no transverse view).
F8_PAGES = {11: "f8/f8_pion_single_energy_xz.pdf", 12: "f8/f8_pion_single_angle_xz.pdf",
            19: "f8/f8_pion_pair_xz.pdf", 29: "f8/f8_pion_single_energy_event_xz.pdf",
            30: "f8/f8_pion_single_angle_event_xz.pdf"}
#: The F3 slide: its middle card shows D 100–200 mm, the draft's label "20-50mm" set anew to match.
F3_PAGE = 15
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
    assert new[18] == "Which layers matter for two nearby showers"
    assert sorted(new) == [10, 11, 12, 18, 19, *range(25, 31)]
    assert all(new[n].startswith("Backup: ") for n in range(25, 31))
    assert not any("transverse" in title for title in new.values())
    f8 = {i + 1: f["file"] for i, e in enumerate(bd.PLAN) for f in e.get("figures", []) if f["file"].startswith("f8/")}
    assert f8 == F8_PAGES
    notes = {i + 1: [n["text"] for n in e["notes"]] for i, e in enumerate(bd.PLAN) if e.get("notes")}
    assert notes == {6: [NOTE_6], **{n: list(bd.F8_NOTE) for n in F8_PAGES}}
    f3 = bd.PLAN[F3_PAGE - 1]
    assert f3.get("draft") == 12 and f3["retext"] == [{"old": "20-50mm", "new": "100-200mm"}]
    assert [f["file"] for f in f3["figures"]] == [f"f3/f3_proton_{c}.svg" for c in ("d0-20", "d100-200", "d500-1000")]


def test_the_f8_note_says_the_summed_readouts_are_separate_models():
    """Martin, 2026-12-13: the hw#1 and ePIC 7 maps differ from the 60-layer network's because they are separate
    models, and summing the layers moved their attention."""
    text = " ".join(bd.F8_NOTE)
    for words in ("hw#1", "ePIC 7", "separate models", "60 layers", "attention", "aggregated channels"):
        assert words in text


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
    assert all(by_page[n]["masked_share"] < 0.005 for n in (13, 21, 22, 23, 24))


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
        kept = {14: ["4.3%", "34%", "share a tower"], 15: ["0-20mm", "500-1000mm", "Closer shower",
                                                           "Better resolution"],
                20: ["By applying a more data-driven summing"]}
        for position, texts in kept.items():
            words = " ".join(deck[position - 1].get_text().split())
            before = " ".join(draft[FROM_DRAFT[position] - 1].get_text().split())
            for text in texts:
                assert text in before, f"the draft's page {FROM_DRAFT[position]} no longer reads {text!r}"
                assert text in words, f"page {position} lost {text!r}"
        words = " ".join(deck[F3_PAGE - 1].get_text().split())
        assert "20-50mm" in " ".join(draft[11].get_text().split()) and "20-50mm" not in words
        assert "100-200mm" in words


def _label(page, text: str) -> tuple[dict, tuple]:
    """The one span reading ``text`` and the smallest filled rectangle around its centre."""
    spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines", []) for s in line["spans"]
             if s["text"].strip() == text]
    assert len(spans) == 1, text
    x0, y0, x1, y1 = spans[0]["bbox"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    boxes = [tuple(d["rect"]) for d in page.get_drawings() if d.get("fill") is not None
             and d["rect"].x0 <= cx <= d["rect"].x1 and d["rect"].y0 <= cy <= d["rect"].y1
             and d["rect"].width < 400]
    assert boxes, text
    return spans[0], min(boxes, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))


def test_the_f3_middle_label_is_set_anew_in_its_box(synthetic_deck):
    """The draft's "20-50mm" label reads "100-200mm": the draft's font and size, centred on the box's old centre,
    the box as much wider than the text as the draft's labels are."""
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(DRAFT) as draft, pymupdf.open(result.out) as deck:
        old_span, old_box = _label(draft[11], "20-50mm")
        new_span, new_box = _label(deck[F3_PAGE - 1], "100-200mm")
        kept_span, kept_box = _label(deck[F3_PAGE - 1], "0-20mm")
    assert new_span["font"] == old_span["font"] and new_span["size"] == pytest.approx(old_span["size"])
    assert new_span["color"] == old_span["color"]
    margin = (old_box[2] - old_box[0]) - (old_span["bbox"][2] - old_span["bbox"][0])
    assert (new_box[2] - new_box[0]) - (new_span["bbox"][2] - new_span["bbox"][0]) == pytest.approx(margin, abs=0.5)
    assert (new_box[0] + new_box[2]) / 2 == pytest.approx(960.0, abs=0.5)      # the move's centre
    assert (new_span["bbox"][0] + new_span["bbox"][2]) / 2 == pytest.approx((new_box[0] + new_box[2]) / 2, abs=0.5)
    assert new_box[1] == pytest.approx(kept_box[1], abs=0.01) and new_box[3] == pytest.approx(kept_box[3], abs=0.01)
    report = result.pages[F3_PAGE - 1]
    assert "20-50mm" in report.removed_text
    assert any("'20-50mm' as '100-200mm'" in c for c in report.changes)


def test_the_f8_slides_carry_the_disclaimer_under_the_figure(synthetic_deck):
    result, _ok, _rows = synthetic_deck
    with pymupdf.open(result.out) as deck:
        for position in F8_PAGES:
            page = deck[position - 1]
            report = result.pages[position - 1]
            (_name, figure), = report.figures
            tops = []
            for text in bd.F8_NOTE:
                spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])
                         for s in line["spans"] if s["text"].strip() == text]
                assert len(spans) == 1, (position, text)
                x0, y0, x1, y1 = spans[0]["bbox"]
                assert spans[0]["size"] >= 22.0 and (x0 + x1) / 2 == pytest.approx(960.0, abs=1.0)
                assert bd.contrast_on_white("#{:06X}".format(spans[0]["color"])) >= 4.5
                assert y0 >= figure[3] - 1.0, (position, "the note lies over the figure")
                assert y1 <= bd.PAGE_SIZE[1] - bd.NUMBER_BAND, (position, "the note reaches the page number band")
                tops.append(y0)
            assert tops == sorted(tops)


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


@pytest.mark.parametrize("missing", ["f7/f7_grid.pdf", "f3/f3_proton_d100-200.svg",
                                     "f2/proton/f2_proton_close_xz.png"])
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


def test_a_retext_of_a_text_the_draft_lacks_is_refused(tmp_path):
    plan = copy.deepcopy(bd.PLAN)
    plan[F3_PAGE - 1]["retext"] = [{"old": "30-60mm", "new": "100-200mm"}]
    out = tmp_path / "deck.pdf"
    with pytest.raises(bd.DeckError, match="0 text blocks read '30-60mm'"):
        bd.build(DRAFT, FIGURES, F2, AGG, out, plan=plan)
    assert not out.exists()


@pytest.mark.parametrize("retext, message", [
    ({"old": "20-50mm", "new": "100#200mm"}, "has no glyph for"),          # the draft's subset lacks '#'
    ({"old": "12", "new": "13"}, "no box lies around the text '12'"),      # the page number stands in no box
    ({"old": "20-50mm", "new": " "}, "sets no text"),
    ({"old": "20-50mm", "new": "0" * 110}, "would take its box off the page"),     # about 2,100 pt wide
    # about 1,150 pt wide: on the page, but over the moved neighbours "0-20mm" and "500-1000mm"
    ({"old": "20-50mm", "new": "0" * 60}, "would reach over"),
])
def test_a_retext_the_draft_cannot_carry_is_refused(tmp_path, retext, message):
    plan = copy.deepcopy(bd.PLAN)
    plan[F3_PAGE - 1]["retext"] = [retext]
    out = tmp_path / "deck.pdf"
    with pytest.raises(bd.DeckError, match=message):
        bd.build(DRAFT, FIGURES, F2, AGG, out, plan=plan)
    assert not out.exists()


def _f3_label():
    """A builder on the draft, the F3 slide's draft index and stream, and the parsed stream's '20-50mm' text block."""
    builder = bd.Builder(DRAFT, FIGURES, F2, False, bd.PLAN)
    index = bd.PLAN[F3_PAGE - 1]["draft"] - 1
    _xref, data = builder._stream(index)
    parsed = pdfstream.parse(data, builder.height)
    block = next(b for b in parsed.texts if b.text.strip() == "20-50mm")
    return builder, index, data, parsed, block


def _matrix_edit(parsed, block, operand: int, scale: float, add: float) -> tuple:
    """An edit setting one of the label's six Tm operands to value * scale + add."""
    tm = next(i for i, t in enumerate(parsed.tokens) if block.start <= t.start and t.end <= block.end
              and t.kind == "op" and t.value == b"Tm")
    token = parsed.tokens[tm - 6 + operand]
    return token.start, token.end, pdfstream.number(token.value * scale + add)


def _box_right_to_left(builder, parsed, block) -> list:
    """Edits drawing the label's filled box from its right edge leftwards: the same rectangle, a negative width."""
    ox, oy = block.origin
    boxes = [p for p in parsed.paints if p.op in (b"f", b"f*") and not p.clip and p.bbox is not None
             and p.bbox[0] <= ox <= p.bbox[2] and p.bbox[1] <= oy <= p.bbox[3]
             and builder._rect_tokens(parsed, p) is not None]
    box = min(boxes, key=lambda p: (p.bbox[2] - p.bbox[0]) * (p.bbox[3] - p.bbox[1]))
    x, _y, w, _h = builder._rect_tokens(parsed, box)
    return [(x.start, x.end, pdfstream.number(x.value + w.value)), (w.start, w.end, pdfstream.number(-w.value))]


@pytest.mark.parametrize("edit, message", [
    ("offset", "not set by one unskewed, evenly scaled matrix"),
    ("uneven", "not set by one unskewed, evenly scaled matrix"),
    ("leftwards", "is not drawn left to right"),
])
def test_retext_refuses_a_label_it_could_not_set_in_place(edit, message):
    """The new block is set by ``size 0 0 size 0 0 Tm`` and the box's tokens take page points: a label set any other
    way is refused, never set somewhere else or stretched. The draft is edited in memory only."""
    builder, index, data, parsed, block = _f3_label()
    try:
        edits = {"offset": lambda: [_matrix_edit(parsed, block, 4, 1.0, 5.0)],
                 "uneven": lambda: [_matrix_edit(parsed, block, 3, 1.2, 0.0)],
                 "leftwards": lambda: _box_right_to_left(builder, parsed, block)}[edit]()
        report = bd.PageReport(F3_PAGE, f"draft {index + 1}", index + 1)
        retext = [{"old": "20-50mm", "new": "100-200mm"}]
        builder._retext(index, data, retext, report)                       # the draft as it is: accepted
        with pytest.raises(bd.DeckError, match=message):
            builder._retext(index, pdfstream.splice(data, edits), retext, report)
    finally:
        builder.doc.close()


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
