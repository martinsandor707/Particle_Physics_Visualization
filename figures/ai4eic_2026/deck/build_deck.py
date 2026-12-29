# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24.10", "fonttools>=4.40", "numpy>=1.24"]
# ///
"""Rebuild the AI4EIC 2026 talk deck from its Keynote draft with this package's figures in place of the old ones.

    uv run figures/ai4eic_2026/deck/build_deck.py --figures out/ --agg aggregates/ --out deck_v2.pdf \
        [--draft CalorimeterAIDukeNovitzky_draft.pdf] [--f2 out/f2] [--check] [--pages review/]

- ``--draft``    the Keynote export (never written to); default: the draft at the repository root.
- ``--figures``  plot.py's output folder (``f1/ … f7/``).
- ``--f2``       render_dframe.py's output folder (``<species>/f2_*.png``); default ``<figures>/f2``.
- ``--agg``      extract.py's output folder, for ``provenance.json``. The build refuses to run without it: it says
                 whether the figures come from synthetic tables, and then every figure slide is labelled.
- ``--out``      the deck to write.
- ``--check``    after building, compare every rebuilt slide with its draft page and exit 1 on a difference.
- ``--pages``    also write one PNG per page (60 dpi) and a contact sheet there, for review.

The slide plan below is data: one entry per slide of the new deck. A draft slide keeps everything but the marks an
entry names; nothing else of its content stream is rewritten. Exit code 0 when the deck was written (and, with
``--check``, passed), 1 when the check failed, 2 when an input is missing or the draft is not the one the plan
describes.
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pymupdf  # noqa: E402

import deckfonts  # noqa: E402
import fidelity  # noqa: E402
import pdfstream  # noqa: E402

# =============================================================================================== the plan ==
# Coordinates are points on the 1920 x 1080 page, origin top left, (x0, y0, x1, y1).
#
# An entry is one slide of the new deck, in order:
#   {"draft": n}   draft page n, kept as it is apart from
#       "remove":  marks taken out: {"image": rect} every image inside rect, {"text": s} the text block reading s,
#                  {"vector": rect} every painted path inside rect;
#       "move":    marks kept and moved: {"region": rect, "center": (x, y)} everything inside rect, to a new centre;
#                  {"text": s, "to": (x, y)} one text block, to a new top-left corner;
#       "draw":    {"arrow": (x0, y0, x1, y1)} an arrow in the draft's style, tip at (x1, y1);
#       "retext":  {"old": s, "new": t} the one text block reading s set as t in its own font, size and colour,
#                  centred where s was (after any move); the box filled behind it and the clip around it widen
#                  or narrow with it, keeping their margins;
#   {"new": title} a new slide in the look of TEMPLATE_PAGE;
#   "figures":     {"file": path under --figures (or --f2 with "root": "f2"), "box": rect, "anchor": where in the
#                  box the figure sits once fitted with its aspect ratio kept: c, n, s, e, w};
#   "label":       {"x", "y", "align"} moves the synthetic-data label from its place under the figures;
#   "notes":       {"text", "x", "y", "align"} a caption line in the draft's caption style (Graphik-Regular at
#                  LABEL_SIZE in NOTE_COLOUR), its top at y.

PAGE_SIZE = (1920.0, 1080.0)
TEMPLATE_PAGE = 15                      # the draft figure slide whose background, logo and type a new slide takes
TITLE_SIZE = 84.0
TITLE_MAX_WIDTH = 1760.0                # a longer title is set smaller, as Keynote shrinks one to its box
NUMBER_BAND = 80.0                      # the page number sits within this distance of the bottom edge

SYNTHETIC_LABEL = "Synthetic preview data — not a result"
LABEL_SIZE = 24.0                       # the draft's caption size
LABEL_COLOUR = "#B42318"
LABEL_GAP = 8.0
NOTE_COLOUR = "#68706D"                 # the draft's caption grey (slide 6: "Locked test set, ...")

FULL = (60.0, 170.0, 1860.0, 940.0)     # the figure area of a slide that holds one figure and nothing else

#: Under every F8 figure (Martin, 2026-12-13): the summed readouts' networks are not the 60-layer network.
F8_NOTE = ("Note: hw#1 and ePIC 7 are separate models from the original network on 60 layers, each trained on its "
           "own channels.",
           "Their attention differs from that network's because the aggregated channels moved it.")
F8_BOX = (60.0, 170.0, 1860.0, 890.0)   # FULL, shortened for the note's two lines
F8_NOTES = [{"text": text, "x": 960.0, "y": 900.0 + 36.0 * i, "align": "center"} for i, text in enumerate(F8_NOTE)]

PLAN = [
    {"draft": 1}, {"draft": 2}, {"draft": 3}, {"draft": 4}, {"draft": 5},
    {"draft": 6,                        # AI beats the simple energy sum: the left plot only
     "remove": [{"image": (96.0, 237.0, 816.5, 913.0)}, {"text": "Moriczka"}],
     "figures": [{"file": "f1/f1_pion.pdf", "box": (56.0, 190.0, 836.0, 950.0)}],
     "notes": [{"text": "Above: all showers, contained and leaking", "x": 864.0, "y": 940.0, "align": "left"}]},
    {"draft": 7}, {"draft": 8}, {"draft": 9},
    {"new": "Energy, position and angle against particle energy",
     "figures": [{"file": "f7/f7_grid.pdf", "box": (60.0, 156.0, 1860.0, 952.0)}]},
    {"new": "Single pion: where the energy network looks",
     "figures": [{"file": "f8/f8_pion_single_energy_xz.pdf", "box": F8_BOX}], "notes": F8_NOTES},
    {"new": "Single pion: where the angle network looks",
     "figures": [{"file": "f8/f8_pion_single_angle_xz.pdf", "box": F8_BOX}], "notes": F8_NOTES},
    {"draft": 10},
    {"draft": 11,                       # Separating two showers: the far and the close pair, entry above lateral
     "remove": [{"image": (28.5, 101.0, 465.0, 737.7)}, {"image": (511.7, 221.7, 961.3, 858.3)}],
     "figures": [
         {"root": "f2", "file": "proton/f2_proton_far_xy.png", "box": (24.0, 101.0, 484.0, 405.0), "anchor": "s"},
         {"root": "f2", "file": "proton/f2_proton_far_xz.png", "box": (24.0, 413.0, 484.0, 717.0), "anchor": "n"},
         {"root": "f2", "file": "proton/f2_proton_close_xy.png", "box": (504.0, 222.0, 964.0, 542.0), "anchor": "s"},
         {"root": "f2", "file": "proton/f2_proton_close_xz.png", "box": (504.0, 550.0, 964.0, 854.0),
          "anchor": "n"}],
     "label": {"x": 254.0, "y": 727.0, "align": "center"}},
    {"draft": 12,                       # Better resolution: three cards on one baseline, so their bars compare
     "remove": [{"image": (16.2, 138.0, 1180.2, 527.0)}, {"image": (457.3, 388.0, 1608.3, 776.0)},
                {"image": (761.2, 655.8, 1914.3, 1045.8)},
                {"vector": (100.0, 520.0, 575.0, 995.0)}, {"vector": (1240.0, 150.0, 1872.0, 615.0)}],
     "move": [{"region": (419.0, 223.5, 573.0, 288.7), "center": (332.0, 272.0)},       # 0-20mm
              {"region": (922.4, 507.6, 1095.3, 572.7), "center": (960.0, 272.0)},      # 20-50mm, set as 100-200mm
              {"region": (1186.4, 784.5, 1419.3, 849.7), "center": (1588.0, 272.0)},    # 500-1000mm
              {"text": "Closer shower", "to": (450.0, 802.0)},
              {"text": "Better resolution", "to": (1133.0, 802.0)}],
     "retext": [{"old": "20-50mm", "new": "100-200mm"}],    # F3's middle class (Martin, 2026-12-13)
     "draw": [{"arrow": (420.0, 845.0, 60.0, 845.0)}, {"arrow": (1500.0, 845.0, 1860.0, 845.0)}],
     "figures": [{"file": "f3/f3_proton_d0-20.svg", "box": (24.0, 308.0, 640.0, 719.0)},
                 {"file": "f3/f3_proton_d100-200.svg", "box": (652.0, 308.0, 1268.0, 719.0)},
                 {"file": "f3/f3_proton_d500-1000.svg", "box": (1280.0, 308.0, 1896.0, 719.0)}]},
    {"draft": 13,                       # 13 channels out of 60 layers: the landscape
     "remove": [{"image": (780.0, 400.0, 1738.0, 859.8)}],
     "figures": [{"file": "f4/f4_pion.pdf", "box": (780.0, 352.0, 1880.0, 846.0), "anchor": "w"}],
     "label": {"x": 780.0, "y": 850.0, "align": "left"}},
    {"draft": 14,                       # Fine in front, coarse at the back: the layouts
     "remove": [{"image": (96.0, 180.2, 795.4, 722.2)}],
     "figures": [{"file": "f5/f5_pion_layouts.pdf", "box": (40.0, 200.0, 824.0, 740.0), "anchor": "n"}]},
    {"new": "Which layers matter for two nearby showers",
     "figures": [{"file": "f5/f5_pion.pdf", "box": FULL}]},
    {"new": "Two pions: where the segmentation network looks",
     "figures": [{"file": "f8/f8_pion_pair_xz.pdf", "box": F8_BOX}], "notes": F8_NOTES},
    {"draft": 15,                       # Results from summing: the figure is vector marks in the page itself
     "remove": [{"vector": (156.6, 130.0, 1734.2, 848.8)}, {"text": "Moriczka"}],
     "figures": [{"file": "f6/f6_pion.pdf", "box": (150.0, 150.0, 1770.0, 806.0)}],
     "label": {"x": 960.0, "y": 811.0, "align": "center"}},
    {"draft": 16}, {"draft": 17}, {"draft": 18}, {"draft": 19},
    {"new": "Backup: energy resolution, proton and electron",
     "figures": [{"file": "f1/f1_proton.pdf", "box": (60.0, 170.0, 950.0, 940.0)},
                 {"file": "f1/f1_electron.pdf", "box": (970.0, 170.0, 1860.0, 940.0)}]},
    {"new": "Backup: layer mixing against separation",
     "figures": [{"file": "f4/f4_pion_by_d.pdf", "box": FULL}]},
    {"new": "Backup: results from summing, two protons",
     "figures": [{"file": "f6/f6_proton.pdf", "box": FULL}]},
    {"new": "Backup: results from summing, two electrons",
     "figures": [{"file": "f6/f6_electron.pdf", "box": FULL}]},
    {"new": "Backup: one pion, energy network",
     "figures": [{"file": "f8/f8_pion_single_energy_event_xz.pdf", "box": F8_BOX}], "notes": F8_NOTES},
    {"new": "Backup: one pion, angle network",
     "figures": [{"file": "f8/f8_pion_single_angle_event_xz.pdf", "box": F8_BOX}], "notes": F8_NOTES},
]

# ============================================================================================================


class DeckError(Exception):
    """An input is missing, or the draft is not the document the plan describes."""


@dataclass
class PageReport:
    number: int
    source: str                         # "draft 6" or "new"
    draft_page: int | None
    title: str | None = None
    changes: list = field(default_factory=list)
    masks: list = field(default_factory=list)          # rectangles the build changed, for the fidelity check
    cleared: list = field(default_factory=list)        # rectangles whose old content was removed or moved away
    placed: list = field(default_factory=list)         # rectangles of everything the build put on the slide
    figures: list = field(default_factory=list)        # (file, fitted rectangle)
    removed_text: list = field(default_factory=list)
    retexted: list = field(default_factory=list)       # (new text, its clip before, after) of every label set anew
    label: tuple | None = None


@dataclass
class BuildResult:
    out: Path
    pages: list
    synthetic: bool
    fonts: dict
    notes: list


# ------------------------------------------------------------------------------------------------ inputs --

def read_provenance(agg: Path) -> bool:
    """Whether any table the aggregates were made from is synthetic. No provenance, no deck."""
    path = agg / "provenance.json"
    if not path.is_file():
        raise DeckError(f"no provenance: {path} is missing, so the figures' origin is unknown and no deck is built")
    try:
        species = json.loads(path.read_text())["species"]
        tables = [t for sp in species.values() for t in sp["tables"].values()]
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise DeckError(f"no provenance: {path} cannot be read as extract.py writes it ({exc!r})") from exc
    if not tables:
        raise DeckError(f"no provenance: {path} names no table")
    return any(t.get("synthetic") is True for t in tables)


def figure_path(spec: dict, figures: Path, f2: Path) -> Path:
    return (f2 if spec.get("root") == "f2" else figures) / spec["file"]


def missing_figures(plan: list, figures: Path, f2: Path) -> list[Path]:
    paths = [figure_path(spec, figures, f2) for entry in plan for spec in entry.get("figures", [])]
    return [p for p in dict.fromkeys(paths) if not p.is_file()]


class Figure:
    """One figure file, opened once: a vector PDF page, or a raster image."""

    def __init__(self, path: Path, notes: list):
        self.path, self.doc, self.image = path, None, None
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            self.doc = pymupdf.open(path)
        elif suffix == ".svg":
            if shutil.which("rsvg-convert"):
                done = subprocess.run(["rsvg-convert", "-f", "pdf", str(path)], capture_output=True, check=False)
                if done.returncode != 0 or not done.stdout:
                    raise DeckError(f"rsvg-convert could not turn {path} into a PDF: "
                                    f"{done.stderr.decode(errors='replace').strip()}")
                self.doc = pymupdf.open(stream=done.stdout, filetype="pdf")
            else:
                self.image = path.with_suffix(".png")
                if not self.image.is_file():
                    raise DeckError(f"rsvg-convert is not installed and the raster copy {self.image} is missing")
                notes.append(f"rsvg-convert is not installed: {path.name} is placed as its PNG, not as vectors")
        elif suffix == ".png":
            self.image = path
        else:
            raise DeckError(f"{path}: a figure is a .pdf, an .svg or a .png")
        if self.doc is not None:
            rect = self.doc[0].rect
            self.aspect = rect.width / rect.height
        else:
            head = self.image.read_bytes()[:24]
            if head[:8] != b"\x89PNG\r\n\x1a\n":
                raise DeckError(f"{self.image} is not a PNG")
            width, height = struct.unpack(">II", head[16:24])
            self.aspect = width / height

    def place(self, page: pymupdf.Page, rect: tuple) -> None:
        if self.doc is not None:
            page.show_pdf_page(pymupdf.Rect(rect), self.doc, 0, keep_proportion=True)
        else:
            page.insert_image(pymupdf.Rect(rect), filename=str(self.image), keep_proportion=True)


def fit(box: tuple, aspect: float, anchor: str = "c") -> tuple:
    """The largest rectangle of the given aspect ratio inside ``box``, set against the anchored side."""
    x0, y0, x1, y1 = box
    width = min(x1 - x0, (y1 - y0) * aspect)
    height = width / aspect
    left = x0 if anchor == "w" else x1 - width if anchor == "e" else (x0 + x1 - width) / 2
    top = y0 if anchor == "n" else y1 - height if anchor == "s" else (y0 + y1 - height) / 2
    return (left, top, left + width, top + height)


# ---------------------------------------------------------------------------------------------- geometry --

def overlap(a: tuple, b: tuple) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def occupied(page: pymupdf.Page) -> list[tuple]:
    """(rectangle, what it is) for every text, image and drawing on a page, the full-page ground left out."""
    found = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                if span["text"].strip():
                    found.append((tuple(span["bbox"]), f"the text {span['text'].strip()!r}"))
    for info in page.get_image_info():
        found.append((tuple(info["bbox"]), "an image"))
    area = page.rect.width * page.rect.height
    for drawing in page.get_drawings():
        rect = tuple(drawing["rect"])
        if (rect[2] - rect[0]) * (rect[3] - rect[1]) < 0.9 * area:
            found.append((rect, "a drawn mark"))
    return found


def contrast_on_white(colour: str) -> float:
    """WCAG contrast of a #rrggbb colour against white."""
    channels = [int(colour[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 1.05 / (0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2] + 0.05)


def rgb(colour: str) -> tuple:
    return tuple(int(colour[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


# ------------------------------------------------------------------------------------------- the builder --

class Builder:
    def __init__(self, draft: Path, figures: Path, f2: Path, synthetic: bool, plan: list):
        self.figures_dir, self.f2_dir, self.synthetic, self.plan = figures, f2, synthetic, plan
        self.doc = pymupdf.open(draft)
        self.notes: list[str] = []
        self.fonts: dict[str, str] = {}
        self.cache: dict[Path, Figure] = {}
        self.n_draft = self.doc.page_count
        self.height = PAGE_SIZE[1]
        wanted = [e["draft"] for e in plan if "draft" in e]
        if max(wanted, default=0) > self.n_draft or len(set(wanted)) != len(wanted):
            raise DeckError(f"the plan names draft pages {wanted}, and the draft has {self.n_draft}")
        for page in self.doc:
            if (page.rect.width, page.rect.height) != PAGE_SIZE or page.rotation:
                raise DeckError(f"draft page {page.number + 1} is not an upright {PAGE_SIZE[0]:g} x "
                                f"{PAGE_SIZE[1]:g} pt page")
        self.resources = [self.doc.xref_get_key(page.xref, "Resources") for page in self.doc]
        # No Page object is kept: PyMuPDF cannot reload a page that is still referenced.
        self.parsed = [(deckfonts.page_fonts(page), pdfstream.parse(page.read_contents(), self.height))
                       for page in self.doc]
        self._read_template()
        if contrast_on_white(LABEL_COLOUR) < 4.5 or LABEL_SIZE < 22.0:
            raise DeckError("the synthetic-data label must be at least 22 pt and 4.5:1 on white")

    # -- the template slide: ground, logo, title and number style ------------------------------------------

    def _font_named(self, index: int, base: str) -> tuple[str, int]:
        for name, (xref, basefont, encoding) in self.parsed[index][0].items():
            if basefont == base and encoding == "MacRomanEncoding":
                return name, xref
        raise DeckError(f"draft page {index + 1} has no MacRoman-encoded {base}")

    def _resource(self, page: pymupdf.Page, path: str) -> str:
        kind, value = self.doc.xref_get_key(page.xref, "Resources")
        if kind == "xref":
            kind, value = self.doc.xref_get_key(int(value.split()[0]), path)
        else:
            kind, value = self.doc.xref_get_key(page.xref, f"Resources/{path}")
        if kind != "xref":
            raise DeckError(f"draft page {page.number + 1}: resource {path} is not an object reference")
        return value

    def _read_template(self) -> None:
        page, parsed = self.doc[TEMPLATE_PAGE - 1], self.parsed[TEMPLATE_PAGE - 1][1]
        self.title_name, title_xref = self._font_named(TEMPLATE_PAGE - 1, "Canela-Bold")
        self.number_name, number_xref = self._font_named(TEMPLATE_PAGE - 1, "Graphik-Regular")
        self.title_font = deckfonts.SubsetFont.read(self.doc, title_xref)
        self.number_font = deckfonts.SubsetFont.read(self.doc, number_xref)
        self.title_kerning = deckfonts.harvest_kerning(self.parsed, title_xref)
        self.number_kerning = deckfonts.harvest_kerning(self.parsed, number_xref)
        titles = [b for b in parsed.texts if b.font == self.title_name and b.size and abs(b.size - TITLE_SIZE) < 0.05]
        if len(titles) != 1 or titles[0].frame is None:
            raise DeckError(f"draft page {TEMPLATE_PAGE} does not hold one {TITLE_SIZE:g}-pt Canela-Bold title")
        title = titles[0]
        _block, width = deckfonts.typeset(self.title_font, self.title_name, title.text, TITLE_SIZE,
                                          self.title_kerning)
        if abs(title.origin[0] + width / 2 - PAGE_SIZE[0] / 2) > 0.05:
            raise DeckError(f"the title of draft page {TEMPLATE_PAGE} is not centred as the kerning read from the "
                            "draft predicts: the draft's title style has changed")
        self.title_fill = title.fill
        self.title_centre = title.origin[1] - 0.45 * TITLE_SIZE      # the middle of the 1.5-em line box
        number = self._number_block(TEMPLATE_PAGE - 1)
        self.number_fill, self.number_size = number.fill, number.size
        self.number_baseline = number.origin[1]
        self.number_centre = number.origin[0] + self._number_width(number.text.strip(), number.size) / 2
        logos = [im for im in parsed.images if pdfstream.inside(im.bbox, (0, self.height - 120, 420, self.height))]
        if len(logos) != 1:
            raise DeckError(f"draft page {TEMPLATE_PAGE} does not hold one logo in its bottom left corner")
        after = [t for t in parsed.tokens if t.start >= logos[0].end][:1]
        if not after or after[0].kind != "op" or after[0].value != b"Q":
            raise DeckError(f"draft page {TEMPLATE_PAGE}: the logo is not drawn in a group of its own")
        end = after[0].end
        drawn = ([p for p in parsed.paints if p.op != b"n" and p.end <= end and not self._is_ground(p.bbox)]
                 + [t for t in parsed.texts if t.end <= end] + [i for i in parsed.images if i.end <= end][1:])
        if drawn:
            raise DeckError(f"draft page {TEMPLATE_PAGE} draws more than its ground before its logo")
        cuts = [(s, e, b"") for s, e in parsed.marked if e <= end]
        self.prefix = pdfstream.splice(parsed.data[:end], cuts)
        self.prefix_depth = parsed.depth(end)
        entries = {"Font": [self.title_name, self.number_name], "XObject": [logos[0].name], "ColorSpace": []}
        for fill in (self.title_fill, self.number_fill, parsed.data[:end]):
            tokens = pdfstream.tokenize(fill)
            for token, after in zip(tokens, tokens[1:]):
                if (token.kind == "name" and after.kind == "op" and after.value in (b"cs", b"CS")
                        and token.value not in entries["ColorSpace"]):
                    entries["ColorSpace"].append(token.value)
        self.fonts["page numbers"] = "the draft's embedded Graphik-Regular subset"
        self.new_resources = "<< " + " ".join(
            f"/{kind} << " + " ".join(f"/{name} {self._resource(page, f'{kind}/{name}')}" for name in names) + " >>"
            for kind, names in entries.items() if names) + " >>"

    def _is_ground(self, bbox: tuple | None) -> bool:
        return bbox is not None and overlap(bbox, (0, 0, *PAGE_SIZE)) > 0.9 * PAGE_SIZE[0] * PAGE_SIZE[1]

    # -- page numbers ----------------------------------------------------------------------------------

    def _number_block(self, index: int, parsed: pdfstream.Parsed | None = None) -> pdfstream.TextBlock:
        parsed = parsed or self.parsed[index][1]
        names = {n for n, (_x, base, _e) in self.parsed[index][0].items() if base == "Graphik-Regular"}
        found = [b for b in parsed.texts if b.font in names and b.text.strip().isdigit()
                 and b.origin[1] > self.height - NUMBER_BAND]
        if len(found) != 1:
            raise DeckError(f"draft page {index + 1} prints {len(found)} page numbers in its bottom band, not one")
        return found[0]

    def _number_width(self, text: str, size: float) -> float:
        return deckfonts.typeset(self.number_font, self.number_name, text, size, self.number_kerning, 0.0)[1]

    def _renumber(self, index: int, parsed: pdfstream.Parsed, number: int, report: PageReport) -> list:
        block = self._number_block(index, parsed)
        old = block.text.strip()
        if old == str(number):
            return []
        show = block.shows[0]
        if len(block.shows) != 1 or len(show.strings) != 1 or block.frame is None:
            raise DeckError(f"draft page {index + 1}: its page number is not one plain string")
        missing = self.number_font.missing(str(number))
        if missing:
            raise DeckError("the draft's Graphik-Regular subset has no glyph for "
                            f"{missing!r} of page number {number}")
        old_width, new_width = self._number_width(old, block.size), self._number_width(str(number), block.size)
        centre = block.origin[0] + old_width / 2
        x = centre - new_width / 2
        half = max(old_width, new_width) / 2 + 2.0
        report.masks.append((centre - half, block.origin[1] - block.size, centre + half,
                             block.origin[1] + 0.35 * block.size))
        report.changes.append(f"page number {old} → {number}")
        return [(show.strings[0].start, show.strings[0].end, pdfstream.literal(str(number).encode("mac_roman"))),
                (block.frame[0].start, block.frame[0].end, pdfstream.number(x))]

    # -- a draft slide ---------------------------------------------------------------------------------

    def _stream(self, index: int) -> tuple[int, bytes]:
        xrefs = self.doc[index].get_contents()
        if len(xrefs) != 1:
            raise DeckError(f"draft page {index + 1} has {len(xrefs)} content streams; the plan edits one")
        return xrefs[0], self.doc.xref_stream(xrefs[0])

    def _remove(self, index: int, data: bytes, specs: list, report: PageReport) -> tuple[bytes, list]:
        page, n = self.doc[index], index + 1
        parsed = pdfstream.parse(data, self.height)
        cuts, names, vector_cuts = [], [], []
        for spec in specs:
            if "image" in spec:
                hits = [im for im in parsed.images if pdfstream.inside(im.bbox, spec["image"], 1.0)]
                if not hits:
                    raise DeckError(f"draft page {n}: no image lies inside {spec['image']}; has the draft changed?")
                for im in hits:
                    cuts.append((im.start, im.end, b""))
                    names.append(im.name)
                    report.masks.append(im.bbox)
                    report.cleared.append(im.bbox)
                report.changes.append(f"removed {len(hits)} image(s) inside {spec['image']}")
            elif "text" in spec:
                hits = [b for b in parsed.texts if b.text.strip() == spec["text"]]
                rects = [tuple(r) for r in page.search_for(spec["text"])]
                if not hits or not rects:
                    raise DeckError(f"draft page {n}: no text block reads {spec['text']!r}; has the draft changed?")
                cuts += [(b.start, b.end, b"") for b in hits]
                report.masks += rects
                report.removed_text.append(spec["text"])
                report.changes.append(f"removed the text {spec['text']!r}")
            elif "vector" in spec:
                # A path is judged by what its clip lets through: a curve that runs past its axes is still
                # part of the figure it is clipped to.
                hits = [p for p in parsed.paints if p.op != b"n" and pdfstream.inside(p.visible, spec["vector"])]
                if not hits:
                    raise DeckError(f"draft page {n}: no path is painted inside {spec['vector']}; "
                                    "has the draft changed?")
                for p in hits:
                    cut = (p.op_start, p.end, b"n") if p.clip else (p.start, p.end, b"")
                    cuts.append(cut)
                    vector_cuts.append(cut)
                report.masks.append(tuple(spec["vector"]))
                report.cleared.append(tuple(spec["vector"]))
                report.changes.append(f"removed {len(hits)} painted path(s) inside {spec['vector']}")
            else:
                raise DeckError(f"draft page {n}: the plan's removal {spec} names no image, text or vector")
        data = pdfstream.splice(data, cuts)
        if vector_cuts:
            # The groups those paths sat in now draw nothing: cut them too, within the span the paths occupied.
            first, last = min(c[0] for c in vector_cuts), max(c[1] for c in vector_cuts)
            start = first - sum(c[1] - c[0] - len(c[2]) for c in cuts if c[0] < first)
            end = last - sum(c[1] - c[0] - len(c[2]) for c in cuts if c[0] < last)
            data = pdfstream.splice(data, pdfstream.dead_groups(pdfstream.parse(data, self.height), start, end))
        return data, names

    def _move(self, index: int, data: bytes, specs: list, report: PageReport) -> bytes:
        page, n = self.doc[index], index + 1
        parsed = pdfstream.parse(data, self.height)
        edits = []

        def shift(x_token, y_token, dx, dy):
            edits.append((x_token.start, x_token.end, pdfstream.number(x_token.value + dx)))
            edits.append((y_token.start, y_token.end, pdfstream.number(y_token.value - dy)))      # PDF y runs up

        for spec in specs:
            if "region" in spec:
                x0, y0, x1, y1 = spec["region"]
                dx, dy = spec["center"][0] - (x0 + x1) / 2, spec["center"][1] - (y0 + y1) / 2
                paths = [p for p in parsed.paints if pdfstream.inside(p.bbox, spec["region"], 0.0)]
                texts = [b for b in parsed.texts if b.origin and x0 <= b.origin[0] <= x1 and y0 <= b.origin[1] <= y1]
                if not paths and not texts:
                    raise DeckError(f"draft page {n}: nothing lies inside {spec['region']}; has the draft changed?")
                if any(not p.plain for p in paths) or any(b.frame is None for b in texts):
                    raise DeckError(f"draft page {n}: a mark inside {spec['region']} is drawn under a matrix "
                                    "this builder does not move")
                for p in paths:
                    for x_token, y_token in p.points:
                        shift(x_token, y_token, dx, dy)
                for b in texts:
                    shift(*b.frame, dx, dy)
                report.masks += [tuple(spec["region"]), (x0 + dx, y0 + dy, x1 + dx, y1 + dy)]
                report.placed.append((x0 + dx, y0 + dy, x1 + dx, y1 + dy))
                what = ", ".join(repr(b.text.strip()) for b in texts) or "marks"
                report.changes.append(f"moved {what} to centre {spec['center']}")
            elif "text" in spec:
                hits = [b for b in parsed.texts if b.text.strip() == spec["text"]]
                rects = [tuple(r) for r in page.search_for(spec["text"])]
                if len(hits) != 1 or len(rects) != 1 or hits[0].frame is None:
                    raise DeckError(f"draft page {n}: not exactly one movable text block reads {spec['text']!r}")
                r = rects[0]
                dx, dy = spec["to"][0] - r[0], spec["to"][1] - r[1]
                shift(*hits[0].frame, dx, dy)
                report.masks += [r, (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)]
                report.placed.append((r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy))
                report.changes.append(f"moved the text {spec['text']!r} to {spec['to']}")
            else:
                raise DeckError(f"draft page {n}: the plan's move {spec} names no region or text")
        return pdfstream.splice(data, edits)

    def _rect_tokens(self, parsed: pdfstream.Parsed, paint: pdfstream.Paint) -> list | None:
        """The x, y, w and h tokens of a path that is one ``re`` (then ``W`` for a clip), else None."""
        between = [t for t in parsed.tokens if paint.start <= t.start and t.end <= paint.op_start]
        nums = [t for t in between if t.kind == "num"]
        ops = [t.value for t in between if t.kind == "op"]
        if len(nums) != 4 or ops not in ([b"re"], [b"re", b"W"]) or len(between) != 4 + len(ops):
            return None
        return nums

    def _retext(self, index: int, data: bytes, specs: list, report: PageReport) -> bytes:
        """Set a label's text anew in its own box: the draft's labels are a filled box, a clip a little larger and
        a text block centred in the box, so the text is typeset in the draft's own font and kerning, re-centred on
        the box's centre, and the box and its clip take the width the text gains, keeping their margins."""
        page, n = self.doc[index], index + 1
        parsed = pdfstream.parse(data, self.height)
        fonts = deckfonts.page_fonts(page)
        edits, expected = [], []
        for spec in specs:
            old, new = spec["old"], spec["new"]
            if not new.strip():
                raise DeckError(f"draft page {n}: the plan's retext of {old!r} sets no text")
            hits = [b for b in parsed.texts if b.text.strip() == old]
            if len(hits) != 1:
                raise DeckError(f"draft page {n}: {len(hits)} text blocks read {old!r}, not one")
            block = hits[0]
            if block.frame is None or block.origin is None or len(block.shows) != 1:
                raise DeckError(f"draft page {n}: the text {old!r} is not one plain string in a frame")
            show = block.shows[0]
            inner = [t.value for t in parsed.tokens if block.start <= t.start and t.end <= block.end
                     and t.kind == "op"]
            if any(op not in (b"BT", b"ET", b"Tm", b"Tf", b"TJ", b"Tj", b"Tc") for op in inner) or show.tc:
                raise DeckError(f"draft page {n}: the text {old!r} sets more than a font, a matrix and a string")
            if fonts.get(show.font, (None,))[0] != self.number_font.xref:
                raise DeckError(f"draft page {n}: the text {old!r} is not set in the draft's Graphik-Regular")
            # the new block is set at its frame's origin by ``size 0 0 size 0 0 Tm``, so the old one must be set so too
            tms = [i for i, t in enumerate(parsed.tokens) if block.start <= t.start and t.end <= block.end
                   and t.kind == "op" and t.value == b"Tm"]
            operands = [t for t in parsed.tokens[tms[0] - 6:tms[0]]] if len(tms) == 1 else []
            if (len(operands) != 6 or any(t.kind != "num" for t in operands)
                    or any(abs(operands[i].value) > 1e-9 for i in (1, 2, 4, 5))
                    or operands[0].value <= 0 or abs(operands[0].value - operands[3].value) > 1e-6):
                raise DeckError(f"draft page {n}: the text {old!r} is not set by one unskewed, evenly scaled matrix "
                                "at its frame's origin")
            missing = self.number_font.missing(new)
            if missing:
                raise DeckError(f"draft page {n}: the draft's Graphik-Regular subset has no glyph for {missing!r}")
            old_width = deckfonts.typeset(self.number_font, show.font, old, show.size, self.number_kerning, 0.0)[1]
            new_block, new_width = deckfonts.typeset(self.number_font, show.font, new, show.size,
                                                     self.number_kerning, 0.0)
            ox, oy = block.origin

            def around(fill: bool):
                found = []
                for p in parsed.paints:
                    if p.bbox is None or not p.plain or p.clip == fill or (p.op in (b"f", b"f*")) != fill:
                        continue
                    x0, y0, x1, y1 = p.bbox
                    tokens = self._rect_tokens(parsed, p)
                    small = (x1 - x0) * (y1 - y0) < 0.1 * PAGE_SIZE[0] * PAGE_SIZE[1]
                    if tokens and x0 <= ox <= x1 and y0 <= oy <= y1 and small:
                        found.append(((x1 - x0) * (y1 - y0), p, tokens))
                if not found:
                    raise DeckError(f"draft page {n}: no {'box' if fill else 'clip'} lies around the text {old!r}")
                return min(found, key=lambda f: f[0])[1:]

            box, box_tokens = around(True)
            clip, clip_tokens = around(False)
            bx0, _by0, bx1, _by1 = box.bbox
            cx0, _cy0, cx1, _cy1 = clip.bbox
            grow = new_width - old_width
            shift = -grow / 2                                   # the box's left edge, to keep its centre
            # the edits add page points to the tokens: a box drawn left to right at unit scale takes them as such
            for what, (x0, x1), tokens in (("box", (bx0, bx1), box_tokens), ("clip", (cx0, cx1), clip_tokens)):
                if tokens[2].value <= 0 or abs((x1 - x0) - tokens[2].value) > 0.01:
                    raise DeckError(f"draft page {n}: the {what} around the text {old!r} is not drawn left to right "
                                    "at unit scale")
                if tokens[2].value + grow <= 0:
                    raise DeckError(f"draft page {n}: the text {new!r} would leave the {what} around it no width")
            left, right = ox - bx0, bx1 - (ox + old_width)
            centre = (bx0 + bx1) / 2
            if abs(left - right) > 0.5 or not 0.0 <= left <= show.size or abs((cx0 + cx1) / 2 - centre) > 0.5:
                raise DeckError(f"draft page {n}: the text {old!r} is not centred in its box and clip "
                                f"(margins {left:.2f} and {right:.2f} pt)")
            edits += [(box_tokens[0].start, box_tokens[0].end, pdfstream.number(box_tokens[0].value + shift)),
                      (box_tokens[2].start, box_tokens[2].end, pdfstream.number(box_tokens[2].value + grow)),
                      (clip_tokens[0].start, clip_tokens[0].end, pdfstream.number(clip_tokens[0].value + shift)),
                      (clip_tokens[2].start, clip_tokens[2].end, pdfstream.number(clip_tokens[2].value + grow)),
                      (block.frame[0].start, block.frame[0].end, pdfstream.number(block.frame[0].value + shift)),
                      (block.start, block.end, new_block)]
            before = clip.bbox
            after = (cx0 + shift, before[1], cx1 + shift + grow, before[3])
            if after[0] < 0 or after[2] > PAGE_SIZE[0]:
                raise DeckError(f"draft page {n}: the text {new!r} would take its box off the page")
            expected.append((new, (ox + shift, oy)))
            report.retexted.append((new, tuple(before), after))   # checked against the edited slide (_check_retexts)
            report.masks += [tuple(before), after]
            report.placed.append(after)
            report.removed_text.append(old)
            report.changes.append(f"set the text {old!r} as {new!r}, its box {bx1 - bx0:.1f} → "
                                  f"{bx1 - bx0 + grow:.1f} pt wide about the same centre")
        result = pdfstream.splice(data, edits)
        check = pdfstream.parse(result, self.height)
        for new, (x, y) in expected:                        # the text lands where its frame was moved to
            hits = [b for b in check.texts if b.text.strip() == new]
            if len(hits) != 1 or hits[0].origin is None or max(abs(hits[0].origin[0] - x),
                                                                abs(hits[0].origin[1] - y)) > 0.01:
                raise DeckError(f"draft page {n}: the text {new!r} did not land at ({x:.2f}, {y:.2f})")
        return result

    def _drop_images(self, index: int, names: list, data: bytes) -> None:
        """Take removed images out of the page's resources, so their data leave the file when it is saved."""
        kind, value = self.resources[index]
        if kind != "xref" or sum(1 for r in self.resources if r == (kind, value)) != 1:
            return                      # resources shared with another page: the images stay in the file, undrawn
        still = {im.name for im in pdfstream.parse(data, self.height).images}
        for name in set(names) - still:
            try:
                self.doc.xref_set_key(int(value.split()[0]), f"XObject/{name}", "null")
            except Exception:  # noqa: BLE001 - a resource layout PyMuPDF cannot address: leave the image in place
                pass

    def draft_slide(self, entry: dict, number: int) -> PageReport:
        index = entry["draft"] - 1
        report = PageReport(number, f"draft {entry['draft']}", entry["draft"])
        titles = [b.text.strip() for b in self.parsed[index][1].texts
                  if b.size and abs(b.size - TITLE_SIZE) < 0.05 and b.origin[1] < 160]
        report.title = " ".join(titles) or None
        edited = any(entry.get(k) for k in ("remove", "move", "retext", "draw", "figures", "notes"))
        if not edited and self._number_block(index).text.strip() == str(number):
            return report               # nothing to do: the page is not touched at all
        xref, data = self._stream(index)
        names: list = []
        if entry.get("remove"):
            data, names = self._remove(index, data, entry["remove"], report)
        if entry.get("move"):
            data = self._move(index, data, entry["move"], report)
        if entry.get("retext"):
            data = self._retext(index, data, entry["retext"], report)
        parsed = pdfstream.parse(data, self.height)
        data = pdfstream.splice(data, self._renumber(index, parsed, number, report))
        self.doc.update_stream(xref, data)
        self._drop_images(index, names, data)
        self._check_retexts(index, report)
        self._fill(index, entry, report)
        return report

    def _check_retexts(self, index: int, report: PageReport) -> None:
        """A label set anew may not reach over anything else the edited slide shows (its removals and moves made):
        whatever its widened clip overlaps lies inside that clip (the label's own box and text) or under the whole of
        its old clip, which the draft already drew the label over."""
        kept = occupied(self.doc[index])
        for new, before, after in report.retexted:
            for rect, what in kept:
                inside = (rect[0] >= after[0] - 0.5 and rect[1] >= after[1] - 0.5
                          and rect[2] <= after[2] + 0.5 and rect[3] <= after[3] + 0.5)
                under = (rect[0] <= before[0] and rect[1] <= before[1]
                         and rect[2] >= before[2] and rect[3] >= before[3])
                if not inside and not under and overlap(rect, after) > 1.0:
                    raise DeckError(f"draft page {index + 1}: the box of {new!r} would reach over {what} at "
                                    f"{tuple(round(v, 1) for v in rect)}")

    # -- a new slide -----------------------------------------------------------------------------------

    def _append(self, page: pymupdf.Page, data: bytes) -> None:
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, data)
        refs = " ".join(f"{x} 0 R" for x in [*page.get_contents(), xref])
        self.doc.xref_set_key(page.xref, "Contents", f"[{refs}]")

    def new_slide(self, entry: dict, number: int) -> PageReport:
        title = entry["new"]
        report = PageReport(number, "new", None, title, [f"new slide in the look of draft page {TEMPLATE_PAGE}"])
        page = self.doc.new_page(-1, width=PAGE_SIZE[0], height=PAGE_SIZE[1])
        index, page_xref = page.number, page.xref
        del page
        self.doc.xref_set_key(page_xref, "Resources", self.new_resources)
        missing = self.title_font.missing(title)
        stream = bytearray(self.prefix)
        if not missing:
            size = TITLE_SIZE
            block, width = deckfonts.typeset(self.title_font, self.title_name, title, size, self.title_kerning)
            if width > TITLE_MAX_WIDTH:
                size = int(TITLE_SIZE * TITLE_MAX_WIDTH / width * 10) / 10
                block, width = deckfonts.typeset(self.title_font, self.title_name, title, size, self.title_kerning)
                self.notes.append(f"page {number}: the title is {width / size * TITLE_SIZE:.0f} pt wide at "
                                  f"{TITLE_SIZE:g} pt, so it is set at {size:g} pt to stay within "
                                  f"{TITLE_MAX_WIDTH:g} pt")
            baseline = self.title_centre + 0.45 * size
            stream += (b" " + self.title_fill + b" q 1 0 0 1 " + pdfstream.number(PAGE_SIZE[0] / 2 - width / 2) + b" "
                       + pdfstream.number(self.height - baseline) + b" cm " + block + b" Q")
            self.fonts.setdefault("titles of new slides", "the draft's embedded Canela-Bold subset, with the pair "
                                  "kerning read from the draft's own titles")
        digits = str(number)
        if self.number_font.missing(digits):
            raise DeckError(f"the draft's Graphik-Regular subset cannot set the page number {digits}")
        block, width = deckfonts.typeset(self.number_font, self.number_name, digits, self.number_size,
                                         self.number_kerning, 0.0)
        stream += (b" " + self.number_fill + b" q 1 0 0 1 " + pdfstream.number(self.number_centre - width / 2) + b" "
                   + pdfstream.number(self.height - self.number_baseline) + b" cm " + block + b" Q")
        stream += b" Q" * self.prefix_depth
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, "<<>>")
        self.doc.update_stream(xref, bytes(stream))
        self.doc.xref_set_key(page_xref, "Contents", f"{xref} 0 R")
        if missing:
            page = self.doc[index]
            font, name = deckfonts.fallback_font("serif-bold")
            size = TITLE_SIZE
            width, _asc, _desc = deckfonts.text_box(font, title, size)
            if width > TITLE_MAX_WIDTH:
                size = int(TITLE_SIZE * TITLE_MAX_WIDTH / width * 10) / 10
                width, _asc, _desc = deckfonts.text_box(font, title, size)
            deckfonts.write_text(page, font, title, size, PAGE_SIZE[0] / 2 - width / 2,
                                 self.title_centre + 0.45 * size, (0, 0, 0))
            self.fonts["titles of new slides"] = (f"{name}: the draft's Canela-Bold subset has no glyph for "
                                                  f"{missing!r} of {title!r}")
        self._fill(index, entry, report)
        return report

    # -- figures, arrows and the label ---------------------------------------------------------------------

    def _figure(self, spec: dict) -> Figure:
        path = figure_path(spec, self.figures_dir, self.f2_dir)
        if path not in self.cache:
            if not path.is_file():
                raise DeckError(f"missing figure: {path}")
            self.cache[path] = Figure(path, self.notes)
        return self.cache[path]

    def _label_layout(self, page: pymupdf.Page, entry: dict, rects: list, below: list = ()) -> dict:
        """Where the synthetic-data label goes: centred under the figures, and under the caption notes ``below`` (a
        note sits under its figure), unless the entry moves it."""
        x0, x1 = min(r[0] for r in rects), max(r[2] for r in rects)
        where = {"x": (x0 + x1) / 2, "y": max(r[3] for r in [*rects, *below]) + LABEL_GAP, "align": "center",
                 **entry.get("label", {})}
        return self._text_layout(page, SYNTHETIC_LABEL, where, "synthetic-data label")

    def _text_layout(self, page: pymupdf.Page, text: str, where: dict, purpose: str) -> dict:
        """A caption line at LABEL_SIZE, its top at ``where["y"]``: set in the draft's Graphik-Regular where its
        subset holds every glyph of the text, in an installed font otherwise."""
        missing = self.number_font.missing(text)
        names = [n for n, (x, _b, _e) in deckfonts.page_fonts(page).items() if x == self.number_font.xref]
        if not missing and names:
            block, width = deckfonts.typeset(self.number_font, names[0], text, LABEL_SIZE, self.number_kerning, 0.0)
            layout = {"block": block, "ascent": 0.8 * LABEL_SIZE, "descent": 0.25 * LABEL_SIZE}
            self.fonts.setdefault(purpose, "the draft's embedded Graphik-Regular subset")
        else:
            font, name = deckfonts.fallback_font("sans")
            width, ascent, descent = deckfonts.text_box(font, text, LABEL_SIZE)
            layout = {"font": font, "ascent": ascent, "descent": descent}
            why = (f"the draft's Graphik-Regular subset has no glyph for {''.join(missing)!r}" if missing
                   else "the page does not carry the draft's Graphik-Regular")
            self.fonts.setdefault(purpose, f"{name}: {why}")
        left = where["x"] - {"left": 0.0, "center": width / 2, "right": width}[where.get("align", "left")]
        layout.update(text=text, left=left, baseline=where["y"] + layout["ascent"],
                      rect=(left, where["y"], left + width, where["y"] + layout["ascent"] + layout["descent"]))
        return layout

    def _write(self, page: pymupdf.Page, layout: dict, colour: str) -> None:
        fill = rgb(colour)
        if "font" in layout:
            deckfonts.write_text(page, layout["font"], layout["text"], LABEL_SIZE, layout["left"],
                                 layout["baseline"], fill)
        else:
            self._append(page, b"q " + b" ".join(pdfstream.number(c) for c in fill) + b" rg 1 0 0 1 "
                         + pdfstream.number(layout["left"]) + b" "
                         + pdfstream.number(self.height - layout["baseline"]) + b" cm " + layout["block"] + b" Q")

    def _fill(self, index: int, entry: dict, report: PageReport) -> None:
        page = self.doc[index]
        placed = []
        for spec in entry.get("figures", []):
            figure = self._figure(spec)
            rect = fit(spec["box"], figure.aspect, spec.get("anchor", "c"))
            placed.append((figure, rect, spec["file"]))
        new = [(rect, f"the figure {name}") for _f, rect, name in placed]
        arrows = [spec["arrow"] for spec in entry.get("draw", [])]
        for x0, y0, x1, y1 in arrows:
            new.append(((min(x0, x1) - 12, min(y0, y1) - 12, max(x0, x1) + 12, max(y0, y1) + 12), "an arrow"))
        notes = [self._text_layout(page, n["text"], n, "caption notes") for n in entry.get("notes", [])]
        label = None
        if placed and self.synthetic:
            label = self._label_layout(page, entry, [rect for _f, rect, _n in placed], [n["rect"] for n in notes])
            new.append((label["rect"], "the synthetic-data label"))
        new += [(n["rect"], f"the note {n['text']!r}") for n in notes]
        # Nothing new may lie over what the slide keeps, over another new mark, or off the page.
        kept = occupied(page)
        for i, (rect, what) in enumerate(new):
            if rect[0] < 0 or rect[1] < 0 or rect[2] > PAGE_SIZE[0] or rect[3] > PAGE_SIZE[1]:
                raise DeckError(f"page {report.number}: {what} at {tuple(round(v, 1) for v in rect)} leaves the page")
            for other, other_what in kept + new[:i]:
                if overlap(rect, other) > 1.0:
                    raise DeckError(f"page {report.number}: {what} at {tuple(round(v, 1) for v in rect)} lies over "
                                    f"{other_what} at {tuple(round(v, 1) for v in other)}")
        for (x0, y0, x1, y1), (rect, _what) in zip(arrows, new[len(placed):]):
            self._arrow(page, x0, y0, x1, y1)
            report.masks.append(rect)
            report.placed.append(rect)
            report.changes.append(f"drew an arrow to ({x1:g}, {y1:g})")
        for figure, rect, name in placed:
            figure.place(page, rect)
            report.figures.append((name, rect))
            report.masks.append(rect)
            report.placed.append(rect)
            report.changes.append(f"placed {name} at {tuple(round(v) for v in rect)}")
        for note in notes:
            self._write(page, note, NOTE_COLOUR)
            report.masks.append(note["rect"])
            report.placed.append(note["rect"])
            report.changes.append(f"added the note {note['text']!r}")
        if label:
            self._write(page, label, LABEL_COLOUR)
            report.label = label["rect"]
            report.masks.append(label["rect"])
            report.placed.append(label["rect"])
            report.changes.append("labelled as synthetic preview data")

    @staticmethod
    def _arrow(page: pymupdf.Page, x0: float, y0: float, x1: float, y1: float) -> None:
        """A 5-pt black line with a 20.4-pt triangular head, as the draft's arrows are drawn."""
        length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        head = 20.4
        bx, by = x1 - head * ux, y1 - head * uy
        shape = page.new_shape()
        shape.draw_line((x0, y0), (bx + 2 * ux, by + 2 * uy))
        shape.finish(color=(0, 0, 0), width=5, closePath=False)
        shape.draw_polyline([(x1, y1), (bx - uy * head / 2, by + ux * head / 2),
                             (bx + uy * head / 2, by - ux * head / 2), (x1, y1)])
        shape.finish(color=None, fill=(0, 0, 0), closePath=True)
        shape.commit()


def build(draft: Path, figures: Path, f2: Path, agg: Path, out: Path, plan: list | None = None) -> BuildResult:
    """Write the deck. Raises DeckError before anything is written when an input is missing."""
    plan = PLAN if plan is None else plan
    draft, out = Path(draft), Path(out)
    if not draft.is_file():
        raise DeckError(f"the draft {draft} is missing")
    if out.resolve() == draft.resolve():
        raise DeckError("the output would overwrite the draft")
    synthetic = read_provenance(Path(agg))
    missing = missing_figures(plan, Path(figures), Path(f2))
    if missing:
        raise DeckError("missing figure" + ("s" if len(missing) > 1 else "") + ": " + ", ".join(map(str, missing)))
    builder = Builder(draft, Path(figures), Path(f2), synthetic, plan)
    try:
        reports, order = [], []
        n_new = 0
        for position, entry in enumerate(plan, start=1):
            if "draft" in entry:
                reports.append(builder.draft_slide(entry, position))
                order.append(entry["draft"] - 1)
            elif "new" in entry:
                reports.append(builder.new_slide(entry, position))
                order.append(builder.n_draft + n_new)
                n_new += 1
            else:
                raise DeckError(f"plan entry {position} names neither a draft page nor a new slide")
        builder.doc.select(order)
        out.parent.mkdir(parents=True, exist_ok=True)
        builder.doc.save(out, garbage=3, deflate=True)
    finally:
        builder.doc.close()
        for figure in builder.cache.values():
            if figure.doc is not None:
                figure.doc.close()
    return BuildResult(out, reports, synthetic, builder.fonts, builder.notes)


# ------------------------------------------------------------------------------------------------- check --

def printed_numbers(page: pymupdf.Page) -> list[str]:
    """The digit-only texts in a page's bottom band: its printed page number."""
    found = []
    for block in page.get_text("dict", clip=pymupdf.Rect(0, page.rect.height - NUMBER_BAND, page.rect.width,
                                                         page.rect.height))["blocks"]:
        for line in block.get("lines", []):
            found += [s["text"].strip() for s in line["spans"] if s["text"].strip().isdigit()]
    return found


def check(draft: Path, result: BuildResult, tolerance: int = 0) -> tuple[bool, list[dict]]:
    """Hold the built deck to its plan: numbering, labels, removed text, and pixel fidelity to the draft.

    Each rebuilt draft slide is rendered beside its draft page at fidelity.CHECK_DPI; outside the rectangles the
    build changed (each grown by fidelity.MASK_PAD_PX pixels), no pixel may differ by more than ``tolerance``.
    Those rectangles hide what is inside them from that comparison, so a second test looks there: where an old
    figure was removed and nothing new was placed, the slide must show its bare ground.
    """
    rows = []
    with pymupdf.open(draft) as old, pymupdf.open(result.out) as new:
        if new.page_count != len(result.pages):
            return False, [{"page": 0, "ok": False, "problems": [f"the deck has {new.page_count} pages, the plan "
                                                                  f"{len(result.pages)}"]}]
        for report in result.pages:
            page = new[report.number - 1]
            problems = []
            numbers = printed_numbers(page)
            if numbers != [str(report.number)]:
                problems.append(f"prints the page number(s) {numbers}")
            labelled = bool(page.search_for(SYNTHETIC_LABEL))
            if labelled != bool(result.synthetic and report.figures):
                problems.append("is labelled as synthetic" if labelled else "lacks the synthetic-data label")
            if labelled and report.label and any(overlap(report.label, rect) > 1.0 for _n, rect in report.figures):
                problems.append("has its label over a figure")
            for text in report.removed_text:
                if page.search_for(text):
                    problems.append(f"still holds the text {text!r}")
            row = {"page": report.number, "source": report.source, "max_diff": None, "n_diff": None,
                   "masked_share": None}
            if report.draft_page is not None:
                row.update(fidelity.compare(old[report.draft_page - 1], page, report.masks, tolerance=tolerance))
                if not row.pop("same_size") or row["n_diff"]:
                    problems.append(f"differs from draft page {report.draft_page} outside the replaced rectangles: "
                                    f"{row['n_diff']} pixels, largest difference {row['max_diff']}")
                # Text the slide keeps may reach into a cleared rectangle (a title's descender, the page number
                # under an old screenshot); text wholly inside one, outside the number band, is the old figure's.
                kept = [rect for rect, what in occupied(page) if what.startswith("the text") and (
                    rect[1] >= PAGE_SIZE[1] - NUMBER_BAND
                    or not any(pdfstream.inside(rect, c, 0.0) for c in report.cleared))]
                row["n_remnant"] = fidelity.remnants(page, report.cleared, report.placed + kept)
                if row["n_remnant"]:
                    problems.append(f"keeps {row['n_remnant']} drawn pixels of the old figures where nothing new "
                                    "was placed")
            else:
                if report.title and report.title not in " ".join(page.get_text().split()):
                    problems.append(f"does not carry its title {report.title!r}")
                if not any(pdfstream.inside(tuple(i["bbox"]), (0, PAGE_SIZE[1] - 120, 420, PAGE_SIZE[1]))
                           for i in page.get_image_info()):
                    problems.append("has no logo in its bottom left corner")
            row.update(ok=not problems, problems=problems)
            rows.append(row)
    return all(r["ok"] for r in rows), rows


def print_report(result: BuildResult, rows: list[dict] | None) -> None:
    by_page = {r["page"]: r for r in rows or []}
    for report in result.pages:
        line = f"{report.number:>3}  {report.source:<9}  {(report.title or '')[:46]:<46}"
        row = by_page.get(report.number)
        if row:
            if row["max_diff"] is None:
                line += "  new slide: no draft page to compare"
            else:
                line += (f"  max diff {row['max_diff']:>3}, {row['n_diff']} px differ, "
                         f"{100 * row['masked_share']:.1f}% masked, {row['n_remnant']} remnant px")
            line += "  ok" if row["ok"] else "  FAILED: " + "; ".join(row["problems"])
        print(line)
        for change in report.changes:
            print(f"       - {change}")
    print(f"synthetic provenance: {result.synthetic}")
    for role, font in result.fonts.items():
        print(f"font, {role}: {font}")
    for note in result.notes:
        print(f"note: {note}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--draft", type=Path, default=HERE.parents[2] / "CalorimeterAIDukeNovitzky_draft.pdf")
    parser.add_argument("--figures", type=Path, required=True, help="plot.py's output folder")
    parser.add_argument("--f2", type=Path, default=None, help="render_dframe.py's output folder (<figures>/f2)")
    parser.add_argument("--agg", type=Path, required=True, help="extract.py's output folder (provenance.json)")
    parser.add_argument("--out", type=Path, required=True, help="the deck to write")
    parser.add_argument("--check", action="store_true", help="compare the deck with the draft; exit 1 on failure")
    parser.add_argument("--pages", type=Path, default=None, help="write page PNGs and a contact sheet here")
    args = parser.parse_args(argv)
    try:
        result = build(args.draft, args.figures, args.f2 or args.figures / "f2", args.agg, args.out)
    except (DeckError, deckfonts.FontError, pdfstream.StreamError) as exc:
        print(f"build_deck: {exc}", file=sys.stderr)
        return 2
    ok, rows = check(args.draft, result) if args.check else (True, None)
    print_report(result, rows)
    print(f"wrote {result.out} ({len(result.pages)} pages)")
    if args.pages:
        fidelity.page_renders(result.out, args.pages)
        sheet = fidelity.contact_sheet(result.out, args.pages / "contact_sheet.png")
        print(f"wrote {args.pages}/page-NN.png and {sheet}")
    if not ok:
        print("build_deck: the check FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
