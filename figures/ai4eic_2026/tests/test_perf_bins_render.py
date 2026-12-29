"""The slide renderer draws the dashboard's own per-bin card (SSR, print theme) and recolours it."""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "figures" / "ai4eic_2026" / "dashboard_look"))

from calosrv.query import performance_bins as pb  # noqa: E402
from render_perf_bins import render  # noqa: E402

pytestmark = pytest.mark.skipif(not (shutil.which("node") and shutil.which("rsvg-convert")), reason="node/rsvg-convert missing")


def _envelope():
    rng = np.random.default_rng(1)
    n = 4000
    bin_a = rng.integers(0, 16, n).astype(float)
    bin_a[rng.random(n) < 0.02] = np.nan
    bin_a[bin_a == 15] = np.where(rng.random((bin_a == 15).sum()) < 0.97, np.nan, 15)  # sparse top bin
    true = 2.5 + 5.0 * np.nan_to_num(bin_a) + rng.random(n)
    cols = {"bin_a": bin_a, "true_a": true}
    for i, f in enumerate(("lab", "trans", "local")):
        cols[f"pred_a_{f}"] = true * (1 + rng.normal(0.01 * i, 0.05 + 0.02 * i, n))
    edges = [5.0 * k for k in range(17)]
    axis = pb.BinAxis(numbers=tuple(range(16)), labels=tuple(f"{int(edges[k])}–{int(edges[k+1])}" for k in range(16)),
                      p_lo=tuple(edges[:-1]), p_hi=tuple(edges[1:]))
    block = pb.build(cols, axis, "energy", ("lab", "trans", "local"), ("a",)).as_dict()
    labels = ["ePIC 7 ch", "hw#1 (13 ch)", "60 layers"]
    assert len(block["series"]) == 3
    for s, lab in zip(block["series"], labels):
        s["label"] = lab
    return {"by_momentum_bin": block}, labels, block


def test_render(tmp_path):
    env, labels, block = _envelope()
    res = render(env, tmp_path / "card")
    svg = Path(res["svg"]).read_text()
    for lab in labels:
        assert lab in svg
    assert "Incident momentum p [GeV/c]" in svg
    assert "#7570b3" not in svg.lower() and "117,112,179" not in svg.replace(" ", "") and "#2a78d6" in svg.lower()
    assert res["recoloured"]["#7570b3"] > 0
    for t in range(0, 81, 10):
        assert f">{t}</text>" in svg
    w = struct.unpack(">I", Path(res["png"]).read_bytes()[16:20])[0]
    assert abs(w - 2066) <= 1
    print(res["width"], res["height"], res["grid_top"], res["recoloured"])

    bad = render(block, tmp_path / "bad")
    assert "No per-bin performance" in Path(bad["svg"]).read_text()
