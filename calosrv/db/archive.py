"""The immutable Parquet archive of every ingested CSV.

Ingest writes each validated, typed input file once, as a zstd-compressed
Parquet part under ``<data_dir>/archive/<experiment>/``. Everything derived -
the projection, per-event and preview tables - is built from those parts, and
the database itself never holds the 99-column raw rows.

Why a separate archive rather than a raw table inside the database:

* **Other processes can read it.** DuckDB lets a database file be held by one
  read-write process *or* several read-only ones, so while the server runs no
  notebook can open the database at all. Parquet parts are plain immutable
  files: DuckDB, Polars, pandas or pyarrow can read them beside the server.
* **Rebuilding a derived table reads only the columns it needs.** Adding a
  plane to the projection table re-reads a few Parquet columns instead of
  re-parsing 24 GB of CSV text.
* **The raw rows stay out of the buffer pool** the interactive queries share.

Each part is written with a bounded row group (100 000 rows, zstd level 3):
the Parquet writer buffers a row group per thread, so the bound caps the
writer's memory at roughly threads x 40 MB of 99-column rows, and the small
groups keep min/max statistics fine-grained for ``event_number`` pruning.

A part is written to ``*.parquet.tmp`` and renamed only once complete, and a
``manifest.json`` lists the committed parts - readers take the manifest, never
a directory glob, so a stray or half-written file can never enter a scan.

A re-ingest swaps the whole archive of a served experiment, so it cannot
overwrite ``manifest.json`` before the database commits. It writes
``manifest.json.next`` first, commits the transaction, and only then renames
the file over the manifest; :func:`reconcile` finishes or abandons whatever a
crash left between those steps, deciding by the ``job_id`` the registry row
and the ``.next`` file both carry.

A *dataset folder* (``ingest/dataset_folder.py``) becomes several parts of one
experiment, one per listed part. Each records ``<dataset>/<part file>`` as its
source name, which is how a manifest tells one source's parts from an
experiment assembled by appending files (:meth:`Manifest.source_count`), and
the manifest's ``source_dataset`` names the folder.

**Referenced parts.** A Parquet file or a dataset folder in the drop folder
(``CALOSRV_AUTO_INGEST_DIR``) is not copied: its manifest entry *references*
the source in place (:func:`should_reference`). A 10× dataset folder weighs
101-134 GB, no served query reads the archive, and a copy would double the
disk for the derive, the verify, the XGBoost pairing and a later rebuild
alone. Such an entry records where the source lies (``source_root``,
``source_relpath``), its size and a sampled digest, and its ``file`` is
``ref-NNNNN``: never a file name, so no helper that joins ``file`` to the
archive directory can name a source, and no glob of the directory finds it.
Every reader takes :func:`read_relation`, which reads a referenced part through
the same typed projection a copy would have written
(``parquet_spec.read_projection``). A referenced source is never copied,
deleted or modified: every deletion of a part goes through
:func:`unlink_owned`, which refuses any path outside the experiment's archive
directory. A source that changed or vanished after its ingest leaves the
experiment served from its tables; rebuild and append are refused until it is
re-ingested (:func:`reference_problems`, :func:`refuse_if_references_broken`).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import shutil
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings
from ..errors import ConflictError, IngestError, ValidationError
from ..fsutil import TMP_SUFFIX, atomic_write_text
from . import naming, schemas

log = logging.getLogger(__name__)

ARCHIVE_SUBDIR = "archive"
PART_PATTERN = "part-{:05d}.parquet"
#: The ``file`` of a referenced part: an index, never a file name (see the module docstring).
REF_PATTERN = "ref-{:05d}"
MANIFEST = "manifest.json"
#: The manifest a re-ingest has written but the database has not yet committed.
NEXT_MANIFEST = "manifest.json.next"
_PART_FILE = re.compile(r"^part-(\d+)\.parquet$")
_REF_FILE = re.compile(r"^ref-(\d+)$")

#: Rows per Parquet row group, and the zstd level. See the module docstring.
ROW_GROUP_SIZE = 100_000
COMPRESSION_LEVEL = 3

#: The ``source_root`` of a part referenced in the drop folder (``CALOSRV_AUTO_INGEST_DIR``).
SOURCE_ROOT_DROP_FOLDER = "drop_folder"
#: The source formats that are referenced rather than copied (``formats.PARQUET`` and
#: ``formats.DATASET``; this module imports nothing from the ingest package). A CSV is
#: always copied: the archive is its typed, compressed form, an eighth of its size.
REFERENCED_FORMATS = ("parquet", "dataset")
#: A dataset folder's own manifest (``dataset_folder.MANIFEST_NAME``).
DATASET_MANIFEST = "_manifest.json"
#: The first and the last this many bytes of a referenced file are what its digest covers:
#: a Parquet file's footer is at its end, so a re-packaged part changes the sample.
SAMPLE_BYTES = 1 << 20

#: The reference states of an Admin row (:func:`reference_state`).
REFERENCE_OK = "ok"
REFERENCE_CHANGED = "changed"
REFERENCE_MISSING = "missing"


@dataclass
class ArchivePart:
    file: str
    rows: int
    #: The part's file in the archive, in bytes; 0 for a referenced part, which has none.
    bytes: int
    source_name: str
    source_bytes: int
    event_offset: int
    event_min: int | None
    event_max: int | None
    written_at: str
    duckdb_version: str
    #: ``csv`` or ``parquet``. Defaulted, so manifests written before Parquet
    #: sources existed still load: every one of those parts came from a CSV.
    source_format: str = "csv"
    #: Read in place from its source instead of from a copy (the module docstring).
    #: Every field from here on is defaulted, and left out of :meth:`as_dict` while
    #: it has its default, so a manifest written before references existed loads
    #: and round-trips byte for byte.
    referenced: bool = False
    #: Which configured folder ``source_relpath`` is relative to: ``drop_folder``.
    source_root: str | None = None
    #: The source file, POSIX, relative to that folder.
    source_relpath: str | None = None
    #: A dataset part's SHA-256 as its folder's ``_manifest.json`` lists it.
    source_sha256: str | None = None
    #: BLAKE2b over the file's size and its first and last mebibyte (:func:`sample_fingerprint`).
    source_digest: str | None = None
    #: The file's modification time when it was read. Recorded for the log; it never
    #: decides a reference's state alone (a ``touch`` changes nothing that is read).
    source_mtime_ns: int | None = None

    def as_dict(self) -> dict[str, Any]:
        data = dict(self.__dict__)
        for key, default in _OPTIONAL_DEFAULTS.items():
            if data.get(key) is default:
                data.pop(key, None)
        return data


#: The fields :meth:`ArchivePart.as_dict` omits while they hold these defaults.
_OPTIONAL_DEFAULTS: dict[str, Any] = {
    "referenced": False, "source_root": None, "source_relpath": None, "source_sha256": None,
    "source_digest": None, "source_mtime_ns": None,
}


@dataclass
class Manifest:
    schema_name: str
    schema_version: int
    parts: list[ArchivePart] = field(default_factory=list)
    #: The ingest job whose data this manifest lists. Set only by a re-ingest,
    #: so that a crash between its commit and its rename can be told apart from
    #: one before it; every other manifest omits the key and reads back as None.
    job_id: str | None = None
    #: The packaged dataset folder the parts came from (``pack_hits.py``'s
    #: ``_manifest.json``: its name, rule and ``rebuild_check`` block), when they
    #: came from one. Omitted when None, like ``job_id``.
    source_dataset: dict[str, Any] | None = None

    @property
    def rows(self) -> int:
        return sum(p.rows for p in self.parts)

    def source_count(self) -> int:
        """How many sources the parts came from: a dataset folder's parts count once.

        Every part not from a dataset folder counts as a source of its own, even
        one appended twice from a file of the same name: each such part was a
        separate append, which is what a re-ingest refuses to collapse into one.
        """
        folders = {dataset_of(p.source_name) for p in self.parts} - {None}
        files = sum(1 for p in self.parts if dataset_of(p.source_name) is None)
        return len(folders) + files

    @property
    def bytes(self) -> int:
        """What the archive directory holds: the copied parts' files (a referenced part has none)."""
        return sum(p.bytes for p in self.parts)

    @property
    def read_bytes(self) -> int:
        """What a rebuild reads: the copied parts' files and the referenced sources."""
        return sum(p.source_bytes if p.referenced else p.bytes for p in self.parts)

    @property
    def referenced_parts(self) -> list[ArchivePart]:
        return [p for p in self.parts if p.referenced]

    def event_range(self) -> tuple[int, int] | None:
        lows = [p.event_min for p in self.parts if p.event_min is not None]
        highs = [p.event_max for p in self.parts if p.event_max is not None]
        if not lows or not highs:
            return None
        return min(lows), max(highs)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_name": self.schema_name,
            "schema_version": self.schema_version,
            "parts": [p.as_dict() for p in self.parts],
        }
        # Only when set, so a manifest written before re-ingest existed
        # round-trips byte for byte.
        if self.job_id is not None:
            data["job_id"] = self.job_id
        if self.source_dataset is not None:
            data["source_dataset"] = self.source_dataset
        return data


def dataset_of(source_name: str) -> str | None:
    """The dataset folder a part came from (``pion_10x`` for ``pion_10x/part-00003.parquet``).

    None for a part written from a single file, whose source name is a bare
    file name.
    """
    head, sep, tail = source_name.partition("/")
    return head if sep and head and tail else None


def relative_dir(name: str) -> str:
    """The archive directory relative to the data directory, as the registry stores it.

    Relative, so the same registry row is right inside the container
    (``/app/data``) and on the host (``./data``).
    """
    return f"{ARCHIVE_SUBDIR}/{naming.validate_experiment_name(name)}"


def archive_path(settings: Settings, name: str) -> Path:
    """The experiment's archive directory, guaranteed to sit inside ``archive_dir``."""
    root = settings.archive_dir.resolve()
    path = (root / naming.validate_experiment_name(name)).resolve()
    if path.parent != root:  # pragma: no cover - the name pattern forbids it
        raise ValueError(f"archive path {path} escapes {root}")
    return path


def _manifest_path(settings: Settings, name: str) -> Path:
    return archive_path(settings, name) / MANIFEST


def _next_path(settings: Settings, name: str) -> Path:
    return archive_path(settings, name) / NEXT_MANIFEST


def _parse_manifest(path: Path) -> Manifest:
    data = json.loads(path.read_text(encoding="utf-8"))
    job_id = data.get("job_id")
    source_dataset = data.get("source_dataset")
    return Manifest(
        schema_name=data["schema_name"],
        schema_version=int(data["schema_version"]),
        parts=[ArchivePart(**p) for p in data.get("parts", [])],
        job_id=str(job_id) if job_id is not None else None,
        source_dataset=dict(source_dataset) if isinstance(source_dataset, dict) else None,
    )


def read_manifest(settings: Settings, name: str) -> Manifest | None:
    path = _manifest_path(settings, name)
    if not path.is_file():
        return None
    return _parse_manifest(path)


def write_manifest(settings: Settings, name: str, manifest: Manifest) -> None:
    """Replace the manifest atomically, and durably: it is what readers trust."""
    atomic_write_text(
        _manifest_path(settings, name),
        json.dumps(manifest.as_dict(), indent=1, sort_keys=True),
    )


def write_next(settings: Settings, name: str, manifest: Manifest) -> None:
    """Write the manifest a re-ingest is about to commit, beside the committed one.

    Atomic and durable like :func:`write_manifest`, but under another name, so
    readers still take the old parts until :func:`commit_next`.
    """
    atomic_write_text(
        _next_path(settings, name),
        json.dumps(manifest.as_dict(), indent=1, sort_keys=True),
    )


def commit_next(settings: Settings, name: str) -> None:
    """Make the written ``manifest.json.next`` the manifest: one atomic rename."""
    os.replace(_next_path(settings, name), _manifest_path(settings, name))


def next_pending(settings: Settings, name: str) -> bool:
    """Whether a re-ingest of ``name`` has committed its tables but not yet its manifest.

    A ``manifest.json.next`` on disk while the server runs means the database
    holds the new data and ``manifest.json`` still lists the old part: the
    rename failed after COMMIT, and :func:`reconcile` finishes it at the next
    start. Until then nothing may derive from, or add to, that archive.
    """
    return _next_path(settings, name).exists()


def refuse_if_half_finished(settings: Settings, name: str) -> None:
    """Raise a ``ConflictError`` (409) while a re-ingest of ``name`` is half-finished."""
    if next_pending(settings, name):
        raise ConflictError(
            f"A re-ingest of {name!r} is half-finished; restart the server to complete it.",
            table_name=name)


def discard_next(settings: Settings, name: str) -> bool:
    """Remove an uncommitted ``manifest.json.next``. Returns whether there was one."""
    path = _next_path(settings, name)
    if not path.exists():
        return False
    path.unlink(missing_ok=True)
    return True


def _strictly_inside(root: Path, path: Path) -> bool:
    """Whether ``path`` lies below ``root`` (both resolved), and is not ``root`` itself."""
    return path != root and root in path.parents


def _resolved(path: Path | None) -> Path | None:
    if path is None:
        return None
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):
        return None


def reference_relpath(settings: Settings, path: Path) -> str | None:
    """``path`` relative to the drop folder (POSIX) when it may be referenced there; else None.

    The resolved path must lie strictly inside the resolved drop folder - so a
    ``..`` or a link leading out of it does not - and outside the data
    directory, the archive and the staging folder, whatever the configuration:
    a staged upload is deleted after its job, and an archive file is the
    archive's own.
    """
    drop = _resolved(settings.auto_ingest_dir)
    resolved = _resolved(path)
    if drop is None or resolved is None or not _strictly_inside(drop, resolved):
        return None
    for own in (settings.data_dir, settings.archive_dir, settings.staging_dir):
        held = _resolved(own)
        if held is not None and (resolved == held or _strictly_inside(held, resolved)):
            return None
    return resolved.relative_to(drop).as_posix()


def should_reference(settings: Settings, path: Path, fmt: str,
                     members: "list[Path] | tuple[Path, ...]" = ()) -> bool:
    """Whether a source is archived by reference instead of copied.

    A Parquet file or a dataset folder whose resolved path lies strictly inside
    the resolved drop folder (``CALOSRV_AUTO_INGEST_DIR``, when it is set) and
    outside the data directory: whatever route queued it - the drop-folder
    scan, Re-ingest or Retry, "Already on the server" or the command line.
    Uploads (staged into ``data/staging`` and deleted after the job), CSV files
    and Parquet files anywhere else are copied. ``members`` are a folder's
    listed part files: each must resolve inside the drop folder too, so a part
    that is a link leading out of it makes the whole folder copied.
    """
    if fmt not in REFERENCED_FORMATS or reference_relpath(settings, path) is None:
        return False
    return all(reference_relpath(settings, member) is not None for member in members)


def owned_paths(settings: Settings, name: str, manifest: "Manifest | None" = None) -> list[Path]:
    """The archive files of ``manifest``'s copied parts: the only part files that may be deleted.

    A referenced part has no file here and is never listed, so whatever a caller
    deletes from this list, it cannot be a source.
    """
    if manifest is None:
        manifest = read_manifest(settings, name)
    if manifest is None:
        return []
    root = archive_path(settings, name)
    return [root / part.file for part in manifest.parts if not part.referenced]


def reference_root(settings: Settings, part: ArchivePart) -> Path | None:
    """The configured folder a referenced part's ``source_relpath`` is relative to, if any."""
    if part.source_root == SOURCE_ROOT_DROP_FOLDER:
        return settings.auto_ingest_dir
    return None


def reference_path(settings: Settings, part: ArchivePart) -> Path | None:
    """The source file a referenced part reads, resolved and confined to its folder.

    None when the folder is not configured, or the recorded path resolves
    outside it (a link that now leads out). The file need not exist: whether it
    does is :func:`reference_problems`'s question.
    """
    root = _resolved(reference_root(settings, part))
    if root is None or not part.source_relpath:
        return None
    path = _resolved(root / part.source_relpath)
    if path is None or not _strictly_inside(root, path):
        return None
    return path


def read_paths(settings: Settings, name: str, manifest: "Manifest | None" = None) -> list[Path]:
    """Where each part of ``manifest`` (default: the committed one) is read from - never a glob.

    A copied part is its archive file; a referenced part its source, or, when
    that cannot be located, the path it was recorded under. Never delete
    through this list: :func:`owned_paths` is the deletable one.

    Passing a manifest lets an append derive and verify over its provisional
    part before the part is committed.
    """
    if manifest is None:
        manifest = read_manifest(settings, name)
    if manifest is None:
        return []
    root = archive_path(settings, name)
    paths = []
    for part in manifest.parts:
        if not part.referenced:
            paths.append(root / part.file)
            continue
        located = reference_path(settings, part)
        paths.append(located if located is not None else Path(part.source_relpath or part.file))
    return paths


#: The name every reader written before references used: the read paths.
part_paths = read_paths


def part_index(file: str) -> int | None:
    """The number in a part's ``file`` (``part-00003.parquet`` or ``ref-00003`` -> 3), or None."""
    found = _PART_FILE.match(file) or _REF_FILE.match(file)
    return int(found.group(1)) if found else None


def next_part_index(settings: Settings, name: str) -> int:
    """The index of the next part: one past the largest in the committed manifest.

    Not the part count. A re-ingest leaves a manifest whose one part is
    ``part-00001``, so counting would hand the next one ``part-00001`` again,
    the file the committed manifest still lists. A load of several parts takes
    this index and the ones after it, so none of them can be a committed file.
    Copied and referenced parts share the one sequence of indices; a
    referenced part's index is only read from its name, never acted on.
    """
    manifest = read_manifest(settings, name)
    indices = [i for i in (part_index(p.file) for p in manifest.parts) if i is not None] \
        if manifest else []
    if indices:
        return max(indices) + 1
    return len(manifest.parts) if manifest else 0


def part_path(settings: Settings, name: str, index: int) -> Path:
    """The archive path of part number ``index`` of ``name``."""
    return archive_path(settings, name) / PART_PATTERN.format(int(index))


def ref_file(index: int) -> str:
    """The ``file`` of referenced part number ``index``: ``ref-00003``, never a file name."""
    return REF_PATTERN.format(int(index))


def next_part_path(settings: Settings, name: str) -> Path:
    """The path of the next part (:func:`next_part_index`)."""
    return part_path(settings, name, next_part_index(settings, name))


def _literal(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _read_view(base: str, derived: tuple[tuple[str, str], ...], frames: Any | None) -> str:
    """``base`` with a v2 archive's derived and frame columns added (see :func:`relation_sql`)."""
    if derived:
        added = ", ".join(f"{sql} AS {naming.quote(name)}" for name, sql in derived)
        base = f"(SELECT *, {added} FROM {base})"
    if frames is None:
        return base
    added = ", ".join(f"{sql} AS {naming.quote(name)}" for name, sql in frames.columns)
    return f"(SELECT h.*, {added} FROM {base} h {frames.join})"


def _owned_scan(paths: list[Path]) -> str:
    listed = ", ".join(_literal(p) for p in paths)
    return f"read_parquet([{listed}], hive_partitioning = false, union_by_name = false)"


def relation_sql(paths: list[Path], derived: tuple[tuple[str, str], ...] = (),
                 frames: Any | None = None) -> str:
    """A ``read_parquet`` over explicit archive files: copied parts, and a load's own tmp part.

    An experiment's archive is read through :func:`read_relation`, which is
    this exactly while no part is referenced.

    With neither ``derived`` nor ``frames`` it is the stored columns exactly as
    written. A ``hits_all_models`` v2 archive stores fewer columns than the
    derive steps read, and gets them back here, by name:

    * ``derived``: ``(column, SQL over the stored columns)`` pairs, the
      schema's ``derived_on_read``, computed beside the stored columns before
      any join, so their SQL can name stored columns unqualified;
    * ``frames``: the six per-shower frame columns, rebuilt by
      ``ingest/frames.py`` from a per-derive table of the showers' entry points.
      It is that module's :class:`~calosrv.ingest.frames.FrameColumns` (passed
      in, so this module imports nothing from the ingest package): ``columns``
      are ``(name, expression)`` pairs over the hit alias ``h`` and the P0
      alias ``p``, and ``join`` is the ``LEFT JOIN ... p ON ...`` clause. Only
      for parts that do not store those columns: ``h.*`` would carry the
      stored ones too, under the same names.

    The result is a parenthesised subquery, usable wherever the bare
    ``read_parquet`` is: the stored columns first, in file order, then the
    derived ones, then the frame columns.
    """
    if not paths:
        raise ValueError("the archive has no committed parts")
    return _read_view(_owned_scan(paths), derived, frames)


def _runs(parts: list[ArchivePart]) -> list[list[ArchivePart]]:
    """Consecutive parts read by one scan: copied parts together, and a referenced
    source's parts together (one file, or one dataset folder at one event offset).

    One ``read_parquet`` per run keeps the manifest's order, and never lists two
    sources whose physical column types might differ in one scan.
    """
    runs: list[list[ArchivePart]] = []

    def key(part: ArchivePart) -> tuple:
        if not part.referenced:
            return ("owned",)
        return ("ref", dataset_of(part.source_name) or part.source_name, part.event_offset)

    for part in parts:
        if runs and key(runs[-1][-1]) == key(part):
            runs[-1].append(part)
        else:
            runs.append([part])
    return runs


def read_relation(settings: Settings, name: str, manifest: "Manifest | None" = None,
                  derived: tuple[tuple[str, str], ...] = (), frames: Any | None = None) -> str:
    """The archive of ``name`` as every reader reads it: one relation over every part.

    ``manifest`` defaults to the committed one; an append or a re-ingest passes
    its provisional one. Copied parts are read as written; a referenced part
    through ``parquet_spec.read_projection``, the typed projection a copy
    would have written (the pinned types, NaN and ``''`` read as NULL where
    the schema says so, −0.0 as +0.0 under ``normalise_zero``, the event
    offset, a standalone schema's row order). The runs are joined by
    ``UNION ALL`` in the manifest's order, and ``derived`` / ``frames`` - a v2
    archive's read view - go on top as :func:`relation_sql` adds them.

    While no part is referenced this is :func:`relation_sql` over the archive
    files, character for character. A referenced part whose folder is not
    configured, or whose path now leads out of it, raises a ``ConflictError``
    with the sentence of :func:`reference_sentence`.
    """
    if manifest is None:
        manifest = read_manifest(settings, name)
    parts = manifest.parts if manifest is not None else []
    if not parts:
        raise ValueError("the archive has no committed parts")
    root = archive_path(settings, name)
    if not any(p.referenced for p in parts):
        return relation_sql([root / p.file for p in parts], derived, frames)
    schema = schemas.get(manifest.schema_name, manifest.schema_version)
    if schema is None:
        raise ValueError(f"no input schema {manifest.schema_name} v{manifest.schema_version}")
    # Imported here: the ingest package imports this module, and this is the one read that
    # needs it.
    from ..ingest import parquet_spec

    scans = []
    for run in _runs(parts):
        if not run[0].referenced:
            scans.append(f"SELECT * FROM {_owned_scan([root / p.file for p in run])}")
            continue
        paths = []
        for part in run:
            located = reference_path(settings, part)
            if located is None:
                problems = reference_problems(settings, manifest)
                raise ConflictError(
                    reference_sentence(problems) if problems else
                    f"The referenced source {_label(part)} of {name!r} cannot be located.",
                    table_name=name)
            paths.append(located)
        scans.append(parquet_spec.read_projection(paths, schema, run[0].event_offset))
    base = f"({scans[0]})" if len(scans) == 1 else \
        "(" + " UNION ALL ".join(f"({scan})" for scan in scans) + ")"
    return _read_view(base, derived, frames)


def relation(settings: Settings, name: str) -> str:
    return read_relation(settings, name)


# ---------------------------------------------------------------- references --


#: Sampled digests already read, keyed by the file's identity and state:
#: ``(path, device, inode, size, mtime_ns, ctime_ns)``. Any write to a file moves
#: its mtime and its ctime, and no tool can set a ctime back, so a key that
#: matches is the file as it was read. Bounded: the oldest entries go first.
_DIGESTS: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()
_DIGESTS_MAX = 4096
_DIGESTS_LOCK = threading.Lock()


def sample_fingerprint(path: Path, *, cached: bool = False) -> dict[str, Any]:
    """``bytes``, ``mtime_ns`` and the sampled ``digest`` of a file, from one open handle.

    The digest is BLAKE2b (16 bytes, hex) over the size as eight little-endian
    bytes, then the first ``min(1 MiB, size)`` bytes, then the last
    ``min(1 MiB, size)``: two reads whatever the file weighs, and the second
    holds a Parquet file's footer, which every re-packaging rewrites. The
    source-file check (``source_state.fingerprint``) takes the same digest.

    ``cached=True`` returns the digest of an earlier read when the file's
    identity and state (``_DIGESTS``) are unchanged, without reading it again.
    Only the Admin view asks for it: it polls every 1.5 s while a job runs, and
    a 10× dataset folder has tens of parts. The checks that guard a rebuild,
    an append or a commit always read the file.
    """
    with Path(path).open("rb") as handle:
        status = os.fstat(handle.fileno())
        key = (str(path), status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns,
               status.st_ctime_ns)
        if cached:
            with _DIGESTS_LOCK:
                hit = _DIGESTS.get(key)
                if hit is not None:
                    _DIGESTS.move_to_end(key)
                    return dict(hit)
        size = status.st_size
        window = min(SAMPLE_BYTES, size)
        hasher = hashlib.blake2b(digest_size=16)
        hasher.update(size.to_bytes(8, "little"))
        hasher.update(handle.read(window))
        if size > SAMPLE_BYTES:
            handle.seek(size - window)
            hasher.update(handle.read(window))
    found = {"bytes": size, "mtime_ns": status.st_mtime_ns, "digest": hasher.hexdigest()}
    with _DIGESTS_LOCK:
        _DIGESTS[key] = found
        _DIGESTS.move_to_end(key)
        while len(_DIGESTS) > _DIGESTS_MAX:
            _DIGESTS.popitem(last=False)
    return dict(found)


def folder_manifest_digest(folder: Path) -> str:
    """The digest a dataset folder is identified by: BLAKE2b (16 bytes) of its ``_manifest.json``.

    ``dataset_folder.Dataset.manifest_digest``, which ``Manifest.source_dataset``
    records; computed here too, because this module imports nothing from the
    ingest package.
    """
    return hashlib.blake2b((Path(folder) / DATASET_MANIFEST).read_bytes(),
                           digest_size=16).hexdigest()


def _label(part: ArchivePart) -> str:
    """The source a part came from, as a sentence names it: ``pion_10x/`` or ``run7.parquet``."""
    folder = dataset_of(part.source_name)
    return f"{folder}/" if folder else part.source_name


@dataclass(frozen=True)
class ReferenceProblem:
    """One referenced source that cannot be read as it was ingested."""

    #: The source, as :func:`_label` names it.
    source: str
    #: ``missing`` or ``changed``.
    state: str
    #: What is wrong, in a phrase: ``part-00003.parquet differs``.
    reason: str


def _part_problem(settings: Settings, part: ArchivePart,
                  cached: bool = False) -> ReferenceProblem | None:
    label = _label(part)
    single = dataset_of(part.source_name) is None
    file = Path(part.source_relpath or part.source_name).name
    if reference_root(settings, part) is None:
        return ReferenceProblem(label, REFERENCE_MISSING,
                                "the drop folder is not configured (CALOSRV_AUTO_INGEST_DIR)")
    path = reference_path(settings, part)
    if path is None:
        return ReferenceProblem(label, REFERENCE_MISSING,
                                "it now leads out of the drop folder" if single
                                else f"{file} now leads out of the drop folder")
    try:
        found = sample_fingerprint(path, cached=cached)
    except FileNotFoundError:
        return ReferenceProblem(label, REFERENCE_MISSING,
                                "it is not in the drop folder" if single
                                else f"{file} is not in the drop folder")
    except OSError as exc:
        return ReferenceProblem(label, REFERENCE_MISSING,
                                f"it cannot be read ({exc.strerror or exc})" if single
                                else f"{file} cannot be read ({exc.strerror or exc})")
    if found["bytes"] != part.source_bytes or found["digest"] != part.source_digest:
        return ReferenceProblem(label, REFERENCE_CHANGED,
                                "its size or sampled content differs" if single
                                else f"{file} differs")
    return None


def _dataset_folder(settings: Settings, block: dict[str, Any],
                    part: ArchivePart) -> Path | None:
    """The referenced dataset folder whose ``_manifest.json`` identifies its parts.

    From ``source_dataset.relpath``, the folder itself: a listed part may be a link
    inside the drop folder to a file in another folder, and a part's recorded path
    is that target, whose folder holds no manifest. A manifest written before the
    folder was recorded falls back to the first part's folder. None when the folder
    is not configured or now leads out of the drop folder.
    """
    root = _resolved(reference_root(settings, part))
    relpath = block.get("relpath")
    if relpath and root is not None:
        folder = _resolved(root / relpath)
        return folder if folder is not None and _strictly_inside(root, folder) else None
    located = reference_path(settings, part)
    return located.parent if located is not None else None


def reference_problems(settings: Settings, manifest: "Manifest | None", *,
                       cached: bool = False) -> list[ReferenceProblem]:
    """Each referenced part of ``manifest`` that is missing, or no longer the file it recorded.

    A part has changed when its size or its sampled digest differs; its time is
    never consulted, so a ``touch`` or a copy of the same bytes changes
    nothing. For the dataset folder the manifest's ``source_dataset`` names,
    the folder's ``_manifest.json`` must also still have the digest recorded:
    a re-packaging is a new source even where a part's sample is unchanged.
    O(1) in the sources' size: a stat and two mebibytes per part, or a stat
    alone with ``cached`` while a part is unchanged (:func:`sample_fingerprint`).
    """
    if manifest is None:
        return []
    referenced = manifest.referenced_parts
    problems = [found for found in (_part_problem(settings, p, cached) for p in referenced)
                if found is not None]
    block = manifest.source_dataset or {}
    recorded = block.get("manifest_digest")
    folder_parts = [p for p in referenced if dataset_of(p.source_name) == block.get("name")]
    if recorded and folder_parts:
        label = f"{block.get('name')}/"
        folder = _dataset_folder(settings, block, folder_parts[0])
        if folder is not None:   # else the part's own problem already says why
            try:
                if folder_manifest_digest(folder) != recorded:
                    problems.append(ReferenceProblem(label, REFERENCE_CHANGED,
                                                     f"its {DATASET_MANIFEST} differs"))
            except FileNotFoundError:
                problems.append(ReferenceProblem(label, REFERENCE_MISSING,
                                                 f"its {DATASET_MANIFEST} is not there"))
            except OSError as exc:
                problems.append(ReferenceProblem(
                    label, REFERENCE_MISSING,
                    f"its {DATASET_MANIFEST} cannot be read ({exc.strerror or exc})"))
    return problems


def reference_sentence(problems: list[ReferenceProblem]) -> str:
    """The Admin sentence for broken references: what is wrong, what is served, what to do.

    One sentence per source and state, then what follows from them: the
    experiment is served from its tables as ingested, and Rebuild and Append
    are blocked until it is re-ingested.
    """
    grouped: dict[tuple[str, str], list[str]] = {}
    for problem in problems:
        grouped.setdefault((problem.source, problem.state), []).append(problem.reason)
    sentences = []
    for (source, state), reasons in grouped.items():
        unique = list(dict.fromkeys(reasons))
        what = ("is missing" if state == REFERENCE_MISSING else "changed after it was ingested")
        sentences.append(f"The referenced source {source} {what} ({'; '.join(unique)}).")
    if any(p.state == REFERENCE_CHANGED for p in problems):
        remedy = "Re-ingest it to read the new source."
    else:
        remedy = "Put the source back, or Re-ingest it from the source that replaces it."
    return (" ".join(sentences) + " The experiment is served from its tables as ingested; "
            f"{remedy} Rebuild and Append are blocked until then.")


def reference_state(settings: Settings, manifest: "Manifest | None",
                    problems: list[ReferenceProblem] | None = None) -> dict[str, Any] | None:
    """The Admin row's ``reference`` block, or None when no part is referenced.

    ``{parts, state, detail}``: how many parts are read in place, ``ok``,
    ``changed`` or ``missing`` (missing wins: nothing can be read from it), and
    a sentence.
    """
    if manifest is None or not manifest.referenced_parts:
        return None
    parts = manifest.referenced_parts
    if problems is None:
        # The Admin view polls this: an unchanged part is not read again.
        problems = reference_problems(settings, manifest, cached=True)
    if problems:
        state = (REFERENCE_MISSING if any(p.state == REFERENCE_MISSING for p in problems)
                 else REFERENCE_CHANGED)
        return {"parts": len(parts), "state": state, "detail": reference_sentence(problems)}
    sources = list(dict.fromkeys(_label(p) for p in parts))
    count = f"{len(parts)} part{'s' if len(parts) != 1 else ''}"
    return {"parts": len(parts), "state": REFERENCE_OK,
            "detail": (f"{count} of {', '.join(sources)} read in place from the drop folder, "
                       "unchanged since the ingest; the archive holds no copy.")}


def refuse_if_references_broken(settings: Settings, name: str, manifest: "Manifest | None",
                                action: str) -> None:
    """Raise a ``ConflictError`` (409) before a rebuild or an append that would read a broken source.

    ``action`` is ``rebuild`` or ``append``. Called before anything is written:
    the experiment stays served from its tables.
    """
    problems = reference_problems(settings, manifest)
    if not problems:
        return
    verb = {"rebuild": "rebuilt", "append": "appended to"}.get(action, action)
    raise ConflictError(
        f"Experiment {name!r} cannot be {verb}. {reference_sentence(problems)}",
        table_name=name, reference=reference_state(settings, manifest, problems))


def ensure_references_unchanged(settings: Settings, name: str, manifest: "Manifest | None",
                                while_doing: str,
                                outcome: str = "so nothing was committed") -> None:
    """Raise an ``IngestError`` when a referenced source changed since the load recorded it.

    The guard just before a commit: hf-sync can swap a file into place while an
    ingest reads it, and the tables would then mix two versions. ``while_doing``
    completes "changed while ..." (``"experiment 'x' was being ingested"``), and
    ``outcome`` says what the caller does about it.
    """
    problems = reference_problems(settings, manifest)
    if not problems:
        return
    grouped = list(dict.fromkeys(f"{p.source} ({p.reason})" for p in problems))
    raise IngestError(
        f"The referenced source {'; '.join(grouped)} changed while {while_doing}: the tables "
        f"derived from it would mix two versions of the data, {outcome}.",
        table_name=name)


# ----------------------------------------------------------------- deletion --


def unlink_owned(settings: Settings, name: str, path: Path) -> bool:
    """Delete ``path`` only when it resolves strictly inside ``name``'s archive directory.

    The one way an archive part (or its ``.tmp``) is deleted. Resolved first, so
    a ``..`` or a link leading out of the directory counts as outside; a
    directory is never deleted here. Anything else is refused: logged at ERROR,
    left alone, and False is returned. A file already gone is fine (True). An
    ``OSError`` from the deletion itself propagates, for the caller to report.
    """
    candidate = Path(path)
    try:
        root = archive_path(settings, name)
    except (ValueError, ValidationError):
        log.error("Refusing to delete %s: the archive of %r cannot be located", candidate, name)
        return False
    # Both the file and the folder holding it: a link inside the archive that leads out
    # resolves outside, and a link elsewhere that leads in lies outside.
    resolved = _resolved(candidate)
    parent = _resolved(candidate.parent)
    if (resolved is None or parent is None or not _strictly_inside(root, resolved)
            or not (parent == root or _strictly_inside(root, parent))):
        log.error("Refusing to delete %s: it is not inside the archive of %r (%s)",
                  candidate, name, root)
        return False
    if resolved.is_dir():
        log.error("Refusing to delete %s: it is a folder, not an archive part", candidate)
        return False
    candidate.unlink(missing_ok=True)
    return True


def copy_to_part_sql(select_sql: str, destination: Path) -> str:
    """``COPY (select) TO destination`` with the archive's pinned writer options."""
    return (
        f"COPY ({select_sql}) TO {_literal(destination)} "
        f"(FORMAT parquet, COMPRESSION zstd, COMPRESSION_LEVEL {COMPRESSION_LEVEL}, "
        f"ROW_GROUP_SIZE {ROW_GROUP_SIZE})"
    )


def new_part(
    *, file: str, rows: int, size: int, source_name: str, source_bytes: int,
    event_offset: int, event_range: tuple[int, int] | None, duckdb_version: str,
    source_format: str = "csv", reference: dict[str, Any] | None = None,
) -> ArchivePart:
    """A manifest entry. ``reference`` - ``{relpath, digest, mtime_ns, sha256}`` - makes it a
    referenced part read in place from the drop folder; ``file`` is then a :func:`ref_file`
    name and ``size`` 0."""
    extra: dict[str, Any] = {}
    if reference is not None:
        extra = {"referenced": True, "source_root": SOURCE_ROOT_DROP_FOLDER,
                 "source_relpath": reference["relpath"], "source_sha256": reference.get("sha256"),
                 "source_digest": reference["digest"],
                 "source_mtime_ns": int(reference["mtime_ns"])}
    return ArchivePart(
        file=file, rows=int(rows), bytes=int(size),
        source_name=source_name, source_bytes=int(source_bytes),
        event_offset=int(event_offset),
        event_min=event_range[0] if event_range else None,
        event_max=event_range[1] if event_range else None,
        written_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        duckdb_version=duckdb_version,
        source_format=source_format,
        **extra,
    )


def _experiment_dirs(root: Path) -> list[Path]:
    """The archive's experiment folders: real directories only, never a link to one.

    A link could lead to a source folder, and nothing below may touch a file
    outside the archive.
    """
    return sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())


def remove(settings: Settings, name: str) -> bool:
    """Delete an experiment's archive directory. Returns whether one existed.

    Only the directory itself: the copied parts and the manifest. A referenced
    source lies outside it and is untouched, and ``rmtree`` removes a link it
    meets without following it. A link in place of the directory is refused.
    """
    link = settings.archive_dir / naming.validate_experiment_name(name)
    if link.is_symlink():
        log.error("Refusing to remove the archive of %r: %s is a link, not the archive's folder",
                  name, link)
        return False
    path = archive_path(settings, name)
    if not path.exists():
        return False
    shutil.rmtree(path)
    log.info("Removed archive %s", path)
    return True


def sweep_tmp(settings: Settings) -> int:
    """Delete half-written parts left by an interrupted ingest: archive files only."""
    removed = 0
    root = settings.archive_dir
    if not root.is_dir():
        return 0
    for directory in _experiment_dirs(root):
        for path in sorted(directory.glob(f"*{TMP_SUFFIX}")):
            try:
                if unlink_owned(settings, directory.name, path):
                    removed += 1
            except (OSError, ValidationError):  # pragma: no cover
                log.warning("Could not remove stale archive file %s", path)
    if removed:
        log.warning("Removed %d incomplete archive file(s) from an interrupted ingest", removed)
    return removed


def reconcile(settings: Settings, records: list) -> list[str]:
    """Finish or abandon what an interrupted re-ingest left in the archives; run at boot.

    A re-ingest writes the new parts (one for a file, one per listed part for a
    dataset folder), then ``manifest.json.next``, then commits the database,
    then renames the manifest into place and deletes the old parts. A crash
    between any two of those steps - or between two of the new parts - leaves
    one of three states, told apart by the ``job_id`` that the ``.next`` file
    and the registry row both carry:

    * the ``.next`` names a job the registry does not (the transaction never
      committed): the ``.next`` is removed;
    * it names the registry's job (committed, rename not done): it is renamed
      over the manifest, rolling the archive forward to the data the tables hold;
    * the manifest is already the new one: the old part files are unlisted.

    Afterwards every ``part-*.parquet`` the committed manifest does not list is
    removed (through :func:`unlink_owned`, never a referenced source), which also clears the new parts of an abandoned re-ingest, however
    many it had written, and the provisional parts of an append that crashed
    (a half-written ``.tmp`` is :func:`sweep_tmp`'s). A folder whose manifest cannot
    be read is never touched. Returns what was done, one line each, all logged
    at WARNING.
    """
    root = settings.archive_dir
    if not root.is_dir():
        return []
    by_name = {record.table_name: record for record in records}
    actions: list[str] = []

    def note(message: str, *args: Any) -> None:
        log.warning(message, *args)
        actions.append(message % args)

    for directory in _experiment_dirs(root):
        name = directory.name
        pending = directory / NEXT_MANIFEST
        if pending.exists():
            record = by_name.get(name)
            try:
                wanted = _parse_manifest(pending).job_id
            except (OSError, ValueError, TypeError, KeyError):
                wanted = None
            current = (record.source_info or {}).get("job_id") if record is not None else None
            if wanted is not None and wanted == current:
                os.replace(pending, directory / MANIFEST)
                note("Archive %s: finished the re-ingest of job %s that the database had "
                     "committed (manifest.json.next became manifest.json)", name, wanted)
            else:
                pending.unlink(missing_ok=True)
                note("Archive %s: removed manifest.json.next of an uncommitted re-ingest", name)
        manifest_file = directory / MANIFEST
        if not manifest_file.is_file():
            continue
        try:
            listed = {part.file for part in _parse_manifest(manifest_file).parts}
        except (OSError, ValueError, TypeError, KeyError):
            log.warning("Archive %s: manifest.json cannot be read; its folder is left as it is", name)
            continue
        # Only the archive's own part files: a referenced part's ``ref-NNNNN`` names no file,
        # and unlink_owned refuses anything that resolves outside this folder.
        for stray in sorted(directory.glob("part-*.parquet")):
            if stray.name not in listed:
                try:
                    if not unlink_owned(settings, name, stray):
                        continue
                except (OSError, ValidationError):  # pragma: no cover
                    log.warning("Could not remove stray archive part %s", stray)
                    continue
                note("Archive %s: removed %s, which the manifest does not list", name, stray.name)
    return actions
