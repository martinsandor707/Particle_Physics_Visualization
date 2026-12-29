"""Render the dashboard's per-momentum-bin error card as SVG and PNG for a slide (see ``perf_bins.mjs``)."""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "perf_bins.mjs"
PNG_ZOOM = 3.125  # 300 dpi over the dashboard's 96 dpi export


def render(payload: dict, out_stem: pathlib.Path, *, quantity: str = "median_rel", shower: str = "both",
           width_mm: float = 175, x_interval: float = 10, x_name: str = "Incident momentum p [GeV/c]",
           recolour: dict[str, str] | None = None) -> dict:
    """``payload`` is the route envelope ``{"by_momentum_bin": report.as_dict()}``."""
    recolour = {"#7570b3": "#2a78d6"} if recolour is None else recolour
    out_stem = pathlib.Path(out_stem)
    out_stem.parent.mkdir(parents=True, exist_ok=True)
    # Appended, never with_suffix: a stem such as "f3.proton" keeps its dot.
    payload_path, svg_path, png_path = (out_stem.parent / f"{out_stem.name}{ext}" for ext in (".payload.json", ".svg", ".png"))
    payload_path.write_text(json.dumps(payload))
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("node is required to run perf_bins.mjs")
    cmd = [node, str(SCRIPT), "--payload", str(payload_path), "--out", str(svg_path), "--quantity", quantity,
           "--shower", shower, "--width-mm", str(width_mm), "--x-interval", str(x_interval), "--x-name", x_name]
    for old, new in recolour.items():
        cmd += ["--recolour", f"{old}={new}"]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"perf_bins.mjs failed ({done.returncode}):\n{done.stderr}")
    info = json.loads(done.stdout.strip().splitlines()[-1])
    rsvg = shutil.which("rsvg-convert")
    if rsvg is None:
        raise RuntimeError("rsvg-convert is not installed; fall back to CairoSVG (cairosvg.svg2png) or a Chromium screenshot")
    subprocess.run([rsvg, "-z", str(PNG_ZOOM), "-o", str(png_path), str(svg_path)], check=True, capture_output=True)
    return {"svg": svg_path, "png": png_path, "payload": payload_path, **info}
