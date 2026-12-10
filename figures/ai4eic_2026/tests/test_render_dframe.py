"""render_dframe.py: calosrv's own D-frame cards on the sample, screenshotted and exported in Chromium.

The browser test boots calosrv in a subprocess (one server, one Chromium) and skips cleanly when Playwright or its
Chromium is unavailable.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from ai4eic import sample as smp
from synth_helper import PACKAGE_ROOT, write_synth

SCRIPT = PACKAGE_ROOT / "dashboard_look" / "render_dframe.py"
sys.path.insert(0, str(SCRIPT.parent))
import render_dframe as rd  # noqa: E402


def _png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", head[16:24])


def _chromium_ok() -> str | None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "playwright is not installed"
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001 - any launch failure means no browser here
        return f"Chromium cannot be launched: {str(exc).splitlines()[0]}"
    return None


# ------------------------------------------------------------------------------------------- no browser --

def test_page_bounds_clamp_to_the_data_and_keep_the_classes_apart():
    events = [(1, 12.4), (2, 79.9), (3, 905.0), (4, 1050.2)]
    b = rd.page_bounds(smp.DEFAULT_CLASSES, events)
    # 0 lies below the slider's snapped domain [12, 1051], which would reset both bounds: clamped to it.
    assert b["close"]["url"] == [12.0, 80.0] and b["close"]["n_expected"] == 2
    assert b["far"]["url"] == [900.0, 1051.0] and b["far"]["n_expected"] == 2
    with pytest.raises(rd.RenderError, match="holds no event"):
        rd.page_bounds({"mid": (100.0, 200.0)}, events)
    # Adjacent classes: a closed page range would take the neighbour's event at its upper edge.
    with pytest.raises(rd.RenderError, match="would select"):
        rd.page_bounds({"a": (0.0, 80.0), "b": (80.0, 100.0)}, [(1, 10.0), (2, 80.0)])


def test_scratch_dir_is_never_taken_from_someone_else(tmp_path):
    foreign = tmp_path / "proton"
    foreign.mkdir()
    (foreign / "keep.txt").write_text("not ours")
    with pytest.raises(rd.RenderError, match="not created by"):
        rd.own_scratch(foreign)
    assert (foreign / "keep.txt").exists()
    rd.remove_scratch(foreign)  # not ours: left alone
    assert (foreign / "keep.txt").exists()
    ours = rd.own_scratch(tmp_path / "pion")
    (ours / "x").write_text("1")
    again = rd.own_scratch(tmp_path / "pion")  # ours: emptied and reused
    assert not (again / "x").exists() and (again / rd.OWNER_MARK).exists()
    rd.remove_scratch(again)
    assert not again.exists()


def test_boot_env_clears_defaults_and_restores(tmp_path, monkeypatch):
    monkeypatch.setenv("CALOSRV_DEFAULT_COORD_SYSTEM", "local")
    monkeypatch.setenv("CALOSRV_AUTO_INGEST_DIR", "/somewhere")
    with rd.boot_env(tmp_path, tmp_path / "s.parquet", 3):
        assert "CALOSRV_DEFAULT_COORD_SYSTEM" not in os.environ and "CALOSRV_AUTO_INGEST_DIR" not in os.environ
        assert os.environ["CALOSRV_SEED_CSV"] == str(tmp_path / "s.parquet")
        assert Path(os.environ["CALOSRV_MODEL_DIR"]).is_dir() and not any(Path(os.environ["CALOSRV_MODEL_DIR"]).iterdir())
        assert os.environ["DUCKDB_MEMORY_GB"] == "3"
    assert os.environ["CALOSRV_DEFAULT_COORD_SYSTEM"] == "local"
    assert os.environ["CALOSRV_AUTO_INGEST_DIR"] == "/somewhere"


# ---------------------------------------------------------------------------------------------- browser --

def test_render_end_to_end_on_synth(tmp_path):
    reason = _chromium_ok()
    if reason:
        pytest.skip(reason)
    table = write_synth(tmp_path / "synth", "proton", 150)
    sample = tmp_path / "proton_sample.parquet"
    summary = smp.write_sample(table, sample)
    out, scratch = tmp_path / "out", tmp_path / "scratch"
    env = dict(os.environ, CALOSRV_ALLOW_RAM_STORAGE="1")  # pytest's tmp_path may be a tmpfs; the data are small
    done = subprocess.run([sys.executable, str(SCRIPT), "--sample", f"proton={sample}", "--out", str(out),
                           "--scratch", str(scratch), "--ingest-timeout", "300"],
                          capture_output=True, text=True, env=env, timeout=900)
    assert done.returncode == 0, done.stderr[-4000:]
    assert not (scratch / "proton").exists(), "the scratch dir is removed after a successful run"

    folder = out / "proton"
    meta = json.loads((folder / "f2_proton.json").read_text())
    assert set(meta["classes"]) == set(smp.DEFAULT_CLASSES)
    for name, (lo, hi) in smp.DEFAULT_CLASSES.items():
        c = meta["classes"][name]
        assert c["events_shown"] == summary["classes"][name]["selected"]
        assert c["title_xy"].startswith("D–Y′") and "D-Frame" in c["title_xz"]
        assert lo <= c["d_requested"][0] < c["d_requested"][1] <= hi
        for panel in rd.PANELS:
            shot = folder / f"f2_proton_{name}_{panel}.png"
            w, h = _png_size(shot)
            # A card of the 2x2 grid at 1600 px, at device scale factor 3.
            assert 1500 <= w <= 2700 and 600 <= h <= 2400, (shot.name, w, h)
            png = folder / f"f2_proton_{name}_{panel}_export.png"
            w, h = _png_size(png)
            assert abs(w - 2067) <= 2 and 300 <= h <= 3000, (png.name, w, h)  # 175 mm at 300 dpi
            svg = (folder / f"f2_proton_{name}_{panel}_export.svg").read_text(encoding="utf-8")
            assert "<svg" in svg and len(svg) > 5000
            assert c["files"][f"{panel}_screenshot"] == shot.name
    assert meta["sample_sha256"] == summary["sha256"]
