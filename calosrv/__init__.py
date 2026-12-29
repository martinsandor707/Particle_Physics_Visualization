"""Out-of-core calorimeter shower reconstruction diagnostic server.

``calosrv`` is a client-server service. It keeps multi-gigabyte calorimeter
inference CSVs in DuckDB and performs every spatial transformation, dynamic
binning and statistical reduction server-side, handing the browser only
pre-aggregated visual payloads. The frontend never receives a raw hit array.
"""

from __future__ import annotations

__version__ = "1.0.0"

__all__ = ["__version__"]
