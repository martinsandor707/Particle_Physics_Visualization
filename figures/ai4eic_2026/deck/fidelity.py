"""Compare a rebuilt slide with its draft page, and render the deck for review.

The property the builder is held to: outside the rectangles it replaced, a rebuilt slide is the draft page, pixel
for pixel. Both pages are rendered at one resolution, the replaced rectangles are masked, and what is left must not
differ.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pymupdf

#: Resolution of the comparison, and how far each masked rectangle is grown: an edge's antialiasing reaches one
#: pixel beyond its rectangle.
CHECK_DPI = 100
MASK_PAD_PX = 2


def render(page: pymupdf.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, alpha=False, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).astype(np.int16)


def compare(draft_page: pymupdf.Page, new_page: pymupdf.Page, masks: list, dpi: int = CHECK_DPI,
            tolerance: int = 0) -> dict:
    """Largest channel difference and number of differing pixels outside the masked rectangles."""
    a, b = render(draft_page, dpi), render(new_page, dpi)
    if a.shape != b.shape:
        return {"same_size": False, "max_diff": 255, "n_diff": int(a.size), "masked_share": 0.0}
    keep = np.ones(a.shape[:2], dtype=bool)
    scale = dpi / 72.0
    for x0, y0, x1, y1 in masks:
        keep[max(0, int(np.floor(y0 * scale)) - MASK_PAD_PX):int(np.ceil(y1 * scale)) + MASK_PAD_PX,
             max(0, int(np.floor(x0 * scale)) - MASK_PAD_PX):int(np.ceil(x1 * scale)) + MASK_PAD_PX] = False
    diff = np.abs(a - b).max(axis=2)
    diff[~keep] = 0
    return {"same_size": True, "max_diff": int(diff.max()), "n_diff": int((diff > tolerance).sum()),
            "masked_share": float(1.0 - keep.mean())}


def remnants(new_page: pymupdf.Page, cleared: list, placed: list, dpi: int = CHECK_DPI) -> int:
    """Pixels that are not bare ground inside the cleared rectangles and outside everything placed since.

    The comparison above masks a replaced rectangle whole, so a stray line of an old figure beside a narrower new
    one would pass it. The ground is the colour of the page's top left corner.
    """
    if not cleared:
        return 0
    image = render(new_page, dpi)
    scale = dpi / 72.0
    look = np.zeros(image.shape[:2], dtype=bool)
    for x0, y0, x1, y1 in cleared:
        look[max(0, int(np.ceil(y0 * scale))):int(np.floor(y1 * scale)),
             max(0, int(np.ceil(x0 * scale))):int(np.floor(x1 * scale))] = True
    for x0, y0, x1, y1 in placed:
        look[max(0, int(np.floor(y0 * scale)) - MASK_PAD_PX):int(np.ceil(y1 * scale)) + MASK_PAD_PX,
             max(0, int(np.floor(x0 * scale)) - MASK_PAD_PX):int(np.ceil(x1 * scale)) + MASK_PAD_PX] = False
    drawn = (image != image[0, 0]).any(axis=2)
    return int((drawn & look).sum())


def page_renders(deck: Path, out_dir: Path, dpi: int = 60) -> list[Path]:
    """One PNG per page, for review."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    with pymupdf.open(deck) as doc:
        for page in doc:
            path = out_dir / f"page-{page.number + 1:02d}.png"
            page.get_pixmap(dpi=dpi, alpha=False).save(path)
            written.append(path)
    return written


def contact_sheet(deck: Path, path: Path, columns: int = 5, cell_width: float = 480.0) -> Path:
    """Every page of the deck on one sheet, each with its position in the file under it."""
    gap, caption = 12.0, 22.0
    with pymupdf.open(deck) as doc:
        ratio = doc[0].rect.height / doc[0].rect.width
        cell_h = cell_width * ratio
        rows = -(-doc.page_count // columns)
        sheet = pymupdf.open()
        page = sheet.new_page(width=gap + columns * (cell_width + gap), height=gap + rows * (cell_h + caption + gap))
        for i in range(doc.page_count):
            x = gap + (i % columns) * (cell_width + gap)
            y = gap + (i // columns) * (cell_h + caption + gap)
            rect = pymupdf.Rect(x, y, x + cell_width, y + cell_h)
            page.show_pdf_page(rect, doc, i)
            page.draw_rect(rect, color=(0.6, 0.6, 0.6), width=0.5)
            page.insert_text((x, y + cell_h + 16), f"page {i + 1}", fontsize=13, fontname="helv",
                             color=(0.07, 0.09, 0.15))
        path.parent.mkdir(parents=True, exist_ok=True)
        page.get_pixmap(dpi=72, alpha=False).save(path)
        sheet.close()
    return path
