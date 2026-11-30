"""Load a validated CSV or Parquet source, or a dataset folder, into the experiment's Parquet archive.

A file becomes one archive part. A dataset folder (``dataset_folder.py``)
becomes one archive part per listed part, every one written by the same
per-part writer, all or none: a failure removes every part the load had
written. One function, :func:`_archive_dataset_part`, brings one listed part
into the archive, so a later release can reference the packaged part there
instead of copying it without touching the loop around it.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from ..config import Settings
from ..db import archive, naming, schemas
from ..db.ddl import drop_table
from ..errors import EventRangeCollisionError, IngestError
from . import formats
from .source_check import SourceCheck

log = logging.getLogger(__name__)

MODE_CREATE_NEW = "create_new"
MODE_APPEND = "append"
VALID_MODES = (MODE_CREATE_NEW, MODE_APPEND)


def _no_progress(_stage: str, _kind: str | None, _detail: str | None = None,
                 _fraction: float | None = None) -> None:
    return None


@dataclass
class LoadResult:
    """What one load wrote to the archive.

    ``part`` is the first (for a file, the only) part written, kept for the
    callers that predate dataset folders; ``parts`` is every one, in order.
    """

    rows: int
    part: Path
    event_range: tuple[int, int] | None
    manifest: archive.Manifest
    parts: list[Path] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.parts:
            self.parts = [self.part]


def check_append_collision(
    existing: tuple[int, int] | None,
    incoming: tuple[int, int] | None,
    event_offset: int = 0,
) -> None:
    """Reject an append whose event numbers overlap what is already there.

    Ported from ``calodash/ingest.py``, which enforces the same rule in the
    batch pipeline. Two files that each number their events from zero are the
    normal case, not an exotic one, and merging them fuses distinct physics
    events into one: every per-event aggregate downstream - reconstructed
    energy, hit multiplicity, the centroids - would then describe a chimera.

    The caller can override by supplying an explicit ``event_offset``, which
    shifts the incoming numbers clear of the existing range. ``incoming`` is the
    range *after* the requested ``event_offset``, so the suggestion adds the
    extra shift to it: it is the absolute offset to supply next time.
    """
    if incoming is None or existing is None:
        return
    lo_a, hi_a = existing
    lo_b, hi_b = incoming
    if lo_b <= hi_a and lo_a <= hi_b:
        suggested = int(event_offset) + (hi_a - lo_b + 1)
        raise EventRangeCollisionError(
            f"The incoming file covers event numbers {lo_b}-{hi_b}, which "
            f"overlaps the {lo_a}-{hi_a} already in this experiment. Appending "
            "would merge distinct events. Supply an event_offset of at least "
            f"{suggested} to shift the incoming events clear, or upload "
            "into a new table instead.",
            existing_range=[lo_a, hi_a],
            incoming_range=[lo_b, hi_b],
            suggested_offset=suggested,
        )


def check_append_schema(name: str, manifest: archive.Manifest, schema: schemas.InputSchema) -> None:
    """Refuse an append whose file is not the schema the experiment's archive holds."""
    if (manifest.schema_name, manifest.schema_version) == (schema.name, schema.version):
        return
    held = schemas.get(manifest.schema_name, manifest.schema_version)
    held_label = held.label if held else f"{manifest.schema_name} v{manifest.schema_version}"
    raise IngestError(
        f"Cannot append a {schema.label} file to experiment {name!r}: its archive holds "
        f"the {held_label} schema.",
        expected={"name": manifest.schema_name, "version": manifest.schema_version},
        found={"name": schema.name, "version": schema.version},
    )


def _write_part(con, path: Path, part: Path, fmt: str, check: SourceCheck | None,
                event_offset: int, schema: schemas.InputSchema) -> tuple[int, tuple[int, int] | None]:
    """Write the source into ``part``'s temporary file; return its row count and event range.

    The part is left as ``<part>.tmp``: :func:`_publish_part` renames it once the
    caller has made its last check. The event range is read inside the try, so a
    part whose range cannot be read is removed too.
    """
    tmp = part.with_name(part.name + archive.TMP_SUFFIX)
    key = naming.quote(schema.event_key)
    try:
        written = con.execute(
            archive.copy_to_part_sql(formats.select_sql(path, fmt, event_offset, check), tmp)
        ).fetchone()
        rows = int(written[0]) if written and written[0] is not None else int(
            con.execute(f"SELECT count(*) FROM {archive.relation_sql([tmp])}").fetchone()[0]
        )
        bounds = con.execute(
            f"SELECT min({key}), max({key}) FROM {archive.relation_sql([tmp])}"
        ).fetchone()
    except duckdb.Error as exc:
        tmp.unlink(missing_ok=True)
        raise IngestError(f"DuckDB rejected {path.name}: {exc}") from exc
    incoming = (int(bounds[0]), int(bounds[1])) if bounds and bounds[0] is not None else None
    return rows, incoming


def _publish_part(part: Path, source: Path) -> None:
    os.replace(part.with_name(part.name + archive.TMP_SUFFIX), part)


def remove_parts(parts: list[Path]) -> None:
    """Delete archive parts a load wrote and no manifest will list, with their temporary files."""
    for part in parts:
        part.unlink(missing_ok=True)
        part.with_name(part.name + archive.TMP_SUFFIX).unlink(missing_ok=True)


def _archive_dataset_part(con: duckdb.DuckDBPyConnection, part: Path, dataset, listed,
                          check: SourceCheck) -> archive.ArchivePart:
    """Write one listed part of a dataset folder into the archive as ``part``; return its entry.

    The one place a dataset part enters the archive. Its rows are read through
    the same SELECT a Parquet file's are, with event offset 0: the packer
    numbered the events, and the manifest's ranges are the folder's own. The
    rows written must be the rows the manifest lists, which the footer check
    has already matched.
    """
    rows, incoming = _write_part(con, listed.path, part, formats.PARQUET, check, 0, check.schema)
    if rows != listed.rows:
        part.with_name(part.name + archive.TMP_SUFFIX).unlink(missing_ok=True)
        raise IngestError(
            f"{dataset.part_source_name(listed)} wrote {rows:,} rows to the archive, but its "
            f"manifest lists {listed.rows:,}.")
    _publish_part(part, listed.path)
    return archive.new_part(
        file=part.name, rows=rows, size=part.stat().st_size,
        source_name=dataset.part_source_name(listed), source_bytes=listed.bytes,
        event_offset=0, event_range=incoming, duckdb_version=duckdb.__version__,
        source_format=formats.PARQUET,
    )


def _write_dataset(
    con: duckdb.DuckDBPyConnection, settings: Settings, name: str, check: SourceCheck,
    first_index: int, progress: Callable[..., None],
) -> tuple[list[Path], list[archive.ArchivePart]]:
    """Every listed part of the folder, as archive parts from ``first_index`` on: all or none.

    Any failure - a refused part, a full disk, an interrupt - removes every part
    this call wrote, published or not, before it is raised again.
    """
    dataset = check.dataset
    total = len(dataset.parts)
    written: list[Path] = []
    entries: list[archive.ArchivePart] = []
    try:
        for offset, listed in enumerate(dataset.parts):
            progress("archive", check.schema.kind, f"copying part {offset + 1} of {total}",
                     offset / total)
            part = archive.part_path(settings, name, first_index + offset)
            written.append(part)
            log.info("Archiving %s into %s (part %d of %d)", dataset.part_source_name(listed),
                     part, offset + 1, total)
            entries.append(_archive_dataset_part(con, part, dataset, listed, check))
    except BaseException:
        remove_parts(written)
        raise
    return written, entries


def _event_range(entries: list[archive.ArchivePart]) -> tuple[int, int] | None:
    lows = [e.event_min for e in entries if e.event_min is not None]
    highs = [e.event_max for e in entries if e.event_max is not None]
    return (min(lows), max(highs)) if lows and highs else None


def _part_entry(part: Path, source: Path, rows: int, incoming, source_name: str | None,
                event_offset: int, fmt: str) -> archive.ArchivePart:
    return archive.new_part(
        file=part.name, rows=rows, size=part.stat().st_size,
        source_name=source_name or source.name, source_bytes=source.stat().st_size,
        event_offset=event_offset, event_range=incoming,
        duckdb_version=duckdb.__version__, source_format=fmt,
    )


def stage_replacement(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    path: Path,
    *,
    fmt: str,
    check: SourceCheck,
    job_id: str,
    event_offset: int = 0,
    source_name: str | None = None,
    progress: Callable[..., None] | None = None,
) -> LoadResult:
    """Write ``path`` as new parts beside the committed ones, to replace the archive atomically.

    Nothing is dropped and nothing is committed: the committed ``manifest.json``
    still lists the old parts, which stay on disk, and readers never see the
    new ones. The returned in-memory manifest lists **only** the new parts and
    carries ``job_id``; :func:`calosrv.ingest.pipeline.reingest_atomic` derives
    over it inside a transaction and writes it as ``manifest.json.next`` just
    before the commit. A file is one new part; a dataset folder one per listed
    part. Their indices start one past the committed manifest's largest
    (``archive.next_part_index``), so none can overwrite an old file.
    """
    if event_offset < 0:
        raise IngestError(f"event_offset must be zero or positive; got {event_offset}.")
    schema = check.schema
    archive.archive_path(settings, name).mkdir(parents=True, exist_ok=True)
    if fmt == formats.DATASET:
        written, entries = _write_dataset(con, settings, name, check,
                                          archive.next_part_index(settings, name),
                                          progress or _no_progress)
        manifest = archive.Manifest(schema.name, schema.version, parts=entries, job_id=job_id,
                                    source_dataset=check.dataset.source_block())
        log.info("Staged %d part(s) of %s for the re-ingest of %s (job %s)", len(written),
                 check.dataset.label, name, job_id)
        return LoadResult(rows=manifest.rows, part=written[0], parts=written,
                          event_range=_event_range(entries), manifest=manifest)
    part = archive.next_part_path(settings, name)
    log.info("Archiving %s into %s (replacement, job %s)", path.name, part, job_id)
    rows, incoming = _write_part(con, path, part, fmt, check, event_offset, schema)
    _publish_part(part, path)
    manifest = archive.Manifest(schema.name, schema.version, job_id=job_id)
    try:
        manifest.parts.append(
            _part_entry(part, path, rows, incoming, source_name, event_offset, fmt))
    except BaseException:
        # The part is published but no manifest will ever list it: do not leave it
        # for the next boot to find.
        part.unlink(missing_ok=True)
        raise
    return LoadResult(rows=rows, part=part, event_range=incoming, manifest=manifest)


def _prepare(con: duckdb.DuckDBPyConnection, settings: Settings, name: str, mode: str,
             schema: schemas.InputSchema) -> archive.Manifest:
    """The manifest a load adds to: a fresh one after dropping everything, or the committed one."""
    if mode not in VALID_MODES:
        raise IngestError(
            f"Unknown upload mode {mode!r}; expected one of {', '.join(VALID_MODES)}."
        )
    if mode == MODE_CREATE_NEW:
        for table in naming.all_tables(name):
            con.execute(drop_table(table))
        archive.remove(settings, name)
        return archive.Manifest(schema.name, schema.version)
    archive.refuse_if_half_finished(settings, name)
    manifest = archive.read_manifest(settings, name)
    if manifest is None or not manifest.parts:
        raise IngestError(
            f"Cannot append to experiment {name!r}: its archive is missing. "
            "Re-ingest it with create_new first."
        )
    check_append_schema(name, manifest, schema)
    return manifest


def load_dataset(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    dataset,
    *,
    check: SourceCheck,
    mode: str = MODE_CREATE_NEW,
    progress: Callable[..., None] | None = None,
    commit: bool = True,
) -> LoadResult:
    """Write every listed part of a checked dataset folder into the archive, all or none.

    ``dataset`` is ``check.dataset``, the folder :func:`formats.validate` checked.
    Each part goes through the per-part writer with event offset 0 and records
    ``<dataset>/<part file>`` as its source; ``progress`` hears "copying part k
    of n" before each. A failure part way removes every part this load wrote.

    ``create_new`` drops the experiment first, like a file's load, and the
    manifest's ``source_dataset`` then names the folder. ``append`` adds the
    folder's parts after the experiment's own, refused when their event numbers
    overlap; the experiment keeps the ``source_dataset`` (or none) it had,
    because it was not made from this folder. ``commit=False`` leaves the
    written manifest alone, as :func:`load_source` does.
    """
    if dataset is not check.dataset:
        raise ValueError("load_dataset takes the dataset its check carries")
    schema = check.schema
    manifest = _prepare(con, settings, name, mode, schema)
    root = archive.archive_path(settings, name)
    root.mkdir(parents=True, exist_ok=True)
    existing = manifest.event_range() if mode == MODE_APPEND else None
    written, entries = _write_dataset(con, settings, name, check,
                                      archive.next_part_index(settings, name),
                                      progress or _no_progress)
    incoming = _event_range(entries)
    if mode == MODE_APPEND and existing is not None and incoming is not None \
            and incoming[0] <= existing[1] and existing[0] <= incoming[1]:
        remove_parts(written)
        raise EventRangeCollisionError(
            f"The dataset folder {dataset.label} covers event numbers {incoming[0]}-{incoming[1]}, "
            f"which overlaps the {existing[0]}-{existing[1]} already in this experiment. "
            "Appending would merge distinct events, and a folder's parts keep the event numbers "
            "the packer gave them: ingest the folder into a new experiment instead.",
            existing_range=list(existing), incoming_range=list(incoming),
        )
    manifest.parts.extend(entries)
    if mode == MODE_CREATE_NEW:
        manifest.source_dataset = dataset.source_block()
    if commit:
        archive.write_manifest(settings, name, manifest)
    log.info("Archive %s: %d part(s) from %s, %s rows; %d part(s), %s rows in total", name,
             len(written), dataset.label, f"{sum(e.rows for e in entries):,}",
             len(manifest.parts), f"{manifest.rows:,}")
    return LoadResult(rows=sum(e.rows for e in entries), part=written[0], parts=written,
                      event_range=incoming, manifest=manifest)


def load_source(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    path: Path,
    *,
    fmt: str = formats.CSV,
    check: SourceCheck | None = None,
    mode: str = MODE_CREATE_NEW,
    event_offset: int = 0,
    source_name: str | None = None,
    commit: bool = True,
    progress: Callable[..., None] | None = None,
) -> LoadResult:
    """Commit ``path`` - already validated as ``fmt`` - to the archive as one new part.

    A dataset folder (``fmt`` ``dataset``) is handed to :func:`load_dataset`
    and becomes one part per listed part; it takes no event offset.

    ``create_new`` drops the experiment's derived tables - including a legacy
    ``hit_<name>`` table from the retired v37 schema - and its archive first.
    ``append`` adds a part after checking the event ranges do not collide.

    The source is read exactly once, straight into the part, whatever its
    format; the event range is then read from the part's statistics, not from a
    second pass over the source. ``check`` is the pre-flight result, which says
    which columns need NaN read as undefined.

    ``commit=False`` leaves the part out of the written manifest: the returned
    in-memory manifest lists it, so an append can derive and verify over it and
    commit only on success (``archive.write_manifest``), or discard it.
    Readers take the committed manifest and never glob, so an uncommitted part
    is invisible, and the next append's part replaces it.
    """
    if event_offset < 0:
        raise IngestError(f"event_offset must be zero or positive; got {event_offset}.")
    if fmt == formats.DATASET:
        if check is None or check.dataset is None:
            raise IngestError("A dataset folder is loaded only after its check.")
        if event_offset:
            raise IngestError(
                f"A dataset folder keeps the event numbers its parts carry; an event_offset "
                f"({event_offset}) is not applied to {check.dataset.label}.")
        return load_dataset(con, settings, name, check.dataset, check=check, mode=mode,
                            progress=progress, commit=commit)
    root = archive.archive_path(settings, name)
    schema = check.schema if check is not None else schemas.DEFAULT
    manifest = _prepare(con, settings, name, mode, schema)

    root.mkdir(parents=True, exist_ok=True)
    part = archive.next_part_path(settings, name)
    log.info("Archiving %s into %s (mode=%s)", path.name, part, mode)
    rows, incoming = _write_part(con, path, part, fmt, check, event_offset, schema)
    if mode == MODE_APPEND:
        try:
            check_append_collision(manifest.event_range(), incoming, event_offset)
        except EventRangeCollisionError:
            part.with_name(part.name + archive.TMP_SUFFIX).unlink(missing_ok=True)
            raise

    _publish_part(part, path)
    manifest.parts.append(_part_entry(part, path, rows, incoming, source_name, event_offset, fmt))
    if commit:
        archive.write_manifest(settings, name, manifest)
    log.info(
        "Archive %s: part %s holds %s rows (%s bytes); %d part(s), %s rows in total",
        name, part.name, f"{rows:,}", f"{part.stat().st_size:,}",
        len(manifest.parts), f"{manifest.rows:,}",
    )
    return LoadResult(rows=rows, part=part, event_range=incoming, manifest=manifest)
