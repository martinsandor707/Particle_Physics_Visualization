"""Dataset folders: a packaged table as a folder of Parquet parts and the manifest that lists them.

``tools/pack_hits.py`` writes each 10× two-shower table as one folder::

    <dataset>/
        part-00000.parquet
        part-00001.parquet
        ...
        _manifest.json

The manifest names the schema and its version, and lists every part with its
rows, its event range, its size in bytes and its SHA-256, in event order. This
module reads it, checks it, and checks the parts against it; the loader
(``load.load_dataset``) then writes the parts into one experiment's archive,
and the pipeline derives and verifies once over all of them.

**The manifest is the only list of parts.** Nothing here globs the folder:
hf-sync never deletes, so a table packaged again with fewer parts can leave a
stale ``part-00017.parquet`` beside the listed ones, and a glob would ingest it.
A part file the manifest does not list is ignored; one it lists but that is
missing, or not of its listed size, makes the folder *incomplete*, which is
reported and never ingested. A part's name must match ``part-NNNNN.parquet``,
so a manifest can never point outside its own folder.

**Identity.** A folder is identified by the BLAKE2b digest of its manifest's
bytes (:attr:`Dataset.manifest_digest`). The manifest holds every part's
SHA-256, so any re-packaging changes it, and the digest costs one small read
whatever the parts weigh. The source-file check (``source_state.fingerprint``)
adds the listed parts' sizes to it, which is what tells a part still being
copied from a complete one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import duckdb

from ..db import schemas
from ..db.ddl import KIND_TWO_SHOWER
from ..db.naming import quote
from ..db.schemas import InputSchema
from ..errors import IngestError
from ..text import typographic
from . import parquet_spec
from .source_check import SourceCheck

#: The manifest's file name inside a dataset folder.
MANIFEST_NAME = "_manifest.json"

#: The only part names a manifest may list: no directory, no other suffix.
PART_NAME = re.compile(r"^part-\d{5}\.parquet$")

#: The format name a dataset folder is ingested under (``formats.DATASET``).
FORMAT = "dataset"

#: The layouts a dataset folder may hold. ``pack_hits.py`` writes only the
#: two-shower table, as v2 (69 columns) or, with ``--all-columns``, v1 (99).
_ACCEPTED = tuple(s for s in schemas.SCHEMAS if s.kind == KIND_TWO_SHOWER)


@dataclass(frozen=True)
class DatasetPart:
    """One part the manifest lists, with where it is on disk."""

    file: str
    path: Path
    rows: int
    bytes: int
    event_min: int
    event_max: int
    sha256: str | None


@dataclass
class Dataset:
    """A read and checked manifest. Nothing here says the parts are on disk: see :func:`presence`."""

    root: Path
    #: The folder's name, which the experiment is named after.
    name: str
    schema: InputSchema
    parts: tuple[DatasetPart, ...]
    rows: int
    events: int | None
    #: The listed parts' sizes, summed: what the folder weighs once complete.
    total_bytes: int
    manifest_digest: str
    #: The packer's comparison of the rebuilt frame columns with the producer's
    #: (``verify.report_frame_rebuild``); None when the manifest carries none.
    rebuild_check: dict[str, Any] | None
    #: The parsed manifest, as written.
    raw: dict[str, Any] = field(repr=False)

    @property
    def label(self) -> str:
        """How a sentence, a job and the registry name the folder: ``<dataset>/``."""
        return f"{self.name}/"

    def part_source_name(self, part: DatasetPart) -> str:
        """What an archive part copied from ``part`` records as its source: ``<dataset>/<file>``."""
        return f"{self.name}/{part.file}"

    def describe(self) -> str:
        """``2 parts, 0.2 MB, hits_all_models v2``: the folder in a parenthesis."""
        count = len(self.parts)
        return (f"{count} part{'s' if count != 1 else ''}, {size_text(self.total_bytes)}, "
                f"{self.schema.label}")

    def summary(self) -> dict[str, Any]:
        """The compact block an ingest report carries (``SourceCheck.as_dict``)."""
        return {
            "name": self.name,
            "parts": len(self.parts),
            "bytes": self.total_bytes,
            "rows": self.rows,
            "events": self.events,
            "manifest_digest": self.manifest_digest,
            "rebuild_check": self.rebuild_check,
        }

    def job_meta(self) -> dict[str, Any]:
        """What an ingest job is told about the folder it reads (``IngestJob.source_meta``)."""
        return {"kind": FORMAT, "parts": len(self.parts), "bytes": int(self.total_bytes),
                "schema": self.schema.label}

    def source_block(self) -> dict[str, Any]:
        """The archive manifest's ``source_dataset``: the folder its parts came from."""
        return {
            "name": self.name,
            "manifest_digest": self.manifest_digest,
            "rows": self.rows,
            "events": self.events,
            "parts": len(self.parts),
            "rebuild_check": self.rebuild_check,
        }

    def event_range(self) -> tuple[int, int]:
        return self.parts[0].event_min, self.parts[-1].event_max


def size_text(n_bytes: int) -> str:
    """A size for a sentence: GB from a gigabyte up, MB below, bytes under a megabyte."""
    if n_bytes >= 1_000_000_000:
        return f"{n_bytes / 1e9:.1f} GB"
    if n_bytes >= 1_000_000:
        return f"{n_bytes / 1e6:.1f} MB"
    if n_bytes >= 100_000:
        return f"{n_bytes / 1e6:.2f} MB"
    return f"{n_bytes:,} bytes"


def is_dataset_folder(path: Path) -> bool:
    """Whether ``path`` is a folder holding a ``_manifest.json``. Says nothing about its content."""
    try:
        return path.is_dir() and (path / MANIFEST_NAME).is_file()
    except OSError:
        return False


def _refuse(root: Path, rule: str, **extra: Any) -> IngestError:
    return IngestError(typographic(f"Dataset folder {root.name}/: {rule}"), **extra)


def _whole(value: Any) -> int | None:
    """``value`` as an int when it is one (a bool is not), else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


def _digest(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def read(path: Path) -> Dataset:
    """Read ``path/_manifest.json`` and check its structure; raises ``IngestError`` naming the rule.

    The rules: the manifest is a JSON object whose ``schema`` and
    ``schema_version`` name an accepted two-shower layout; it lists at least one
    part; every part's ``file`` is ``part-NNNNN.parquet`` and appears once, with
    whole non-negative ``rows`` and ``bytes`` and a whole ``event_min`` no
    greater than its ``event_max``; the parts' event ranges increase and do not
    overlap; and their rows add up to the manifest's ``rows``. The parts
    themselves are not opened: :func:`presence` and :func:`validate` do that.
    """
    root = Path(path)
    manifest = root / MANIFEST_NAME
    if not is_dataset_folder(root):
        raise _refuse(root, f"it holds no {MANIFEST_NAME}, so it is not a dataset folder.")
    try:
        data = manifest.read_bytes()
    except OSError as exc:
        raise _refuse(root, f"its {MANIFEST_NAME} could not be read ({exc}).") from exc
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _refuse(root, f"its {MANIFEST_NAME} is not valid JSON ({exc}).") from exc
    if not isinstance(raw, dict):
        raise _refuse(root, f"its {MANIFEST_NAME} is not a JSON object.")

    name, version = raw.get("schema"), _whole(raw.get("schema_version"))
    schema = schemas.get(name, version) if isinstance(name, str) and version is not None else None
    if schema is None or schema.kind != KIND_TWO_SHOWER:
        accepted = ", ".join(f"{s.name} v{s.version}" for s in _ACCEPTED)
        raise _refuse(
            root, f"the manifest names the schema {name!r} version {raw.get('schema_version')!r}, "
                  f"which is not an accepted two-shower layout ({accepted}).",
            found={"name": name, "version": raw.get("schema_version")})

    listed = raw.get("parts")
    if not isinstance(listed, list) or not listed:
        raise _refuse(root, "the manifest lists no parts.")
    parts: list[DatasetPart] = []
    seen: set[str] = set()
    for index, entry in enumerate(listed):
        if not isinstance(entry, dict):
            raise _refuse(root, f"entry {index} of the manifest's parts is not an object.")
        file = entry.get("file")
        if not isinstance(file, str) or not PART_NAME.match(file):
            raise _refuse(root, f"entry {index} of the manifest's parts names the file {file!r}; "
                                "a part must be named part-NNNNN.parquet, inside the folder itself.")
        if file in seen:
            raise _refuse(root, f"the manifest lists {file} twice.")
        seen.add(file)
        rows, size = _whole(entry.get("rows")), _whole(entry.get("bytes"))
        low, high = _whole(entry.get("event_min")), _whole(entry.get("event_max"))
        if rows is None or rows < 0 or size is None or size < 0:
            raise _refuse(root, f"{file} has no whole, non-negative rows and bytes in the manifest.")
        if low is None or high is None or low > high:
            raise _refuse(root, f"{file} has no event range in the manifest, or one whose first "
                                "event comes after its last.")
        sha = entry.get("sha256")
        parts.append(DatasetPart(file=file, path=root / file, rows=rows, bytes=size,
                                 event_min=low, event_max=high,
                                 sha256=sha if isinstance(sha, str) else None))

    for before, after in zip(parts, parts[1:]):
        if after.event_min <= before.event_max:
            raise _refuse(
                root, "the parts' event ranges must increase without overlapping: "
                      f"{after.file} (events {after.event_min} to {after.event_max}) begins at or "
                      f"before the last event of {before.file} (events {before.event_min} to "
                      f"{before.event_max}).")

    total_rows = sum(p.rows for p in parts)
    rows = _whole(raw.get("rows"))
    if rows is None or rows != total_rows:
        raise _refuse(root, f"its parts hold {total_rows:,} rows in all, but the manifest says "
                            f"{raw.get('rows')!r}.")
    events = _whole(raw.get("events"))
    check = raw.get("rebuild_check")
    return Dataset(
        root=root, name=root.name, schema=schema, parts=tuple(parts), rows=rows,
        events=events, total_bytes=sum(p.bytes for p in parts),
        manifest_digest=_digest(data),
        rebuild_check=check if isinstance(check, dict) and check else None,
        raw=raw,
    )


def presence(dataset: Dataset) -> tuple[int, int, list[str]]:
    """``(present, total, problems)``: the listed parts on disk at exactly their listed size.

    Only the listed parts are looked at, never the folder: an unlisted file is
    ignored, whatever its name. A part of another size is still being copied,
    or belongs to another packaging; either way the folder is incomplete.
    """
    present, problems = 0, []
    for part in dataset.parts:
        try:
            status = part.path.stat()
        except OSError:
            problems.append(f"{part.file} is missing")
            continue
        if not part.path.is_file():
            problems.append(f"{part.file} is not a file")
        elif status.st_size != part.bytes:
            problems.append(f"{part.file} is {status.st_size:,} of its {part.bytes:,} bytes")
        else:
            present += 1
    return present, len(dataset.parts), problems


def incomplete_text(present: int, total: int) -> str:
    """The one wording an incomplete folder is reported in, wherever it is reported."""
    return f"incomplete: {present} of {total} parts present"


def require_complete(dataset: Dataset) -> None:
    """Raise ``IngestError`` unless every listed part is on disk at its listed size."""
    present, total, problems = presence(dataset)
    if present < total:
        raise _refuse(dataset.root, f"{incomplete_text(present, total)} "
                                    f"({'; '.join(problems)}). It is ingested once complete.")


def newest_mtime_ns(dataset: Dataset) -> int:
    """The newest modification time of the manifest and the listed parts that exist."""
    newest = (dataset.root / MANIFEST_NAME).stat().st_mtime_ns
    for part in dataset.parts:
        try:
            newest = max(newest, part.path.stat().st_mtime_ns)
        except OSError:
            continue
    return newest


def _listed_files(data: bytes) -> list[str]:
    """The part names a manifest lists, read leniently: for a fingerprint, never for an ingest."""
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    listed = raw.get("parts") if isinstance(raw, dict) else None
    if not isinstance(listed, list):
        return []
    return [e["file"] for e in listed
            if isinstance(e, dict) and isinstance(e.get("file"), str) and PART_NAME.match(e["file"])]


def fingerprint(root: Path) -> dict[str, Any]:
    """``bytes``, ``mtime_ns`` and ``digest`` of a dataset folder: O(1) in the size of its data.

    ``bytes`` is the listed parts' sizes on disk, summed; ``mtime_ns`` the newest
    of the manifest's and theirs; ``digest`` a BLAKE2b (16 bytes, hex) over the
    manifest's length and bytes, then every listed part's name and size on disk
    (−1 when it is missing). The manifest carries each part's SHA-256, so any
    re-packaging changes the digest, and so does a part that is still being
    copied; no part is read. Never raises for a malformed manifest: it then
    lists no parts, and the digest still covers its bytes.
    """
    manifest = Path(root) / MANIFEST_NAME
    with manifest.open("rb") as handle:
        status = os.fstat(handle.fileno())
        data = handle.read()
    hasher = hashlib.blake2b(digest_size=16)
    hasher.update(len(data).to_bytes(8, "little"))
    hasher.update(data)
    total, newest = 0, status.st_mtime_ns
    for file in _listed_files(data):
        try:
            part = (Path(root) / file).stat()
            size = int(part.st_size)
            newest = max(newest, part.st_mtime_ns)
        except OSError:
            size = -1
        hasher.update(file.encode("utf-8") + b"\0")
        hasher.update(size.to_bytes(8, "little", signed=True))
        total += max(size, 0)
    return {"bytes": total, "mtime_ns": newest, "digest": hasher.hexdigest()}


def _footer_events(con: duckdb.DuckDBPyConnection, part: DatasetPart, key: str) -> tuple[int, int] | None:
    """The part's event range from its row-group statistics; a scan of the one column without them."""
    literal = "'" + str(part.path).replace("'", "''") + "'"
    row = con.execute(
        "SELECT min(TRY_CAST(stats_min_value AS BIGINT)), max(TRY_CAST(stats_max_value AS BIGINT)), "
        "count(*) FILTER (WHERE TRY_CAST(stats_min_value AS BIGINT) IS NULL "
        "OR TRY_CAST(stats_max_value AS BIGINT) IS NULL) "
        f"FROM parquet_metadata({literal}) WHERE path_in_schema = ?", [key],
    ).fetchone()
    if row is not None and row[0] is not None and not row[2]:
        return int(row[0]), int(row[1])
    # A writer that kept no statistics: one column, read once.
    row = con.execute(f"SELECT min({quote(key)}), max({quote(key)}) FROM read_parquet({literal})").fetchone()
    if row is None or row[0] is None:
        return None
    return int(row[0]), int(row[1])


def count_rows(con: duckdb.DuckDBPyConnection, path: Path) -> int:
    """Rows in the folder: the listed parts' footers, summed. No part is scanned."""
    dataset = read(path)
    return sum(parquet_spec.count_rows(con, part.path) for part in dataset.parts)


def validate(con: duckdb.DuckDBPyConnection, path: Path,
             progress: Callable[[int, int], None] | None = None) -> SourceCheck:
    """Check a dataset folder before anything is dropped or written; raises ``IngestError``.

    :func:`read` checks the manifest and :func:`require_complete` that every
    listed part is on disk at its listed size. Then, per part, the footer: its
    column names must be the manifest's schema, every type castable to the
    pinned one and every integer within its range (the Parquet file checks of
    ``parquet_spec``), its row count the manifest's, and its ``event_number``
    statistics inside the part's listed range. NaN in the undefined-separation
    columns is counted as for a file, so the loader reads it as NULL. A footer
    costs a few kilobytes, and only the integer and undefined-separation columns
    are read, so this takes seconds for a table of a billion rows.

    ``progress(k, n)`` is called before part ``k`` of ``n`` (from 1) is checked.
    """
    dataset = read(path)
    require_complete(dataset)
    schema = dataset.schema
    narrowed: list[str] = []
    nan_as_null: Counter[str] = Counter()
    ignored: set[str] = set()
    total = len(dataset.parts)
    for index, part in enumerate(dataset.parts, start=1):
        if progress is not None:
            progress(index, total)
        where = part.file
        try:
            found = parquet_spec.describe(con, part.path)
            index_columns = [n for n in found if parquet_spec._PANDAS_INDEX.match(n)]
            names = [n for n in found if n not in index_columns]
            detected = schemas.detect_names(where, names)
            if detected != schema:
                raise IngestError(
                    f"{where} holds the {detected.label} columns, but the manifest names "
                    f"{schema.label}.",
                    expected={"name": schema.name, "version": schema.version},
                    found={"name": detected.name, "version": detected.version})
            for column in parquet_spec._check_types(part.path, found, schema):
                if column not in narrowed:
                    narrowed.append(column)
            parquet_spec._check_integer_ranges(con, part.path, found, schema)
            nan_as_null.update(parquet_spec._count_nan(con, part.path, found, schema))
            ignored.update(index_columns)
            rows = parquet_spec.count_rows(con, part.path)
        except IngestError as exc:
            raise _refuse(dataset.root, exc.detail, **exc.extra) from exc
        if rows != part.rows:
            raise _refuse(dataset.root, f"{part.file} holds {rows:,} rows, but the manifest lists "
                                        f"{part.rows:,}.")
        bounds = _footer_events(con, part, schema.event_key)
        if bounds is not None and (bounds[0] < part.event_min or bounds[1] > part.event_max):
            raise _refuse(
                dataset.root, f"{part.file} holds events {bounds[0]} to {bounds[1]}, outside the "
                              f"range {part.event_min} to {part.event_max} the manifest lists for it.")

    # Notices report what the read changes, as a file's do; the folder itself is
    # described in the report's ``dataset`` block (``SourceCheck.as_dict``).
    notices: list[str] = []
    if narrowed:
        notices.append(
            f"{len(narrowed)} column(s) stored as DOUBLE were narrowed to the schema's "
            "32-bit REAL, rounding each value by at most 6 × 10⁻⁸ of itself: "
            f"{', '.join(narrowed)}.")
    if nan_as_null:
        notices.append(
            f"{sum(nan_as_null.values()):,} NaN value(s) in the undefined-separation columns "
            "were read as undefined (NULL): "
            + ", ".join(f"{c} ({n:,})" for c, n in nan_as_null.items()) + ".")
    if ignored:
        notices.append(f"pandas index column(s) ignored: {', '.join(sorted(ignored))}.")
    return SourceCheck(
        format=FORMAT, rows=dataset.rows, narrowed=narrowed, nan_as_null=dict(nan_as_null),
        notices=notices, schema=schema, dataset=dataset,
    )
