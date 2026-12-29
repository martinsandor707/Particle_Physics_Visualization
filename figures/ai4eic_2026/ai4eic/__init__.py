"""Figures of the AI4EIC 2026 talk (particle issue #6) from the v3 dashboard tables.

``extract.py`` streams the tables on the server into small aggregates; ``plot.py`` draws the figures from them
anywhere. The package imports ``calosrv`` (pure numpy parts only) from the repository root, never changes it.
"""

import sys
from pathlib import Path

#: The repository root, whose ``calosrv`` package this one reuses.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
