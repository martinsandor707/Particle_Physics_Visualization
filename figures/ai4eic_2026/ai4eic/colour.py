"""Colour measurements for the figures: WCAG contrast, simulated colour-vision deficiency and CIEDE2000.

The functions are those ``tests/test_js_voxels.py`` uses for the dashboard's palettes (Machado, Oliveira &
Fernandes 2009 at severity 1, applied in linear RGB; CIEDE2000, checked there against Sharma, Wu & Dalal's reference
pairs), copied so this package never imports the repository's test suite.
"""

from __future__ import annotations

import itertools
import math

#: Machado, Oliveira & Fernandes (2009), severity 1, applied in linear RGB.
CVD = {
    "normal": None,
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
                     (-0.011820, 0.042940, 0.968881)),
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
}


def hex_rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[k:k + 2], 16) for k in (1, 3, 5))


def _lin(c: float) -> float:
    v = c / 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _unlin(v: float) -> float:
    v = min(1.0, max(0.0, v))
    return 255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two hex colours."""
    def lum(rgb):
        r, g, bb = (_lin(c) for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * bb
    hi, lo = sorted((lum(hex_rgb(a)), lum(hex_rgb(b))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def simulate(rgb, matrix):
    if matrix is None:
        return rgb
    linear = [_lin(c) for c in rgb]
    return tuple(_unlin(sum(m * c for m, c in zip(row, linear))) for row in matrix)


def lab(rgb):
    r, g, b = (_lin(round(c)) for c in rgb)
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def de2000(lab1, lab2) -> float:
    l1, a1, b1 = lab1
    l2, a2, b2 = lab2
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    cb = (c1 + c2) / 2
    g = 0.5 * (1 - math.sqrt(cb ** 7 / (cb ** 7 + 25 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if c1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if c2p else 0.0
    dlp, dcp = l2 - l1, c2p - c1p
    if c1p * c2p == 0:
        dhp = 0.0
    else:
        dh = h2p - h1p
        dhp = dh if abs(dh) <= 180 else (dh - 360 if dh > 180 else dh + 360)
    dhhp = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp / 2))
    lbp, cbp = (l1 + l2) / 2, (c1p + c2p) / 2
    if c1p * c2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2
    else:
        hbp = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dth = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cbp ** 7 / (cbp ** 7 + 25 ** 7))
    sl = 1 + 0.015 * (lbp - 50) ** 2 / math.sqrt(20 + (lbp - 50) ** 2)
    sc, sh = 1 + 0.045 * cbp, 1 + 0.015 * cbp * t
    rt = -math.sin(math.radians(2 * dth)) * rc
    return math.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dhhp / sh) ** 2 + rt * (dcp / sc) * (dhhp / sh))


def distance(a: str, b: str, vision: str = "normal") -> float:
    """CIEDE2000 between two hex colours as seen under ``vision``."""
    m = CVD[vision]
    return de2000(lab(tuple(round(c) for c in simulate(hex_rgb(a), m))),
                  lab(tuple(round(c) for c in simulate(hex_rgb(b), m))))


def worst_pair(colours) -> tuple[float, tuple[str, str, str]]:
    """The closest pair of ``colours`` under any of the three visions: (ΔE00, (a, b, vision))."""
    return min(((distance(a, b, v), (a, b, v)) for a, b in itertools.combinations(colours, 2) for v in CVD),
               key=lambda t: t[0])
