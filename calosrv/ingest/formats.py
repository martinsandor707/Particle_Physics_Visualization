"""Which format a source file is, and the one place the ingest branches on it.

The pipeline reads a CSV or a Parquet file into the same archive, and past the
archive nothing knows or cares which it was. Everything that does differ - how
the columns are checked, the SELECT that reads them, how the source's rows are
counted, how much disk the ingest needs - is dispatched here, so another format
would be one more branch in this module rather than a hunt through the pipeline.

The format is decided by the file's content, not its name. A staged upload used
to be renamed ``.csv`` whatever it was, a Parquet export may be misnamed, and a
Parquet file still being copied has no footer yet: the magic bytes tell these
apart where a suffix cannot.

A third source is not a file: a *dataset folder* (``dataset_folder.py``), the
parts ``tools/pack_hits.py`` writes and the ``_manifest.json`` that lists them.
It is ``DATASET`` here, checked part by part against its manifest, and loaded
part by part (``load.load_dataset``); every part is a Parquet file, so it needs
the disk a Parquet file of its total size would. ``FORMATS`` stays the two
formats an upload can carry: a folder is never uploaded.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import duckdb

from ..config import Settings
from ..errors import IngestError
from . import csv_spec, dataset_folder, parquet_spec
from .source_check import SourceCheck

CSV = "csv"
PARQUET = "parquet"
#: A dataset folder: never an upload, so not in :data:`FORMATS`.
DATASET = dataset_folder.FORMAT
FORMATS = (CSV, PARQUET)

#: The suffixes a source may carry, lower-case, and the format each implies. An
#: empty suffix has always meant CSV; the content decides either way.
SUFFIXES: dict[str, str] = {".csv": CSV, ".txt": CSV, "": CSV, ".parquet": PARQUET}

#: A Parquet file begins and ends with these four bytes.
PARQUET_MAGIC = b"PAR1"
_GZIP_MAGIC = b"\x1f\x8b"
_ZIP_MAGIC = b"PK\x03\x04"


def format_of_name(name: str) -> str | None:
    """The format a file name implies, or None for an unsupported suffix."""
    return SUFFIXES.get(Path(name).suffix.lower())


def detect_format(path: Path) -> str:
    """``csv`` or ``parquet``, from the file's first and last bytes; ``dataset`` for a folder.

    Raises ``IngestError`` for a compressed file, a truncated Parquet file (the
    footer is written last, so a file still being copied has none), a file
    named ``.parquet`` that is not one, and a folder without ``_manifest.json``.
    """
    if path.is_dir():
        if dataset_folder.is_dataset_folder(path):
            return DATASET
        raise IngestError(
            f"{path.name}/ is a folder without {dataset_folder.MANIFEST_NAME}. Only a dataset "
            "folder written by tools/pack_hits.py (part-NNNNN.parquet files and the manifest "
            "that lists them) is ingested as a folder."
        )
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(4)
            tail = b""
            if size >= 8:
                handle.seek(-4, os.SEEK_END)
                tail = handle.read(4)
    except OSError as exc:
        raise IngestError(f"Could not read {path.name}: {exc}") from exc

    if head == PARQUET_MAGIC:
        if tail != PARQUET_MAGIC:
            raise IngestError(
                f"{path.name} begins like a Parquet file but has no footer: it is "
                "truncated, or still being copied."
            )
        return PARQUET
    if head.startswith(_GZIP_MAGIC):
        raise IngestError(
            f"{path.name} is gzip-compressed. Decompress it first; the ingest reads "
            "plain CSV or Parquet."
        )
    if head == _ZIP_MAGIC:
        raise IngestError(f"{path.name} is a zip archive. Extract the CSV or Parquet file first.")
    if path.suffix.lower() == ".parquet":
        raise IngestError(f"{path.name} is named .parquet but is not a Parquet file.")
    return CSV


def validate(con: duckdb.DuckDBPyConnection, path: Path, fmt: str,
             progress: Callable[[int, int], None] | None = None) -> SourceCheck:
    """Recognise a source's input schema; raises ``IngestError`` if it fits none.

    ``progress(k, n)`` is called before each part of a dataset folder is checked;
    a file is one step and never calls it.
    """
    if fmt == DATASET:
        return dataset_folder.validate(con, path, progress)
    if fmt == PARQUET:
        return parquet_spec.validate(con, path)
    return SourceCheck(format=CSV, schema=csv_spec.validate_header(path))


def source_bytes(path: Path, fmt: str, check: SourceCheck | None = None) -> int:
    """The source's size: a file's own, or a dataset folder's listed parts summed.

    What the free-space check is sized by. A folder's size comes from its
    checked manifest when ``check`` carries it, else from the manifest on disk.
    """
    if fmt == DATASET:
        dataset = check.dataset if check is not None and check.dataset is not None \
            else dataset_folder.read(path)
        return int(dataset.total_bytes)
    return path.stat().st_size


def select_sql(path: Path, fmt: str, event_offset: int = 0,
               check: SourceCheck | None = None) -> str:
    """The SELECT that reads every column of the source, typed as the archive stores it.

    One file at a time: a dataset folder's parts are each read as ``parquet``.
    """
    if fmt == DATASET:
        raise ValueError("a dataset folder is read part by part, each as parquet")
    if fmt == PARQUET:
        return parquet_spec.select_sql(path, event_offset, check)
    return csv_spec.select_sql(path, event_offset,
                               check.schema if check else csv_spec.validate_header(path))


def count_rows(con: duckdb.DuckDBPyConnection, path: Path, fmt: str) -> int:
    """Data rows in the source: a newline count for a CSV, the footer for Parquet, and
    the listed parts' footers summed for a dataset folder."""
    if fmt == DATASET:
        return dataset_folder.count_rows(con, path)
    if fmt == PARQUET:
        return parquet_spec.count_rows(con, path)
    return csv_spec.count_data_rows(path)


def headroom_factor(settings: Settings, fmt: str, staged: bool) -> float:
    """Free disk needed, as a multiple of the source's size: the CSV rule of the preflight.

    A CSV compresses about eightfold into the archive, so the derived data are
    a fraction of it; a staged upload adds its own copy. The preflight
    (``space.required_bytes``) applies this factor to a CSV only. A Parquet file
    or a dataset folder is sized there by its own rule - the tables, the spill
    allowance and the archive copy unless it is referenced in place - and its
    branch here, ``parquet_headroom_factor``, is kept for callers written
    before that rule; a dataset folder is Parquet parts, sized by their sum.
    """
    if fmt in (PARQUET, DATASET):
        return settings.parquet_headroom_factor + (1.0 if staged else 0.0)
    return settings.disk_headroom_factor if staged else settings.local_headroom_factor
