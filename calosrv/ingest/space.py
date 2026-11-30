"""The free-space preflight: how much disk an ingest needs, asked before it is queued and again before it writes.

A Parquet source is already compressed, so the factors written for a CSV -
whose archive and tables come out an eighth of its size - under-size it, and a
10× dataset folder (101-134 GB) is where that matters. The rule for a Parquet
file or a dataset folder of ``S`` bytes:

    R = (2.0·S + min(T, S) + (S if copied else 0)) × m

* ``2.0·S`` for the DuckDB tables the derive writes (the projection, the event,
  layer and profile tables and the preview sample) and the write-ahead log;
* ``min(T, S)`` of spill allowance: the derive's aggregates spill up to DuckDB's
  cap ``T`` (``db.settings.temp_cap_bytes``, half the spill filesystem's free
  space unless ``CALOSRV_MAX_TEMP_GB`` bounds it), and never more than about
  the source's size;
* ``S`` for the archive copy, unless the source is referenced in place
  (``load.is_referenced``: a drop-folder Parquet file or dataset folder);
* ``m`` is ``CALOSRV_SPACE_CHECK_MULTIPLIER`` (1 by default; 0 skips the check).

A CSV keeps the factor it always had (``formats.headroom_factor``), times
``m``. An upload's staged copy is added while it is not yet on disk
(``staged``), and what already sits on the volume and is released before the
ingest writes - FastAPI's spool of the request body, the staged file itself -
is credited (``held_bytes``): the upload route's checks before and after
staging are today's ``factor − 1`` and ``factor − 2``, in these terms.

One entry point, :func:`check`, is called at every queue point (the drop-folder
scan, Re-ingest and Retry, Upload before and after staging, "Already on the
server", the command line) and once more by the worker before its first write
(``pipeline.run_ingest``, ``pipeline.reingest_atomic``), so a job queued
behind a long ingest cannot start on a disk that has filled since.
"""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..db import settings as db_settings
from ..errors import InsufficientStorageError
from . import formats
from .source_check import SourceCheck

#: The DuckDB tables and the write-ahead log, as a multiple of a Parquet source's size.
TABLES_FACTOR = 2.0


def _gb(n_bytes: float) -> str:
    """A size as the sentences write it: GB of 10^9 bytes, one decimal."""
    return f"{n_bytes / 1e9:.1f} GB"


def _free(directory: Path) -> int:
    """The free bytes of ``directory``'s filesystem (one place to measure, and to stub in tests)."""
    return int(shutil.disk_usage(directory).free)


@dataclass(frozen=True)
class Requirement:
    """What an ingest of one source needs free, with the terms the sentence names."""

    name: str
    fmt: str
    source_bytes: int
    copied: bool
    staged: bool
    held_bytes: int
    #: The spill allowance counted (``min(T, S)``); None for a CSV.
    spill_bytes: int | None
    multiplier: float
    #: The CSV factor applied; None for a Parquet source.
    csv_factor: float | None
    required_bytes: int
    #: Whether the source is a dataset folder (its parts are read in place) or a file.
    folder: bool = False

    def sentence(self, free_bytes: int) -> str:
        """``Ingesting x needs about 402.3 GB free on the data volume (...), but 280.5 GB is available.``"""
        size = _gb(self.source_bytes)
        m = self.multiplier
        if self.csv_factor is not None:
            body = (f"{self.csv_factor:g} × the CSV's {size} for the archive, the derived tables "
                    "and the write-ahead log" + (", the staged upload included" if self.staged
                                                 else ""))
            if m != 1:
                body += f", × {m:g} (CALOSRV_SPACE_CHECK_MULTIPLIER)"
        else:
            terms = [f"2 × {size} for the DuckDB tables", f"{_gb(self.spill_bytes)} of spill allowance"]
            if self.copied:
                terms.append(f"{size} for the archive copy")
            body = " + ".join(terms)
            if m != 1:
                body = f"({body}) × {m:g} (CALOSRV_SPACE_CHECK_MULTIPLIER)"
            if self.staged:
                body += f" + {size} for the staged upload"
        if self.held_bytes:
            body += f", less {_gb(self.held_bytes)} already on the volume"
        if self.csv_factor is None and not self.copied:
            body += "; the parts are read in place" if self.folder else "; the file is read in place"
        return (f"Ingesting {self.name} needs about {_gb(self.required_bytes)} free on the data "
                f"volume ({body}), but {_gb(free_bytes)} is available.")


def spill_cap(settings: Settings) -> int:
    """DuckDB's spill cap ``T`` as the ingest would apply it now (``db.settings.temp_cap_bytes``).

    Measured through :func:`_free`, so the cap and the free space a check
    compares are taken by one function. An unreadable spill folder counts as
    full, which leaves the cap at its 1 GiB floor.
    """
    try:
        free = _free(settings.temp_dir)
    except OSError:
        free = 0
    return db_settings.temp_cap_bytes(settings, free=free)


def required_bytes(settings: Settings, size: int, fmt: str, *, copied: bool,
                   staged: bool = False, held_bytes: int = 0, name: str = "this source",
                   temp_cap: int | None = None, folder: bool | None = None) -> Requirement:
    """The free space an ingest of a ``size``-byte source of format ``fmt`` needs (the module rule).

    ``temp_cap`` is ``T``; None measures it (:func:`spill_cap`). The result is
    never below 0, and is 0 when ``CALOSRV_SPACE_CHECK_MULTIPLIER`` is 0.
    """
    size = int(size)
    m = float(settings.space_check_multiplier)
    folder = fmt == formats.DATASET if folder is None else folder
    if fmt in (formats.PARQUET, formats.DATASET):
        cap = spill_cap(settings) if temp_cap is None else int(temp_cap)
        spill = min(cap, size)
        ingest = TABLES_FACTOR * size + spill + (size if copied else 0)
        total = m * ingest + (size if staged else 0) - int(held_bytes)
        csv_factor = None
    else:
        spill = None
        csv_factor = formats.headroom_factor(settings, formats.CSV, staged=staged)
        total = m * csv_factor * size - int(held_bytes)
    # Up to the next byte: a fractional multiplier never lets the check ask for less.
    total = 0 if m == 0 else max(0, math.ceil(total))
    return Requirement(name=name, fmt=fmt, source_bytes=size, copied=bool(copied),
                       staged=bool(staged), held_bytes=int(held_bytes), spill_bytes=spill,
                       multiplier=m, csv_factor=csv_factor, required_bytes=total, folder=folder)


def check(settings: Settings, source: Path | None, fmt: str, *, copied: bool,
          staged: bool = False, held_bytes: int = 0, size: int | None = None,
          name: str | None = None, source_check: SourceCheck | None = None,
          directory: Path | None = None) -> Requirement | None:
    """Raise ``InsufficientStorageError`` (507) unless the data volume can hold the ingest.

    ``source`` is the file or dataset folder (its size is ``formats.source_bytes``),
    or None with ``size`` for an upload not yet on disk. ``directory`` is where
    the free space is measured, the data directory by default (the upload
    routes measure the staging folder, as they always have). ``name`` names
    the experiment in the sentence. Returns the requirement that passed, or
    None when ``CALOSRV_SPACE_CHECK_MULTIPLIER`` is 0 and nothing was checked.
    """
    if float(settings.space_check_multiplier) == 0:
        return None
    if size is None:
        size = formats.source_bytes(source, fmt, source_check)
    label = name or (f"{source.name}/" if source is not None and fmt == formats.DATASET
                     else source.name if source is not None else "this upload")
    need = required_bytes(settings, size, fmt, copied=copied, staged=staged,
                          held_bytes=held_bytes, name=label)
    free = _free(directory or settings.data_dir)
    if free < need.required_bytes:
        raise InsufficientStorageError(need.sentence(free), required_bytes=need.required_bytes,
                                       free_bytes=free)
    return need


def advertised_factor(settings: Settings, fmt: str, *, copied: bool, staged: bool) -> float:
    """The multiple of a file's size the upload form quotes: never less than :func:`check` requires.

    For Parquet the spill allowance is at most the source's size, so its worst
    case ``(2 + 1 + copy) × m``, plus the staged copy, bounds every requirement
    whatever ``T`` turns out to be. With the check off (``m`` = 0) the unscaled
    estimate is quoted, which still promises no less than the server requires.
    """
    m = float(settings.space_check_multiplier) or 1.0
    if fmt in (formats.PARQUET, formats.DATASET):
        return m * (TABLES_FACTOR + 1.0 + (1.0 if copied else 0.0)) + (1.0 if staged else 0.0)
    return m * formats.headroom_factor(settings, formats.CSV, staged=staged)
