"""New text in the draft's own embedded fonts, where their subsets allow it.

Keynote embeds each font as a subset: only the glyphs the deck uses. A new title can be set in the draft's
Canela-Bold only if every character it needs is among them, which fontTools reads from the embedded font program.
Text set this way goes into the content stream as Keynote writes it (the same font object, MacRoman codes, a TJ
array), with the pair kerning the draft's own text shows for those glyph pairs. Text the subsets cannot set falls
back to an installed font, named in the build's report.
"""

from __future__ import annotations

import io
import shutil
import subprocess
from dataclasses import dataclass

import pymupdf
from fontTools.cffLib import CFFFontSet
from fontTools.encodings.MacRoman import MacRoman
from fontTools.ttLib import TTFont

from pdfstream import Parsed, literal, number

#: Tracking of the draft's title style, in 1/1000 em. Measured on the draft: every glyph pair of an 84-pt slide
#: title (and of the 61.2-pt title page) is set 10 tighter than the same pair in the bold headings up to 36 pt.
TITLE_TRACKING = -10.0
TITLE_SIZES = (84.0, 61.2)
BODY_MAX_SIZE = 36.0

#: Installed families tried when a subset cannot set a text, closest first: (fontconfig pattern, family it must
#: return). PyMuPDF's built-in font is the last resort and needs no file.
FALLBACKS = {
    "serif-bold": ([("Noto Serif Display:bold", "Noto Serif Display"), ("C059:bold", "C059")], "tibo"),
    "sans": ([], "helv"),
}
BUILTIN_NAMES = {"helv": "Nimbus Sans Regular (PyMuPDF's built-in Helvetica)",
                 "tibo": "Nimbus Roman Bold (PyMuPDF's built-in Times Bold)"}


class FontError(ValueError):
    pass


@dataclass
class SubsetFont:
    """One embedded simple font of the draft: the characters its subset holds and their widths."""
    xref: int
    basefont: str
    widths: dict            # MacRoman code -> advance in 1/1000 em
    glyphs: frozenset       # glyph names in the embedded font program

    @classmethod
    def read(cls, doc: pymupdf.Document, xref: int) -> "SubsetFont":
        kind, encoding = doc.xref_get_key(xref, "Encoding")
        if encoding != "/MacRomanEncoding":
            raise FontError(f"font {xref} is not MacRoman-encoded ({kind} {encoding})")
        first = int(doc.xref_get_key(xref, "FirstChar")[1])
        raw = doc.xref_get_key(xref, "Widths")[1].strip("[] \n").split()
        widths = {first + i: float(w) for i, w in enumerate(raw)}
        name, ext, _type, program = doc.extract_font(xref)
        if ext == "cff":
            cff = CFFFontSet()
            cff.decompile(io.BytesIO(program), None)
            glyphs = frozenset(cff[cff.fontNames[0]].charset)
        elif ext in ("ttf", "otf"):
            glyphs = frozenset(TTFont(io.BytesIO(program)).getGlyphOrder())
        else:
            raise FontError(f"font {xref} ({name}) is embedded as {ext!r}, which is not read here")
        return cls(xref, doc.xref_get_key(xref, "BaseFont")[1].lstrip("/"), widths, glyphs)

    def code(self, char: str) -> int | None:
        """The MacRoman code of a character this subset can set, or None."""
        try:
            code = char.encode("mac_roman")[0]
        except UnicodeEncodeError:
            return None
        return code if MacRoman[code] in self.glyphs and self.widths.get(code, 0.0) > 0.0 else None

    def missing(self, text: str) -> list[str]:
        """The characters of ``text`` the subset does not hold, each once, in order."""
        return [c for c in dict.fromkeys(text) if self.code(c) is None]


def page_fonts(page: pymupdf.Page) -> dict:
    """Resource name -> (xref, base font name without the subset tag, encoding) for a page's fonts."""
    return {f[4]: (f[0], f[3].split("+")[-1], f[5]) for f in page.get_fonts(full=True)}


def harvest_kerning(pages: list[tuple[dict, Parsed]], xref: int) -> dict:
    """Pair kerning of one font, in 1/1000 em, read from every TJ array the draft sets in it.

    A pair's adjustment in the draft is its kerning plus the tracking of the paragraph style. Title sizes carry
    TITLE_TRACKING and the headings up to BODY_MAX_SIZE none; other sizes (the big numbers) use styles of their
    own and are left out. Where a pair is seen at both, the title size is believed.
    """
    seen: dict = {}
    for fonts, parsed in pages:             # fonts: page_fonts() of the page the stream belongs to
        names = {name for name, (x, _base, _enc) in fonts.items() if x == xref}
        for block in parsed.texts:
            for show in block.shows:
                if show.font not in names:
                    continue
                title = any(abs(show.size - s) < 0.05 for s in TITLE_SIZES)
                if not title and show.size > BODY_MAX_SIZE + 0.05:
                    continue
                chars: list = []                # [code, adjustment after it]
                for item in show.items:
                    if isinstance(item, bytes):
                        chars += [[c, 0.0] for c in item]
                    elif chars:
                        chars[-1][1] += item
                for (a, adj), (b, _next) in zip(chars, chars[1:]):
                    kern = show.tc * 1000.0 - adj - (TITLE_TRACKING if title else 0.0)
                    rank = 0 if title else 1
                    if (a, b) not in seen or rank < seen[(a, b)][1]:
                        seen[(a, b)] = (round(kern, 3), rank)
    return {pair: kern for pair, (kern, _rank) in seen.items()}


def typeset(font: SubsetFont, name: str, text: str, size: float, kerning: dict,
            tracking: float = TITLE_TRACKING) -> tuple[bytes, float]:
    """A ``BT … ET`` block setting ``text`` at the origin, and its advance width in points.

    The width runs from the first glyph's origin to the last glyph's advance, without tracking after the last
    glyph: the measure the draft's centred titles are placed by.
    """
    codes = [font.code(c) for c in text]
    if None in codes:
        raise FontError(f"{font.basefont} cannot set {font.missing(text)!r}")
    parts: list[bytes] = []
    run = bytearray()
    width = 0.0
    for i, code in enumerate(codes):
        run.append(code)
        width += font.widths[code]
        if i + 1 < len(codes):
            kern = kerning.get((code, codes[i + 1]), 0.0)
            width += kern + tracking
            if kern:
                parts += [literal(bytes(run)), number(-kern)]
                run = bytearray()
    parts.append(literal(bytes(run)))
    block = (b"BT " + number(tracking / 1000.0) + b" Tc " + number(size) + b" 0 0 " + number(size)
             + b" 0 0 Tm /" + name.encode() + b" 1 Tf [ " + b" ".join(parts) + b" ] TJ ET")
    return block, width * size / 1000.0


# ---------------------------------------------------------------------------------------------- fallback --

def fallback_font(role: str) -> tuple[pymupdf.Font, str]:
    """An installed font for text the draft's subsets cannot set, and its name for the report."""
    patterns, builtin = FALLBACKS[role]
    if shutil.which("fc-match"):
        for pattern, family in patterns:
            try:
                found = subprocess.run(["fc-match", "-f", "%{family}\n%{file}", pattern], capture_output=True,
                                       text=True, timeout=20, check=True).stdout.splitlines()
            except (subprocess.SubprocessError, OSError):
                continue
            if len(found) == 2 and family in found[0].split(","):
                try:
                    return pymupdf.Font(fontfile=found[1]), f"{pattern.replace(':', ' ')} (installed)"
                except Exception:  # noqa: BLE001 - an unreadable font file: try the next family
                    continue
    return pymupdf.Font(builtin), BUILTIN_NAMES[builtin]


def text_box(font: pymupdf.Font, text: str, size: float) -> tuple[float, float, float]:
    """Width, ascent and descent (both positive) of a line in a fallback font, in points."""
    return font.text_length(text, fontsize=size), font.ascender * size, -font.descender * size


def write_text(page: pymupdf.Page, font: pymupdf.Font, text: str, size: float, x: float, baseline: float,
               colour: tuple) -> None:
    """Set a line in a fallback font, embedded in the file."""
    missing = [c for c in dict.fromkeys(text) if not font.has_glyph(ord(c))]
    if missing:
        raise FontError(f"{font.name} has no glyph for {missing!r}")
    writer = pymupdf.TextWriter(page.rect, color=colour)
    writer.append((x, baseline), text, font=font, fontsize=size)
    writer.write_text(page)
