"""Load a validated CSV or Parquet source, or a dataset folder, into the experiment's Parquet archive.

A file becomes one archive part. A dataset folder (``dataset_folder.py``)
becomes one archive part per listed part, every one written by the same
per-part writer, all or none: a failure removes every part the load had
written. One function, :func:`_archive_dataset_part`, brings one listed part
into the archive.

**Copied or referenced.** A Parquet file or a dataset folder in the drop folder
is *referenced* (``archive.should_reference``, :func:`is_referenced`): nothing
is written, and the part's manifest entry records where the source lies, its
size and a sampled digest, its footer's row count and the event range read
through the same typed projection a copy would have written. Everything else
- uploads, CSV files, Parquet files elsewhere - is copied into the archive as
before. A referenced source is never written to or deleted: every deletion
here goes through ``archive.unlink_owned``, which refuses any path outside the
experiment's archive directory.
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
from . import formats, parquet_spec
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
    """What one load added to the archive.

    ``parts`` is every archive file the load wrote, in order - the files a
    failure removes, and nothing else; a referenced load writes none, so it is
    empty. ``part`` is the first of them (None for a referenced load), kept for
    the callers that predate dataset folders. ``entries`` are the new manifest
    entries, copied or referenced.
    """

    rows: int
    part: Path | None
    event_range: tuple[int, int] | None
    manifest: archive.Manifest
    parts: list[Path] = field(default_factory=list)
    entries: list[archive.ArchivePart] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.parts and self.part is not None:
            self.parts = [self.part]

    @property
    def referenced(self) -> bool:
        """Whether the load referenced its source in place (and wrote no archive file)."""
        return bool(self.entries) and all(e.referenced for e in self.entries)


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


def _write_part(con, settings: Settings, name: str, path: Path, part: Path, fmt: str,
                check: SourceCheck | None, event_offset: int,
                schema: schemas.InputSchema) -> tuple[int, tuple[int, int] | None]:
    """Write the source into ``part``'s temporary file; return its row count and event range.

    The part is left as ``<part>.tmp``: :func:`_publish_part` renames it once the
    caller has made its last check. The event range is read inside the try, so a
    part whose range cannot be read is removed too (``archive.unlink_owned``,
    like every deletion of a part).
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
        archive.unlink_owned(settings, name, tmp)
        raise IngestError(f"DuckDB rejected {path.name}: {exc}") from exc
    incoming = (int(bounds[0]), int(bounds[1])) if bounds and bounds[0] is not None else None
    return rows, incoming


def _publish_part(part: Path, source: Path) -> None:
    os.replace(part.with_name(part.name + archive.TMP_SUFFIX), part)


def remove_parts(settings: Settings, name: str, parts: list[Path]) -> None:
    """Delete archive parts a load wrote and no manifest will list, with their temporary files.

    Through ``archive.unlink_owned``: a path outside ``name``'s archive
    directory - a source, whatever went wrong upstream - is refused and logged,
    never deleted.
    """
    for part in parts:
        archive.unlink_owned(settings, name, part)
        archive.unlink_owned(settings, name, part.with_name(part.name + archive.TMP_SUFFIX))


def is_referenced(settings: Settings, source: Path, fmt: str,
                  check: SourceCheck | None = None) -> bool:
    """Whether a load of ``source`` references it in place rather than copying it.

    ``archive.should_reference``, with a dataset folder's listed parts as its
    members when ``check`` carries them: every queue point and the load ask
    this one question, so the free-space check sizes what the load will do.
    """
    members = [part.path for part in check.dataset.parts] \
        if check is not None and check.dataset is not None else []
    return archive.should_reference(settings, source, fmt, members)


def _dataset_block(settings: Settings, check: SourceCheck) -> dict:
    """The manifest's ``source_dataset``; a folder read in place also records where it is.

    ``relpath`` is the folder itself, relative to the drop folder. A listed part may
    be a link inside the drop folder whose target lies in another folder, and a
    part's recorded path is its resolved target, so the folder's ``_manifest.json``
    is found from here, never from a part's path (``archive.reference_problems``).
    """
    block = check.dataset.source_block()
    if is_referenced(settings, check.dataset.root, formats.DATASET, check):
        relpath = archive.reference_relpath(settings, check.dataset.root)
        if relpath is not None:
            block["relpath"] = relpath
    return block


def _event_bounds(con, paths: list[Path], schema: schemas.InputSchema,
                  event_offset: int) -> tuple[int, int] | None:
    """The event range of referenced files, read through the projection a copy would write."""
    key = naming.quote(schema.event_key)
    select = parquet_spec.read_projection(paths, schema, event_offset, ordered=False)
    bounds = con.execute(f"SELECT min({key}), max({key}) FROM ({select})").fetchone()
    return (int(bounds[0]), int(bounds[1])) if bounds and bounds[0] is not None else None


def _reference_entry(con, settings: Settings, index: int, source: Path, schema,
                     event_offset: int, source_name: str, *, sha256: str | None = None,
                     listed_rows: int | None = None) -> archive.ArchivePart:
    """The manifest entry of a source referenced in place: nothing is written.

    The fingerprint (size, sampled digest, time) is taken first, from one open
    handle, so it describes the file the rows and the event range are then read
    from; the pipeline compares it again just before its commit. The rows are
    the footer's, which a copy would have written in full; the event range is
    read through the projection a copy would have written.
    """
    relpath = archive.reference_relpath(settings, source)
    if relpath is None:  # pragma: no cover - is_referenced asked the same question
        raise IngestError(f"{source_name} cannot be referenced in place: it is not inside the "
                          "drop folder.")
    try:
        print_ = archive.sample_fingerprint(source)
        rows = parquet_spec.count_rows(con, source)
        incoming = _event_bounds(con, [source], schema, event_offset)
    except duckdb.Error as exc:
        raise IngestError(f"DuckDB rejected {source_name}: {exc}") from exc
    if listed_rows is not None and rows != listed_rows:
        raise IngestError(
            f"{source_name} holds {rows:,} rows, but its manifest lists {listed_rows:,}.")
    return archive.new_part(
        file=archive.ref_file(index), rows=rows, size=0,
        source_name=source_name, source_bytes=print_["bytes"], event_offset=event_offset,
        event_range=incoming, duckdb_version=duckdb.__version__,
        source_format=formats.PARQUET,
        reference={"relpath": relpath, "digest": print_["digest"],
                   "mtime_ns": print_["mtime_ns"], "sha256": sha256},
    )


def _archive_dataset_part(con: duckdb.DuckDBPyConnection, part: Path | None, dataset, listed,
                          check: SourceCheck, *, settings: Settings, name: str,
                          reference: bool = False, index: int | None = None
                          ) -> archive.ArchivePart:
    """Bring one listed part of a dataset folder into the archive; return its entry.

    The one place a dataset part enters the archive. Copied (the default), it
    is written as ``part``, its rows read through the same SELECT a Parquet
    file's are, with event offset 0: the packer numbered the events, and the
    manifest's ranges are the folder's own. The rows written must be the rows
    the manifest lists, which the footer check has already matched.

    With ``reference`` the part is referenced in place instead, as part number
    ``index`` (``part`` is None): nothing is written, and its entry records its
    manifest SHA-256 beside its own fingerprint.
    """
    if reference:
        return _reference_entry(con, settings, int(index), listed.path, check.schema, 0,
                                dataset.part_source_name(listed), sha256=listed.sha256,
                                listed_rows=listed.rows)
    rows, incoming = _write_part(con, settings, name, listed.path, part, formats.PARQUET, check,
                                 0, check.schema)
    if rows != listed.rows:
        archive.unlink_owned(settings, name, part.with_name(part.name + archive.TMP_SUFFIX))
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

    A folder in the drop folder is referenced, every part of it ("referencing
    part k of n"); any other is copied ("copying part k of n"). Any failure - a
    refused part, a full disk, an interrupt - removes every part this call
    wrote, published or not, before it is raised again; a referenced folder
    has written none.
    """
    dataset = check.dataset
    total = len(dataset.parts)
    referenced = is_referenced(settings, dataset.root, formats.DATASET, check)
    verb = "referencing" if referenced else "copying"
    written: list[Path] = []
    entries: list[archive.ArchivePart] = []
    try:
        for offset, listed in enumerate(dataset.parts):
            progress("archive", check.schema.kind, f"{verb} part {offset + 1} of {total}",
                     offset / total)
            index = first_index + offset
            if referenced:
                log.info("Referencing %s in place as part %d of %d", listed.path, offset + 1,
                         total)
                entries.append(_archive_dataset_part(con, None, dataset, listed, check,
                                                     settings=settings, name=name,
                                                     reference=True, index=index))
                continue
            part = archive.part_path(settings, name, index)
            written.append(part)
            log.info("Archiving %s into %s (part %d of %d)", dataset.part_source_name(listed),
                     part, offset + 1, total)
            entries.append(_archive_dataset_part(con, part, dataset, listed, check,
                                                 settings=settings, name=name))
    except BaseException:
        remove_parts(settings, name, written)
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
                                    source_dataset=_dataset_block(settings, check))
        log.info("Staged %d part(s) of %s for the re-ingest of %s (job %s)", len(entries),
                 check.dataset.label, name, job_id)
        return LoadResult(rows=manifest.rows, part=written[0] if written else None,
                          parts=written, event_range=_event_range(entries), manifest=manifest,
                          entries=entries)
    index = archive.next_part_index(settings, name)
    manifest = archive.Manifest(schema.name, schema.version, job_id=job_id)
    if is_referenced(settings, path, fmt, check):
        log.info("Referencing %s in place (replacement, job %s)", path, job_id)
        entry = _reference_entry(con, settings, index, path, schema, event_offset,
                                 source_name or path.name)
        manifest.parts.append(entry)
        return LoadResult(rows=entry.rows, part=None, event_range=_event_range([entry]),
                          manifest=manifest, entries=[entry])
    part = archive.part_path(settings, name, index)
    log.info("Archiving %s into %s (replacement, job %s)", path.name, part, job_id)
    rows, incoming = _write_part(con, settings, name, path, part, fmt, check, event_offset, schema)
    _publish_part(part, path)
    try:
        manifest.parts.append(
            _part_entry(part, path, rows, incoming, source_name, event_offset, fmt))
    except BaseException:
        # The part is published but no manifest will ever list it: do not leave it
        # for the next boot to find.
        archive.unlink_owned(settings, name, part)
        raise
    return LoadResult(rows=rows, part=part, event_range=incoming, manifest=manifest,
                      entries=list(manifest.parts))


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


def _refuse_dataset_collision(dataset, existing, incoming, written: list[Path],
                              settings: Settings, name: str) -> None:
    """Refuse a dataset folder whose events overlap the experiment's; remove what it wrote."""
    if existing is None or incoming is None:
        return
    if incoming[0] <= existing[1] and existing[0] <= incoming[1]:
        remove_parts(settings, name, written)
        raise EventRangeCollisionError(
            f"The dataset folder {dataset.label} covers event numbers {incoming[0]}-{incoming[1]}, "
            f"which overlaps the {existing[0]}-{existing[1]} already in this experiment. "
            "Appending would merge distinct events, and a folder's parts keep the event numbers "
            "the packer gave them: ingest the folder into a new experiment instead.",
            existing_range=list(existing), incoming_range=list(incoming),
        )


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
    of n" (or "referencing part k of n", for a folder in the drop folder) before
    each. A failure part way removes every part this load wrote.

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
    # The manifest's ranges are known before any part is read, so a colliding append
    # is refused before a 100 GB folder is copied; the parts' own ranges are checked
    # again once written.
    _refuse_dataset_collision(dataset, existing, dataset.event_range(), [], settings, name)
    written, entries = _write_dataset(con, settings, name, check,
                                      archive.next_part_index(settings, name),
                                      progress or _no_progress)
    _refuse_dataset_collision(dataset, existing, _event_range(entries), written, settings, name)
    incoming = _event_range(entries)
    manifest.parts.extend(entries)
    if mode == MODE_CREATE_NEW:
        manifest.source_dataset = _dataset_block(settings, check)
    if commit:
        archive.write_manifest(settings, name, manifest)
    log.info("Archive %s: %d part(s) from %s (%s), %s rows; %d part(s), %s rows in total", name,
             len(entries), dataset.label, "referenced in place" if not written else "copied",
             f"{sum(e.rows for e in entries):,}", len(manifest.parts), f"{manifest.rows:,}")
    return LoadResult(rows=sum(e.rows for e in entries), part=written[0] if written else None,
                      parts=written, event_range=incoming, manifest=manifest, entries=entries)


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
    which columns need NaN read as undefined. A Parquet file in the drop folder
    is referenced instead (:func:`is_referenced`): no part is written, and its
    entry takes the rows from the footer and the event range from one column.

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
    index = archive.next_part_index(settings, name)
    if is_referenced(settings, path, fmt, check):
        log.info("Referencing %s in place (mode=%s)", path, mode)
        entry = _reference_entry(con, settings, index, path, schema, event_offset,
                                 source_name or path.name)
        if mode == MODE_APPEND:
            check_append_collision(manifest.event_range(), _event_range([entry]), event_offset)
        manifest.parts.append(entry)
        if commit:
            archive.write_manifest(settings, name, manifest)
        log.info("Archive %s: %s referenced in place, %s rows; %d part(s), %s rows in total",
                 name, entry.source_relpath, f"{entry.rows:,}", len(manifest.parts),
                 f"{manifest.rows:,}")
        return LoadResult(rows=entry.rows, part=None, event_range=_event_range([entry]),
                          manifest=manifest, entries=[entry])
    part = archive.part_path(settings, name, index)
    log.info("Archiving %s into %s (mode=%s)", path.name, part, mode)
    rows, incoming = _write_part(con, settings, name, path, part, fmt, check, event_offset, schema)
    if mode == MODE_APPEND:
        try:
            check_append_collision(manifest.event_range(), incoming, event_offset)
        except EventRangeCollisionError:
            archive.unlink_owned(settings, name, part.with_name(part.name + archive.TMP_SUFFIX))
            raise

    _publish_part(part, path)
    entry = _part_entry(part, path, rows, incoming, source_name, event_offset, fmt)
    manifest.parts.append(entry)
    if commit:
        archive.write_manifest(settings, name, manifest)
    log.info(
        "Archive %s: part %s holds %s rows (%s bytes); %d part(s), %s rows in total",
        name, part.name, f"{rows:,}", f"{part.stat().st_size:,}",
        len(manifest.parts), f"{manifest.rows:,}",
    )
    return LoadResult(rows=rows, part=part, event_range=incoming, manifest=manifest,
                      entries=[entry])
