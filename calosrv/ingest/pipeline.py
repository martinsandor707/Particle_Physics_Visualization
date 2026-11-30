"""The one ingest pipeline: CSV, Parquet or a dataset folder -> Parquet archive -> derived tables -> checks.

Before this module the same eleven steps were written out three times - in the
background job, in the command-line tool and in the test fixture - and kept in
step by hand. They now all call :func:`run_ingest`; :func:`rebuild` re-derives
every table from an existing archive without reading any source file, and
:func:`rebuild_atomic` does so inside one transaction, so readers keep the old
tables until the new ones have verified. :func:`reingest_atomic` is the same
transaction around a *replacement* of the archive: the source file of a ready
experiment changed on disk, and the experiment stays served from its previous
data until the new tables and the new archive part have verified.

Which tables are derived, and how they are checked, depends on the input
schema's kind; ``recipes.py`` holds one recipe per kind.

A *dataset folder* (``dataset_folder.py``) is one source of many parts: every
part is written to the archive first, then the tables are derived and verified
**once** over all of them, so a table of sixteen parts costs sixteen part
copies and one derive, not one derive per part. A failure discards every new
part at once. The stages a job shows are the kind's own (``recipes.stages``),
opened by ``validate`` and closed by ``commit``.

Every stage records its wall time, the process's peak RSS so far, DuckDB's
buffer-managed memory and its spill-file size, so the report shows which stage
set the peak - the measurement the ingest memory budget is judged on.

**Referenced sources.** A drop-folder Parquet file or dataset folder is read in
place (``load.is_referenced``), never copied, deleted or modified. Its manifest
entries record a fingerprint when the load takes them, and every path that
commits - :func:`run_ingest`, :func:`reingest_atomic`, :func:`rebuild_atomic`
- compares it again just before its commit, so a file hf-sync swapped into
place mid-ingest fails the job instead of leaving tables that mix two versions.
A rebuild or an append of an experiment whose references are broken is
refused before anything is written (``archive.refuse_if_references_broken``),
and every deletion of an archive part goes through ``archive.unlink_owned``.

**Free space.** The worker repeats the queue points' preflight
(``space.check``) before its first write, whatever ``check_space`` says.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from pathlib import Path

import duckdb

from ..config import Settings
from ..db import archive, catalog, naming, registry, schemas
from ..db.ddl import KIND_TWO_SHOWER, drop_table
from ..errors import ExperimentExistsError, IngestError
from . import formats, load, recipes, source_state, space
from .recipes import DeriveContext
from .result import IngestResult, _Stopwatch
from .source_check import SourceCheck

log = logging.getLogger(__name__)

#: The two-shower stage table, kept under its old name for the job store's
#: callers; ``recipes.stages(kind)`` gives every kind's.
STAGES: tuple[tuple[str, str, float], ...] = recipes.STAGES_BY_KIND[KIND_TWO_SHOWER]

__all__ = ["STAGES", "IngestResult", "ReingestCommittedError", "run_ingest", "rebuild",
           "rebuild_atomic", "reingest_atomic", "ensure_unchanged_since"]


class ReingestCommittedError(IngestError):
    """A re-ingest whose database transaction committed, but whose manifest rename did not.

    Not a rollback: the tables, the registry row and the cache hold the new
    data. ``manifest.json.next`` is on disk and ``archive.reconcile`` rolls it
    forward at the next start, because the registry row carries its ``job_id``.
    Until then nothing may be rebuilt from the archive, which still lists the
    old part.
    """

    def __init__(self, name: str, cause: BaseException) -> None:
        super().__init__(
            f"The new data of {name!r} are committed, but its archive manifest could not be "
            f"switched ({cause}): the server completes it at its next start. Do not rebuild or "
            "append to it before then.",
            table_name=name)


#: What ``reingest_atomic`` takes when its caller names no source job: the check is skipped.
UNCHECKED: object = object()

CHANGED_SINCE = ("Experiment {name!r} changed since the re-ingest was requested; "
                 "nothing was done.")


def ensure_unchanged_since(
    existing: registry.ExperimentRecord | None, name: str, expected_job_id: object,
    *, status: str | None = None,
) -> None:
    """Refuse, before touching anything, a row that is not the one the request was made against.

    The route judged the experiment (its status, its source file) when it queued
    the job, and the worker runs later; an upload with Replace, or another job,
    can have rewritten the row in between. ``expected_job_id`` is the ``job_id``
    of the row's source record then (None for a row recorded before source
    tracking); ``status``, when given, is the status it must still have (a retry
    needs ``failed``). ``UNCHECKED`` skips the test.
    """
    if expected_job_id is UNCHECKED:
        return
    current = (existing.source_info or {}).get("job_id") if existing is not None else None
    if (existing is None or (status is not None and existing.status != status)
            or current != expected_job_id):
        raise IngestError(CHANGED_SINCE.format(name=name), table_name=name)


def _no_progress(_stage: str, _kind: str | None, _detail: str | None = None,
                 _fraction: float | None = None) -> None:
    return None


def _validated(con: duckdb.DuckDBPyConnection, source: Path, source_name: str,
               progress: Callable[..., None]) -> tuple[str, SourceCheck]:
    """Detect the source's format and check it, reporting the ``validate`` stage.

    A dataset folder reports each part it checks ("checking part 3 of 16"); a
    file is one step. The kind is not known before the check, so the stage is
    reported without one.
    """
    fmt = formats.detect_format(source)
    progress("validate", None, f"checking {source_name}", 0.0)

    def part(index: int, total: int) -> None:
        progress("validate", None, f"checking part {index} of {total}", (index - 1) / total)

    return fmt, formats.validate(con, source, fmt, progress=part)


def default_source_name(source: Path) -> str:
    """How a source is named when its caller names it not: a file's name, a folder's ``<name>/``."""
    return f"{source.name}/" if source.is_dir() else source.name


def _derive(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    record: registry.ExperimentRecord,
    source: Path | None,
    manifest: archive.Manifest,
    build_sample: bool,
    watch: _Stopwatch,
    progress: Callable[[str, str], None],
    part_rows: int | None = None,
    check: SourceCheck | None = None,
) -> IngestResult:
    """Everything after the archive, by the recipe of the archive's schema."""
    schema = schemas.get(manifest.schema_name, manifest.schema_version)
    if schema is None:
        raise IngestError(
            f"Experiment {record.table_name!r} holds an archive of the "
            f"{manifest.schema_name} v{manifest.schema_version} schema, which this release "
            "does not derive. Delete it and re-ingest the source file."
        )
    return recipes.derive(DeriveContext(
        con=con, settings=settings, record=record, schema=schema, source=source,
        manifest=manifest, build_sample=build_sample, watch=watch, progress=progress,
        part_rows=part_rows, check=check,
    ))


def run_ingest(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    source: Path,
    *,
    source_name: str | None = None,
    mode: str = load.MODE_CREATE_NEW,
    event_offset: int = 0,
    display_name: str = "",
    build_sample: bool = True,
    check_space: bool = True,
    created_at=None,
    progress: Callable[[str, str], None] | None = None,
    force_reingest: bool = False,
    provenance: dict | None = None,
) -> IngestResult:
    """Ingest one CSV or Parquet file, or a dataset folder, into experiment ``name``.

    The caller holds the write lock. A dataset folder is validated part by
    part, written to the archive part by part (event offset 0) and derived and
    verified once over all of its parts; an append of one that fails discards
    every part it wrote.

    Nothing in the registry changes until the file is known to be acceptable:
    its format is read from its content and its columns checked first, and an
    append also passes its event-range check before the record is touched, so a
    refused file leaves a ready experiment ready. An append is **provisional**
    until it verifies: its part is committed to the manifest only on success; on
    failure the part is discarded and the experiment rebuilt from its previous
    parts.

    ``create_new`` onto a name that already holds anything - a registry row in
    any status, a table, an archive - raises ``ExperimentExistsError`` unless
    ``force_reingest``. Replacing drops the old experiment before the new file
    is read, so the file's checks all run first: a refused file never costs the
    experiment it would have replaced.

    ``provenance`` (``source_state.origin_spec``) says where the file came from.
    The file's fingerprint is taken here, immediately before it is read, and
    stored on the registry row by ``mark_ingesting``, so a load that fails still
    has it. A replacing ingest always rewrites the row's source record; an
    append leaves it describing the file the experiment was created from.

    The free-space preflight (``space.check``) runs before the first write
    whatever ``check_space`` says: the job may have waited in the queue behind
    a long ingest, and the disk the route checked can have filled since.
    ``check_space`` is kept for its callers; ``CALOSRV_SPACE_CHECK_MULTIPLIER=0``
    is the one way to skip the check. A referenced source's fingerprints are
    compared again just before the experiment is marked served (create_new)
    or its manifest committed (append); a source that changed in between fails
    the job, and an append leaves the experiment as it was.
    """
    del check_space  # see the docstring: the worker always checks
    progress = progress or _no_progress
    watch = _Stopwatch(con)
    source_name = source_name or default_source_name(source)
    fmt, check = _validated(con, source, source_name, progress)
    schema = check.schema
    if fmt == formats.DATASET and event_offset:
        raise IngestError(
            f"A dataset folder keeps the event numbers its parts carry; an event_offset "
            f"({event_offset}) is not applied to {source_name}.", table_name=name)
    space.check(settings, source, fmt, copied=not load.is_referenced(settings, source, fmt, check),
                name=name, source_check=check)

    appending = mode == load.MODE_APPEND
    if appending:
        archive.refuse_if_half_finished(settings, name)
        # Before anything is written: an append re-derives every part, the committed ones
        # included, and a broken reference would put another version of them in the tables.
        archive.refuse_if_references_broken(settings, name, archive.read_manifest(settings, name),
                                            "append")
    if not appending and not force_reingest:
        present = catalog.presence(con, settings, name)
        if present.exists:
            raise ExperimentExistsError(
                f"Experiment {name!r} already exists ({present.describe()}). Pass "
                "force_reingest=true (--force-reingest on the command line) to replace "
                "it; it is deleted before the new file is loaded.",
                table_name=name, existing_status=present.status,
            )

    registry.ensure_registry(con)
    existing = registry.get_experiment(con, name)
    snapshot = copy.deepcopy(existing)
    info = (source_state.make_info(provenance, source)
            if provenance is not None and not appending else None)

    def mark_ingesting() -> registry.ExperimentRecord:
        record = existing or registry.ExperimentRecord(table_name=name)
        record.display_name = display_name or record.display_name or name
        record.status = registry.STATUS_INGESTING
        record.error = None
        if not appending:
            # create_new replaces every row, so earlier files no longer describe
            # anything the experiment holds.
            record.source_files = [source_name]
            record.source_info = info or {}
        elif source_name not in record.source_files:
            record.source_files = [*record.source_files, source_name]
        if record.created_at is None and created_at is not None:
            record.created_at = created_at
        record.schema_name, record.schema_version = schema.name, schema.version
        registry.upsert(con, record)
        return record

    if fmt != formats.DATASET:
        # A folder's loader reports each part it copies or references instead.
        progress("archive", schema.kind)
    if not appending:
        record = mark_ingesting()
        loaded = load.load_source(
            con, settings, name, source, fmt=fmt, check=check, mode=mode,
            event_offset=event_offset, source_name=source_name, progress=progress,
        )
        watch.mark("archive")
        result = _derive(con, settings, record, source, loaded.manifest, build_sample, watch,
                         progress, part_rows=loaded.rows, check=check)
        if loaded.referenced and result.ok:
            _ensure_unchanged_or_fail(con, settings, name, loaded.manifest)
        # The manifest was written with the parts, and every statement of the
        # derive committed as it ran: the stage closes the job's table.
        progress("commit", schema.kind)
        return result

    loaded = load.load_source(
        con, settings, name, source, fmt=fmt, check=check, mode=mode,
        event_offset=event_offset, source_name=source_name, commit=False, progress=progress,
    )
    record = mark_ingesting()
    watch.mark("archive")
    what = "new parts were" if len(loaded.entries) > 1 else "new part was"
    try:
        result = _derive(con, settings, record, source, loaded.manifest, build_sample, watch,
                         progress, part_rows=loaded.rows, check=check)
        if result.ok:
            # Just before the commit: the new parts and the committed ones it re-derived.
            archive.ensure_references_unchanged(
                settings, name, loaded.manifest,
                f"{source_name} was being appended to {name!r}")
    except Exception as exc:
        _discard_append(con, settings, name, loaded, snapshot, build_sample)
        raise IngestError(
            f"Appending {source_name} to {name!r} failed ({exc}). The {what} discarded "
            "and the experiment rebuilt from its previous parts."
        ) from exc
    if result.ok:
        progress("commit", schema.kind)
        archive.write_manifest(settings, name, loaded.manifest)
        return result
    _discard_append(con, settings, name, loaded, snapshot, build_sample)
    parts = "parts were" if len(loaded.entries) > 1 else "part was"
    result.verification.warnings.append(
        f"The append of {source_name} failed verification; its {parts} discarded and "
        f"{name!r} rebuilt from its previous parts."
    )
    return result


def _ensure_unchanged_or_fail(con, settings: Settings, name: str,
                              manifest: archive.Manifest) -> None:
    """A create_new's last check: fail the experiment when a referenced source changed under it.

    Its tables are already written and its row says ready, so the row is
    marked failed with the sentence before the error is raised: the job's own
    failure handler fails only a row that is still ingesting.
    """
    try:
        archive.ensure_references_unchanged(
            settings, name, manifest, f"experiment {name!r} was being ingested",
            "so the experiment is marked failed; ingest it again once the source has settled")
    except IngestError as exc:
        registry.set_status(con, name, registry.STATUS_FAILED, exc.detail)
        log.error("Ingest of %r failed: %s", name, exc.detail)
        raise


def _discard_append(con, settings, name, loaded, snapshot, build_sample) -> None:
    """Remove every uncommitted part of an append and restore the experiment it was appended to.

    The restore re-derives the committed parts. When a committed part is a
    reference that is no longer the file it was (it changed during the
    append), re-deriving it would serve another version of the data: the
    experiment is marked failed with that sentence instead.
    """
    load.remove_parts(settings, name, loaded.parts)
    if snapshot is not None:
        registry.upsert(con, snapshot)
    committed = archive.read_manifest(settings, name)
    problems = archive.reference_problems(settings, committed)
    if problems:
        sentence = archive.reference_sentence(problems)
        log.error("Append to %r discarded, but its committed parts cannot be re-derived: %s",
                  name, sentence)
        registry.set_status(con, name, registry.STATUS_FAILED, sentence)
        return
    log.warning("Append to %r discarded; rebuilding from the committed parts", name)
    rebuild(con, settings, name, build_sample=build_sample)


def rebuild(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    *,
    build_sample: bool = True,
    progress: Callable[[str, str], None] | None = None,
) -> IngestResult:
    """Re-derive every table of ``name`` from its archive, reading no source file.

    A referenced part is read in place; one that is missing or changed since
    its ingest refuses the rebuild before anything is written.
    """
    progress = progress or _no_progress
    archive.refuse_if_half_finished(settings, name)
    manifest = archive.read_manifest(settings, name)
    if manifest is None or not manifest.parts:
        raise IngestError(f"Experiment {name!r} has no archive to rebuild from.")
    archive.refuse_if_references_broken(settings, name, manifest, "rebuild")
    record = registry.get_experiment(con, name) or registry.ExperimentRecord(table_name=name)
    record.status = registry.STATUS_INGESTING
    record.error = None
    registry.upsert(con, record)
    watch = _Stopwatch(con)
    return _derive(con, settings, record, None, manifest, build_sample, watch, progress)


def rebuild_atomic(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    *,
    build_sample: bool = True,
    progress: Callable[[str, str], None] | None = None,
) -> IngestResult:
    """:func:`rebuild` inside one transaction, committed only if it verifies.

    Readers keep the old tables and the old registry row (DuckDB's snapshot
    isolation) for the whole rebuild, so the experiment stays served. A
    rebuild that fails verification, or raises, rolls back to exactly what
    was there; the disk holds the old and the new tables side by side until
    then. A referenced source that is broken refuses the rebuild before the
    transaction begins; one that changes while the rebuild reads it rolls it
    back just before the commit.
    """
    archive.refuse_if_half_finished(settings, name)
    archive.refuse_if_references_broken(settings, name, archive.read_manifest(settings, name),
                                        "rebuild")
    con.execute("BEGIN TRANSACTION")
    try:
        result = rebuild(con, settings, name, build_sample=build_sample, progress=progress)
        if result.ok:
            archive.ensure_references_unchanged(
                settings, name, archive.read_manifest(settings, name),
                f"experiment {name!r} was being rebuilt",
                "so the rebuild was rolled back; the experiment is served as it was")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    if result.ok:
        if progress is not None:
            progress("commit", result.record.kind)
        con.execute("COMMIT")
        log.info("Rebuild of %r committed", name)
    else:
        con.execute("ROLLBACK")
        log.warning("Rebuild of %r failed verification and was rolled back: %s",
                    name, "; ".join(result.warnings))
    return result


def _cleanup_replacement(settings: Settings, name: str, loaded: load.LoadResult) -> None:
    """Remove what a re-ingest wrote beside the committed archive: every new part and the next manifest.

    A referenced source wrote no part, and is never deleted (``load.remove_parts``).
    """
    load.remove_parts(settings, name, loaded.parts)
    archive.discard_next(settings, name)


def _replaceable(name: str, committed: archive.Manifest | None) -> None:
    """Refuse a re-ingest of an archive whose parts are not one source's.

    A re-ingest replaces every committed part with the new source's. That is
    the source the experiment was made from when its parts came from one file
    or one dataset folder; an experiment assembled by appending several files
    would lose the others, so it is replaced from Upload dataset instead.
    """
    found = len(committed.parts) if committed is not None else 0
    sources = committed.source_count() if committed is not None else 0
    if found and sources == 1:
        return
    tail = (f" from {sources} sources, assembled by append" if sources > 1 else "")
    raise IngestError(
        f"Experiment {name!r} holds {found} archive part(s){tail}; a re-ingest replaces the "
        "parts of exactly one source file or dataset folder. Replace it from Upload dataset "
        "instead.")


def reingest_layout_allowed(held: schemas.InputSchema | None, new: schemas.InputSchema) -> bool:
    """Whether a re-ingest may move an experiment from layout ``held`` to ``new``.

    The same layout always. Within the two-shower kind the layout may change
    (``hits_all_models`` v1 to v2 or back): both derive the same tables, which
    the v2 read view fills from the columns it keeps. Never across kinds.
    """
    if held is None:
        return False
    if held == new:
        return True
    return held.kind == KIND_TWO_SHOWER and schemas.same_kind(held, new)


def layout_refusal(name: str, source_name: str, held_key: tuple[str, int],
                   new: schemas.InputSchema) -> IngestError:
    """Today's sentence for a re-ingest whose source is not a layout the experiment can take."""
    held = schemas.get(*held_key)
    held_label = held.label if held else f"{held_key[0]} v{held_key[1]}"
    return IngestError(
        f"{source_name} is a {new.label} file, but experiment {name!r} holds the "
        f"{held_label} schema; a re-ingest keeps the schema. Replace it from Upload dataset "
        "instead.",
        expected={"name": held_key[0], "version": held_key[1]},
        found={"name": new.name, "version": new.version},
    )


def reingest_atomic(
    con: duckdb.DuckDBPyConnection,
    settings: Settings,
    name: str,
    source: Path,
    *,
    source_name: str,
    provenance: dict,
    job_id: str,
    progress: Callable[[str, str], None] | None = None,
    build_sample: bool = True,
    expected_job_id: object = UNCHECKED,
) -> IngestResult:
    """Replace a ready experiment's data from its changed source, in one transaction.

    The caller holds the write lock. The source is a file or a dataset folder.
    The experiment is served from its previous tables, registry row and archive
    until the new ones have verified: DuckDB's snapshot isolation keeps them
    visible to every other cursor until COMMIT, and the committed
    ``manifest.json`` keeps listing the old parts until the rename after it.
    Steps:

    0. refuse when a re-ingest of the experiment is half-finished, or when its
       row no longer names ``expected_job_id`` as the job that produced its
       data (an upload with Replace ran since the request was made);
    1. detect the format and validate; the experiment must be ready, its parts
       must all come from one source - one file, or one dataset folder however
       many parts it has - and the new source's layout must be the
       experiment's, or another layout of the two-shower kind
       (:func:`reingest_layout_allowed`);
    2. write the source as new parts beside the committed ones, one for a file
       and one per listed part for a folder (``load.stage_replacement``) - not
       committed;
    3. ``BEGIN``, drop every table of the experiment;
    4. upsert a copy of its row as ``ingesting`` with the new source record and
       layout, keeping the display name and ``created_at``;
    5. derive and verify once over the new manifest;
    6. verified: write ``manifest.json.next``, ``COMMIT``, rename it over the
       manifest, delete every old part. Not verified: ``ROLLBACK``, remove
       every new part, and say so in the warnings. An exception: the same,
       raised as an ``IngestError`` that says the experiment is served as it
       was.

    Once ``COMMIT`` has happened nothing is rolled back and nothing says so. A
    rename that fails is tried once more; if it fails again the error is a
    :class:`ReingestCommittedError`, which says the data are committed and the
    next boot completes the manifest. An old part that cannot be deleted is a
    warning: boot sweeps it.

    A crash between the steps is settled at the next boot
    (``archive.reconcile``), whatever number of new parts it left.
    """
    progress = progress or _no_progress
    watch = _Stopwatch(con)
    archive.refuse_if_half_finished(settings, name)
    fmt, check = _validated(con, source, source_name, progress)
    schema = check.schema

    existing = registry.get_experiment(con, name)
    if existing is None:
        raise IngestError(f"Experiment {name!r} does not exist, so there is nothing to re-ingest.")
    ensure_unchanged_since(existing, name, expected_job_id)
    if existing.status != registry.STATUS_READY:
        raise IngestError(
            f"Experiment {name!r} is {existing.status}; only a ready experiment is re-ingested.")
    committed = archive.read_manifest(settings, name)
    _replaceable(name, committed)
    held_key = (committed.schema_name, committed.schema_version)
    if not reingest_layout_allowed(schemas.get(*held_key), schema):
        raise layout_refusal(name, source_name, held_key, schema)

    # The worker's own preflight, before the first write: the job may have waited.
    space.check(settings, source, fmt, copied=not load.is_referenced(settings, source, fmt, check),
                name=name, source_check=check)
    # Taken immediately before the source is read, so it describes what was read.
    info = source_state.make_info(provenance, source, job_id)
    # A folder's parts keep their own event numbers; a file keeps the offset
    # its one part was written with.
    event_offset = 0 if fmt == formats.DATASET else int(committed.parts[0].event_offset or 0)
    # Only the copied parts' archive files: a referenced old part is a source, never deleted.
    old_files = [str(path) for path in archive.owned_paths(settings, name, committed)]

    if fmt != formats.DATASET:
        progress("archive", schema.kind)
    loaded = load.stage_replacement(
        con, settings, name, source, fmt=fmt, check=check, job_id=job_id,
        event_offset=event_offset, source_name=source_name, progress=progress,
    )
    watch.mark("archive")

    def failure(exc: BaseException) -> IngestError:
        return IngestError(
            f"The re-ingest of {name!r} from {source_name} failed ({exc}) and was rolled back; "
            "the experiment is served as it was.")

    con.execute("BEGIN TRANSACTION")
    committed_db = False
    try:
        for table in naming.all_tables(name):
            con.execute(drop_table(table))
        record = copy.deepcopy(existing)
        record.status = registry.STATUS_INGESTING
        record.error = None
        record.source_files = [source_name]
        record.source_info = info
        record.schema_name, record.schema_version = schema.name, schema.version
        registry.upsert(con, record)
        result = _derive(con, settings, record, source, loaded.manifest, build_sample, watch,
                         progress, part_rows=loaded.rows, check=check)
        if result.ok:
            # Just before the commit: a source swapped in while it was read fails the job.
            archive.ensure_references_unchanged(
                settings, name, loaded.manifest, f"{source_name} was being re-ingested")
            progress("commit", schema.kind)
            archive.write_next(settings, name, loaded.manifest)
            con.execute("COMMIT")
            committed_db = True
    except BaseException as exc:
        if not committed_db:
            try:
                con.execute("ROLLBACK")
            except duckdb.Error:  # pragma: no cover - the transaction is already gone
                log.warning("Rollback of the re-ingest of %r failed", name)
            _cleanup_replacement(settings, name, loaded)
        if isinstance(exc, Exception):
            log.error("Re-ingest of %r failed and was rolled back: %s", name, exc)
            raise failure(exc) from exc
        raise

    if not result.ok:
        try:
            con.execute("ROLLBACK")
        finally:
            _cleanup_replacement(settings, name, loaded)
        message = (f"The re-ingest failed verification and was rolled back; {name!r} is served "
                   "as it was.")
        log.warning("%s %s", message, "; ".join(result.warnings))
        result.verification.warnings.append(message)
        return result

    # The database has committed: from here on nothing is rolled back, and no
    # message may say so. The manifest rename is retried once; if it still
    # fails, boot finishes it (the row carries the job id the .next names).
    try:
        archive.commit_next(settings, name)
    except Exception as first:
        log.warning("Re-ingest of %r: switching manifest.json failed (%s); trying once more",
                    name, first)
        try:
            archive.commit_next(settings, name)
        except Exception as exc:
            log.error("Re-ingest of %r committed, but manifest.json could not be switched: %s",
                      name, exc)
            raise ReingestCommittedError(name, exc) from exc
    for old in old_files:
        if Path(old) not in loaded.parts:
            try:
                archive.unlink_owned(settings, name, Path(old))
            except OSError as exc:
                log.warning("Re-ingest of %r: could not delete the old part %s (%s); the next "
                            "start removes it", name, old, exc)
    log.info("Re-ingest of %r committed: %s replaced by %s", name,
             ", ".join(p.file for p in committed.parts),
             ", ".join(e.file for e in loaded.entries) or "nothing")
    return result
