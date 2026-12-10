"""Make ``ai4eic`` (and through it ``calosrv``) importable when pytest runs from the repository root."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGE_ROOT = HERE.parent          # figures/ai4eic_2026
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

import ai4eic  # noqa: E402,F401  (puts the repository root on sys.path)
