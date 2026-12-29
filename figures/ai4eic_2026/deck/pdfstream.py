"""Read and edit a PDF page's content stream without touching anything else in it.

The deck builder removes a figure from a Keynote export and leaves every other mark of the slide as it was. A
redaction would do the first and not the second: it drops every image and text that touches its rectangle. This
module reads the stream instead, reports where each image, painted path and text block sits, and lets the caller
cut exact byte ranges. Bytes outside a cut are never rewritten.

Coordinates in the events are page coordinates with the origin at the top left (y down), as PyMuPDF reports them;
the stream itself is in PDF space (origin bottom left), and ``height`` converts between the two.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

WHITESPACE = b"\x00\t\n\x0c\r "
DELIMITERS = b"()<>[]{}/%"
NUMBER = re.compile(rb"^[+-]?(\d+\.?\d*|\.\d+)$")

PATH_OPS = {b"m": 1, b"l": 1, b"c": 3, b"v": 2, b"y": 2, b"re": 1, b"h": 0}      # operator -> (x, y) pairs it moves
PAINT_OPS = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
SHOW_OPS = {b"Tj", b"TJ", b"'", b'"'}
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


class StreamError(ValueError):
    """The stream holds something this reader does not handle, or an edit cannot be made as asked."""


@dataclass
class Token:
    kind: str            # num | name | str | hex | op | [ | ] | << | >>
    start: int
    end: int
    value: object = None


@dataclass
class ImageDraw:
    """One ``/Name Do``: ``start``–``end`` spans the name and the operator."""
    name: str
    start: int
    end: int
    bbox: tuple


@dataclass
class Paint:
    """One path with the operator that ends it: ``start`` is its first operand, ``end`` the operator's end."""
    op: bytes
    start: int
    end: int
    op_start: int
    bbox: tuple | None
    clip: bool
    points: list = field(default_factory=list)      # (x token, y token) of every point, for a translation
    plain: bool = True                              # the matrix in force has no scale, rotation or skew
    visible: tuple | None = None                    # bbox cut to the clip in force: what can show on the page


@dataclass
class Show:
    font: str
    size: float
    tc: float
    op: bytes
    items: list          # bytes (a shown string) or float (a TJ adjustment)
    strings: list        # the string tokens


@dataclass
class TextBlock:
    """One ``BT … ET``. ``frame`` holds the tx and ty tokens of a ``q 1 0 0 1 tx ty cm`` directly before it."""
    start: int
    end: int
    origin: tuple | None
    font: str | None
    size: float | None
    fill: bytes
    shows: list = field(default_factory=list)
    frame: tuple | None = None

    @property
    def text(self) -> str:
        raw = b"".join(i for s in self.shows for i in s.items if isinstance(i, bytes))
        return raw.decode("mac_roman", errors="replace")


@dataclass
class Group:
    """One ``q … Q`` pair and whether anything inside it draws."""
    start: int
    end: int
    draws: bool
    marked: bool         # holds a marked-content operator, so it cannot be cut whole


@dataclass
class Parsed:
    data: bytes
    height: float
    tokens: list
    images: list
    paints: list
    texts: list
    groups: list
    marked: list         # (start, end) of every marked-content operator with its operands
    depth_at: list       # (offset after a q or Q, open groups there)

    def depth(self, offset: int) -> int:
        """How many ``q`` are open at ``offset``."""
        depth = 0
        for at, d in self.depth_at:
            if at > offset:
                break
            depth = d
        return depth


# ------------------------------------------------------------------------------------------------ tokens --

def _read_string(data: bytes, i: int) -> tuple[bytes, int]:
    out = bytearray()
    depth = 1
    i += 1
    n = len(data)
    while i < n:
        c = data[i]
        if c == 0x5C:                                   # backslash
            i += 1
            e = data[i:i + 1]
            if e in b"nrtbf":
                out += {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}[e]
            elif e.isdigit():
                j = i
                while j < min(i + 3, n) and data[j:j + 1].isdigit():
                    j += 1
                out.append(int(data[i:j], 8) & 0xFF)
                i = j - 1
            elif e in b"\r\n":
                if e == b"\r" and data[i + 1:i + 2] == b"\n":
                    i += 1
            else:
                out += e
        elif c == 0x28:
            depth += 1
            out.append(c)
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), i + 1
            out.append(c)
        else:
            out.append(c)
        i += 1
    raise StreamError("a string in the content stream is not closed")


def tokenize(data: bytes) -> list[Token]:
    tokens: list[Token] = []
    i, n = 0, len(data)
    while i < n:
        c = data[i:i + 1]
        if c in WHITESPACE:
            i += 1
        elif c == b"%":
            while i < n and data[i:i + 1] not in b"\r\n":
                i += 1
        elif c == b"(":
            value, j = _read_string(data, i)
            tokens.append(Token("str", i, j, value))
            i = j
        elif data[i:i + 2] in (b"<<", b">>"):
            tokens.append(Token(data[i:i + 2].decode(), i, i + 2))
            i += 2
        elif c == b"<":
            j = data.index(b">", i) + 1
            tokens.append(Token("hex", i, j, data[i + 1:j - 1]))
            i = j
        elif c in b"[]":
            tokens.append(Token(c.decode(), i, i + 1))
            i += 1
        else:
            j = i + 1
            while j < n and data[j:j + 1] not in WHITESPACE and data[j:j + 1] not in DELIMITERS:
                j += 1
            word = data[i:j]
            if c == b"/":
                tokens.append(Token("name", i, j, word[1:].decode("latin1")))
            elif NUMBER.match(word):
                tokens.append(Token("num", i, j, float(word)))
            elif word == b"BI":
                raise StreamError("the content stream holds an inline image, which this reader does not handle")
            else:
                tokens.append(Token("op", i, j, word))
            i = j
    return tokens


# ------------------------------------------------------------------------------------------- interpreter --

def _mul(m: tuple, n: tuple) -> tuple:
    """The matrix that applies ``m`` first and ``n`` after it."""
    a, b, c, d, e, f = m
    g, h, i, j, tx, ty = n
    return (a * g + b * i, a * h + b * j, c * g + d * i, c * h + d * j, e * g + f * i + tx, e * h + f * j + ty)


def _apply(m: tuple, x: float, y: float) -> tuple[float, float]:
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _is_plain(m: tuple) -> bool:
    return all(abs(v - w) < 1e-9 for v, w in zip(m[:4], IDENTITY[:4]))


def _box(points: list, height: float) -> tuple | None:
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [height - p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


#: How far outside a clip's bounding box a path may lie and still count as seen through it, in points.
CLIP_EDGE = 1.0


def _meet(a: tuple | None, b: tuple | None) -> tuple | None:
    """The intersection of two boxes; ``b`` None means no limit, and an empty intersection is None."""
    if a is None or b is None:
        return a
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    # A stroke has width: a line drawn along the clip's own edge (an axis spine on its panel's border) is still
    # seen, and rounding alone can put it a hair outside.
    if x0 > x1 + CLIP_EDGE or y0 > y1 + CLIP_EDGE:
        return None
    return (x0, y0, max(x0, x1), max(y0, y1))


def parse(data: bytes, height: float) -> Parsed:
    """Every image, path and text block of a content stream, with the byte range each one occupies."""
    tokens = tokenize(data)
    images, paints, texts, groups, marked, depth_at = [], [], [], [], [], []
    ctm = IDENTITY
    fill_cs, fill = b"", b""
    clip_box: tuple | None = None       # bounding box of the clip in force (None: the whole page)
    stack: list = []                    # saved (ctm, fill_cs, fill, font, font_size, tc, clip_box)
    open_groups: list = []              # [start, draws, marked]
    operands: list[Token] = []
    path_pts: list = []
    path_tokens: list = []
    path_start: int | None = None
    clip = False
    block: TextBlock | None = None
    font, font_size, tc = None, 0.0, 0.0            # text state: saved and restored by q and Q, as the fill is
    tm = IDENTITY

    def drew():
        for g in open_groups:
            g[1] = True

    for index, tok in enumerate(tokens):
        if tok.kind != "op":
            operands.append(tok)
            continue
        op = tok.value
        nums = [t.value for t in operands if t.kind == "num"]
        if op == b"q":
            stack.append((ctm, fill_cs, fill, font, font_size, tc, clip_box))
            open_groups.append([tok.start, False, False])
            depth_at.append((tok.end, len(open_groups)))
        elif op == b"Q":
            if stack:
                ctm, fill_cs, fill, font, font_size, tc, clip_box = stack.pop()
            if open_groups:
                start, draws, has_marked = open_groups.pop()
                groups.append(Group(start, tok.end, draws, has_marked))
            depth_at.append((tok.end, len(open_groups)))
        elif op == b"cm" and len(nums) == 6:
            ctm = _mul(tuple(nums), ctm)
        elif op in PATH_OPS:
            if path_start is None:
                path_start = operands[0].start if operands else tok.start
            if op == b"re" and len(nums) == 4:
                x, y, w, h = nums
                path_pts += [_apply(ctm, px, py) for px, py in ((x, y), (x + w, y), (x, y + h), (x + w, y + h))]
                path_tokens.append((operands[0], operands[1]))
            else:
                pairs = [(operands[k], operands[k + 1]) for k in range(0, 2 * PATH_OPS[op], 2)
                         if k + 1 < len(operands)]
                path_pts += [_apply(ctm, a.value, b.value) for a, b in pairs]
                path_tokens += pairs
        elif op in (b"W", b"W*"):
            clip = True
        elif op in PAINT_OPS:
            start = path_start if path_start is not None else tok.start
            bbox = _box(path_pts, height)
            paints.append(Paint(op, start, tok.end, tok.start, bbox, clip, path_tokens, _is_plain(ctm),
                                _meet(bbox, clip_box)))
            if op != b"n":
                drew()
            if clip and bbox is not None:
                # The new clip lies inside the path's bounding box, whatever the path's shape.
                clip_box = _meet(bbox, clip_box) or (0.0, 0.0, 0.0, 0.0)
            path_pts, path_tokens, path_start, clip = [], [], None, False
        elif op == b"Do" and operands and operands[-1].kind == "name":
            corners = [_apply(ctm, x, y) for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
            images.append(ImageDraw(operands[-1].value, operands[-1].start, tok.end, _box(corners, height)))
            drew()
        elif op == b"sh":
            drew()
        elif op in (b"cs",):
            fill_cs, fill = data[operands[0].start:tok.end] if operands else b"", b""
        elif op in (b"sc", b"scn"):
            fill = data[operands[0].start:tok.end] if operands else b""
        elif op in (b"g", b"rg", b"k"):
            fill_cs, fill = b"", data[operands[0].start:tok.end] if operands else b""
        elif op == b"BT":
            block = TextBlock(tok.start, tok.end, None, None, None, (fill_cs + b" " + fill).strip())
            tm = IDENTITY
            before = tokens[max(0, index - 8):index]
            if (len(before) == 8 and before[0].kind == "op" and before[0].value == b"q"
                    and before[7].kind == "op" and before[7].value == b"cm"
                    and [t.value for t in before[1:5]] == [1.0, 0.0, 0.0, 1.0]):
                block.frame = (before[5], before[6])
        elif op == b"ET" and block is not None:
            block.end = tok.end
            texts.append(block)
            block = None
            drew()
        elif op == b"Tc" and nums:
            tc = nums[-1]
        elif op == b"Tf" and len(operands) >= 2:
            font, font_size = operands[-2].value, operands[-1].value
        elif op == b"Tm" and len(nums) == 6:
            tm = tuple(nums)
        elif op in (b"Td", b"TD") and len(nums) == 2:
            tm = _mul((1.0, 0.0, 0.0, 1.0, nums[0], nums[1]), tm)
        elif op in SHOW_OPS and block is not None:
            size = font_size * abs(tm[0]) * abs(ctm[0])
            if block.origin is None:
                x, y = _apply(ctm, tm[4], tm[5])
                block.origin, block.font, block.size = (x, height - y), font, size
            items = [t.value for t in operands if t.kind in ("str", "num")]
            block.shows.append(Show(font, size, tc, op, items, [t for t in operands if t.kind == "str"]))
        elif op in (b"BDC", b"BMC", b"EMC", b"DP", b"MP"):
            marked.append((operands[0].start if operands else tok.start, tok.end))
            for g in open_groups:
                g[2] = True
        operands = []
    return Parsed(data, height, tokens, images, paints, texts, groups, marked, depth_at)


# ------------------------------------------------------------------------------------------------- edits --

def number(value: float) -> bytes:
    """A number as a content stream writes it: at most five decimals, no exponent."""
    text = f"{value:.5f}".rstrip("0").rstrip(".")
    return (text if text not in ("", "-0") else "0").encode()


def literal(text: bytes) -> bytes:
    """A PDF literal string."""
    return b"(" + text.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def splice(data: bytes, edits: list[tuple[int, int, bytes]]) -> bytes:
    """Replace each (start, end) byte range by its new bytes. The ranges must not overlap."""
    out = bytearray(data)
    last = len(data) + 1
    for start, end, new in sorted(edits, key=lambda e: e[0], reverse=True):
        if end > last:
            raise StreamError("two edits of one content stream overlap")
        out[start:end] = new
        last = start
    return bytes(out)


def inside(bbox: tuple | None, rect: tuple, tol: float = 0.75) -> bool:
    """Whether ``bbox`` lies wholly inside ``rect`` (both x0, y0, x1, y1), to a tolerance."""
    return (bbox is not None and bbox[0] >= rect[0] - tol and bbox[1] >= rect[1] - tol
            and bbox[2] <= rect[2] + tol and bbox[3] <= rect[3] + tol)


def dead_groups(parsed: Parsed, start: int, end: int) -> list[tuple[int, int, bytes]]:
    """Cuts for the outermost ``q … Q`` groups inside [start, end] that draw nothing.

    A group that paints no path, text, image or shading changes only graphics state that its ``Q`` discards, so
    cutting it leaves the page as it was. A group holding a marked-content operator is kept: cutting it could
    split a BDC from its EMC.
    """
    dead = sorted((g for g in parsed.groups if not g.draws and not g.marked and g.start >= start and g.end <= end),
                  key=lambda g: (g.start, -g.end))
    cuts, covered = [], -1
    for g in dead:
        if g.start >= covered:
            cuts.append((g.start, g.end, b""))
            covered = g.end
    return cuts
