"""Synthetic v3 tables for the sample and render tests, with or without pyarrow in the running environment.

``synth.py`` needs pyarrow, which the repository's ``.venv`` (where ``render_dframe.py`` runs) does not have. With
pyarrow importable the tables are written in-process; otherwise ``synth.py`` runs in an isolated
``uv run --no-project --with numpy --with pyarrow`` environment, which never touches the ``.venv``.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SYNTH = PACKAGE_ROOT / "synth.py"


def write_synth(out: Path, species: str = "proton", n_pairs: int = 150) -> Path:
    """Write the three readouts of one species into ``out``; return the 60-layer folder."""
    out = Path(out)
    if importlib.util.find_spec("pyarrow") is not None:
        sys.path.insert(0, str(PACKAGE_ROOT))
        import synth

        synth.write_tables(out, species=(species,), n_pairs=n_pairs)
    else:
        uv = shutil.which("uv")
        if uv is None:
            pytest.skip("synth.py needs pyarrow, and neither pyarrow nor uv is available")
        done = subprocess.run([uv, "run", "--no-project", "--with", "numpy", "--with", "pyarrow", "python",
                               str(SYNTH), "--out", str(out), "--species", species, "--pairs", str(n_pairs)],
                              capture_output=True, text=True)
        if done.returncode != 0:
            pytest.skip(f"could not run synth.py through uv: {done.stderr[-2000:]}")
    return out / f"v3_{species}_60"
