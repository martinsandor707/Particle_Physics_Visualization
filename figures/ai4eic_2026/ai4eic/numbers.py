"""The slides' headline numbers (plan §7): ``numbers.json`` and ``numbers.md``.

Every number carries its definition, N (and N_pairs where pairs were resampled), its 95% interval and how the
interval was made. A number the v3 tables cannot give (the old 3-D network's, issue #3) is listed as unavailable with
the reason, so nothing on a slide is quoted from a source this run did not measure.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .stats import Estimate
from .style import MINUS


@dataclass
class Number:
    slide: str
    key: str
    label: str
    value: float | None
    unit: str = ""
    lo: float | None = None
    hi: float | None = None
    se: float | None = None
    n: int | None = None
    n_pairs: int | None = None
    definition: str = ""
    method: str = ""
    note: str = ""
    available: bool = True
    extra: dict[str, Any] = field(default_factory=dict)


def _clean(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if hasattr(v, "item") and callable(v.item):
        try:
            return _clean(v.item())
        except (TypeError, ValueError):
            return v
    return v


class Numbers:
    def __init__(self) -> None:
        self.items: list[Number] = []

    def add(self, slide: str, key: str, label: str, est: Estimate | float | None, *, unit: str = "",
            definition: str = "", scale: float = 1.0, n: int | None = None, n_pairs: int | None = None,
            note: str = "", se: float | None = None, **extra) -> Number:
        """Record one number; an Estimate brings its interval, SE, N, N_pairs and method, multiplied by ``scale``.

        ``se``: the standard error of a plain value (a fit term), multiplied by ``scale`` too; markdown shows it as
        ± SE where there is no interval.
        """
        if isinstance(est, Estimate):
            e = est.scaled(scale)
            if e.inflation is not None:
                extra.setdefault("dyadic_inflation", e.inflation)
            item = Number(slide, key, label, e.value, unit, e.lo, e.hi, e.se, e.n if n is None else n,
                          e.n_clusters if n_pairs is None else n_pairs, definition, e.method, note, True, extra)
        else:
            # a count stays an integer (markdown prints it without decimals)
            is_count = isinstance(est, (int, np.integer)) and not isinstance(est, bool) and scale == 1.0
            v = None if est is None else int(est) if is_count else float(est) * scale
            s = None if se is None or v is None else abs(float(se) * scale)
            item = Number(slide, key, label, v, unit, se=s, n=n, n_pairs=n_pairs, definition=definition, note=note,
                          extra=extra)
        self.items.append(item)
        return item

    def unavailable(self, slide: str, key: str, label: str, reason: str) -> Number:
        item = Number(slide, key, label, None, note=reason, available=False)
        self.items.append(item)
        return item

    def as_dict(self) -> dict:
        return {"numbers": [_clean(asdict(i)) for i in self.items]}

    def write(self, out_dir: Path | str, header: str = "") -> tuple[Path, Path]:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        pj, pm = out / "numbers.json", out / "numbers.md"
        pj.write_text(json.dumps(self.as_dict(), indent=1, ensure_ascii=False))
        pm.write_text(self.markdown(header))
        return pj, pm

    def markdown(self, header: str = "") -> str:
        lines = ["# AI4EIC 2026: headline numbers", ""]
        if header:
            lines += [header, ""]
        slides = []
        for i in self.items:
            if i.slide not in slides:
                slides.append(i.slide)
        for s in slides:
            lines += [f"## Slide {s}", "", "| Number | Value | 95% interval | N | Definition |", "|---|---|---|---|---|"]
            for i in self.items:
                if i.slide != s:
                    continue
                if not i.available:
                    lines.append(f"| {i.label} | not available | | | {i.note} |")
                    continue
                n = "" if i.n is None else f"{i.n:,}"
                if i.n_pairs is not None:
                    n += f" ({i.n_pairs:,} pairs)"
                interval = (f"[{_fmt(i.lo)}, {_fmt(i.hi)}]{i.unit}" if i.lo is not None else
                            f"± {_fmt(i.se)}{i.unit} (SE)" if i.se is not None else "")
                what = i.definition + (f" Interval: {i.method}." if i.method and i.lo is not None else "")
                withheld = (i.method or "").partition("; no interval: ")[2]
                if i.lo is None and withheld:
                    what += f" No interval: {withheld}."
                if i.note:
                    what += f" {i.note}"
                lines.append(f"| {i.label} | {_fmt(i.value)}{i.unit} | {interval} | {n} | {what.strip()} |")
            lines.append("")
        return "\n".join(lines)


def _fmt(v: float | None) -> str:
    if v is None:
        return "–"
    if isinstance(v, (int, np.integer)) and not isinstance(v, bool):
        return f"{int(v):,}".replace("-", MINUS)
    a = abs(v)
    nd = 4 if a < 0.1 else 3 if a < 1 else 2 if a < 100 else 1
    return f"{v:.{nd}f}".replace("-", MINUS)
