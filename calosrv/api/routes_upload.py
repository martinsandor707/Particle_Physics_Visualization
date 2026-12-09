"""``POST /api/upload`` - streamed multipart dataset ingestion.

The request body is never buffered in memory. It is written through to the
staging directory in 8 MiB chunks, so a multi-gigabyte upload costs one chunk of
resident memory regardless of size.

Before a job is queued, the staged file's input schema is recognised (one of
``db/schemas.py``'s three) and checked: a file that matches none is refused
there and then with a 400 naming the expected and the found columns, rather
than accepted and failed later as a job.

Free space is checked by ``ingest/space.py`` before the transfer and again
once the file is staged: an upload is always copied into the archive, and its
staged copy counts until the job has run.

The response returns as soon as the file is on disk and checked, carrying a job
identifier. The ingest itself runs on a background worker and is polled through
``GET /api/upload/{job_id}``, because it takes minutes on a large file and holds
DuckDB's single write lock for the duration.
"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from ..db import archive, catalog, naming, registry, schemas
from ..db.ddl import HIT_COLUMN_NAMES, SCHEMA_NAME, SCHEMA_VERSION
from ..errors import ConflictError, ExperimentExistsError, IngestError, NotFoundError, ValidationError
from ..ingest import formats, load
from ..ingest.source_check import SourceCheck
from ..ingest import jobs as jobs_mod
from ..ingest import local as local_ingest
from ..ingest import source_state
from ..ingest import space, stream
from ..ingest.stream import StagedFile
from ..models.upload import UploadMode
from ..query import cache as cache_mod
from .deps import SettingsDep

log = logging.getLogger(__name__)

router = APIRouter()


def _check_target(database, settings, name: str, mode: str, force_reingest: bool) -> None:
    """Refuse a request that would collide with what the name already holds.

    - A job already queued or running for the name: 409, even with force. A
      second one would replace or interleave with the first mid-flight.
    - ``append`` to an experiment that does not exist: 400.
    - ``create_new`` onto anything that exists, unforced: 409. The pipeline
      checks again when the job runs; this answers before the job is queued.
    """
    store = jobs_mod.get_job_store(database)
    if name in store.active_names():
        raise ConflictError(
            f"An ingest into {name!r} is already queued or running. Wait for it to "
            "finish, or choose another name.",
            table_name=name,
        )
    with database.read_cursor() as con:
        if mode == UploadMode.APPEND.value:
            registry.ensure_registry(con)
            if registry.get_experiment(con, name) is None:
                raise IngestError(
                    f"Cannot append to experiment {name!r}: it does not exist. "
                    "Use create_new for the first upload."
                )
            # The worker refuses too; answering here spares the transfer of a file it would refuse.
            archive.refuse_if_half_finished(settings, name)
            return
        present = catalog.presence(con, settings, name)
    if present.exists and not force_reingest:
        raise ExperimentExistsError(
            f"Experiment {name!r} already exists ({present.describe()}). Pass "
            "force_reingest=true to replace it; it is deleted before the new file "
            "is loaded, and not restored if that load fails.",
            table_name=name, existing_status=present.status, queued_job=None,
        )


def _check_source(database, settings, name: str, mode: str, path: Path, fmt: str) -> SourceCheck:
    """Recognise the file's input schema; an append must match the archive's.

    Runs the format's own check - the CSV header, or the Parquet footer and
    its typed columns - on a read cursor. The worker validates again before
    it loads, as defence in depth.
    """
    with database.read_cursor() as con:
        check = formats.validate(con, path, fmt)
    if mode == UploadMode.APPEND.value:
        manifest = archive.read_manifest(settings, name)
        if manifest is not None:
            load.check_append_schema(name, manifest, check.schema)
    return check


@router.post("/api/upload", status_code=202, summary="Upload and ingest a CSV or Parquet dataset")
async def upload(
    request: Request,
    settings: SettingsDep,
    file: UploadFile = File(..., description="The inference CSV or Parquet file to ingest."),
    table_name: str = Form(..., description="Target experiment name."),
    mode: str = Form(
        UploadMode.CREATE_NEW.value, description="create_new | append"
    ),
    display_name: str = Form("", description="Label for the experiment dropdown."),
    event_offset: int = Form(
        0, ge=0, description="Shift incoming event numbers to avoid a collision."
    ),
    force_reingest: bool = Form(
        False,
        description=(
            "Replace an existing experiment of this name (create_new only). It is "
            "deleted before the new file is loaded."
        ),
    ),
):
    name = naming.validate_experiment_name(table_name)
    if mode not in (m.value for m in UploadMode):
        raise ValidationError(
            f"mode must be create_new or append; got {mode!r}.", field="mode"
        )

    database = request.app.state.database

    # A collision is a mistake worth catching before the file is staged, not as
    # a failed job afterwards. FastAPI has read the body by now; the upload
    # dialog asks the same question before it sends anything.
    _check_target(database, settings, name, mode, force_reingest)

    # FastAPI has already spooled the whole multipart body by the time this
    # handler runs, and the spool sits on the staging volume (``TMPDIR``), so
    # both checks credit it (``held_bytes``): it is released when the request
    # ends, before the ingest's own writes. Before staging the staged copy is
    # still to come (``staged``), and the spool is held: today's ``factor - 1``.
    # After staging the staged file is held too: ``factor - 2``. An upload is
    # always copied into the archive: it is staged in data/staging, never in
    # the drop folder, and deleted after its job.
    # Before the transfer only the name hints at the format; the staged file's
    # content decides it below, and the headroom is checked again for that.
    original = file.filename or "upload.csv"
    implied = formats.format_of_name(original) or formats.CSV
    declared = request.headers.get("content-length")
    if declared and declared.isdigit():
        space.check(settings, None, implied, copied=True, staged=True, size=int(declared),
                    held_bytes=int(declared), name=name, directory=settings.staging_dir)

    destination = stream.staged_path(settings.staging_dir, original)
    staged = await stream.stream_to_disk(stream.iter_upload(file), destination, original)

    # Now that the true size and format are known, re-check headroom before
    # committing the ingest; a chunked upload has no reliable content-length.
    # A compressed or truncated file is refused here rather than as a failed job.
    # A file of no accepted schema is refused here, with the columns it has.
    try:
        fmt = formats.detect_format(staged.path)
        space.check(settings, staged.path, fmt, copied=True, staged=True, size=staged.size_bytes,
                    held_bytes=2 * staged.size_bytes, name=name, directory=settings.staging_dir)
        check = await run_in_threadpool(_check_source, database, settings, name, mode,
                                        staged.path, fmt)
    except Exception:
        staged.unlink()
        raise

    cache_mod.invalidate_all(name)

    store = jobs_mod.get_job_store(database)
    job = store.submit(
        table_name=name,
        staged=staged,
        mode=mode,
        display_name=display_name,
        event_offset=event_offset,
        force_reingest=force_reingest,
        kind=check.schema.kind,
        schema=check.schema.label,
        origin=source_state.ORIGIN_UPLOAD,
        source_meta={"referenced": False},
    )

    return {
        "job": job.as_dict(),
        "poll": f"/api/upload/{job.job_id}",
        "note": (
            "Ingestion runs in the background. Poll the job endpoint for "
            "progress; the experiment appears in /api/experiments once it "
            "reports status 'ready'."
        ),
    }


@router.post(
    "/api/ingest-local", status_code=202,
    summary="Ingest a CSV or Parquet file, or a dataset folder, already present on the server, by path",
)
def ingest_local(
    request: Request,
    settings: SettingsDep,
    path: str = Form(..., description=(
        "Path to a CSV or Parquet file, or to a dataset folder (part-NNNNN.parquet files and "
        "their _manifest.json), inside the allowed root.")),
    table_name: str = Form(...),
    mode: str = Form(UploadMode.CREATE_NEW.value),
    display_name: str = Form(""),
    event_offset: int = Form(0, ge=0),
    force_reingest: bool = Form(False),
):
    """Run an ingest inside the server process, without moving the file.

    DuckDB holds its lock on the database file across processes, so a separate
    CLI process cannot open the database while the server is running. Delegating
    to the server is what keeps the single-writer rule intact while still
    letting a multi-gigabyte dataset be read in place rather than uploaded.

    A dataset folder is one source: every listed part is checked against its
    footer here, before a job is queued, and the free-space check takes the
    listed parts' total size. It is read in place and never deleted. A Parquet
    file or a dataset folder that lies in the drop folder is archived by
    reference, with no copy (``load.is_referenced``); anything else is copied,
    and the free-space check counts the copy.
    """
    name = naming.validate_experiment_name(table_name)
    if mode not in (m.value for m in UploadMode):
        raise ValidationError(
            f"mode must be create_new or append; got {mode!r}.", field="mode"
        )

    source = local_ingest.resolve_local_path(settings, path)
    database = request.app.state.database
    _check_target(database, settings, name, mode, force_reingest)
    # The file is read in place, so no staging copy: the derived tables, DuckDB
    # spill and - unless the source is referenced - the archive copy need room.
    fmt = formats.detect_format(source)
    if fmt == formats.DATASET and event_offset:
        raise ValidationError(
            "A dataset folder keeps the event numbers its parts carry; event_offset must be 0.",
            field="event_offset")
    size = formats.source_bytes(source, fmt)
    # Checked first, so a folder's listed parts are known to the reference rule.
    check = _check_source(database, settings, name, mode, source, fmt)
    referenced = load.is_referenced(settings, source, fmt, check)
    space.check(settings, source, fmt, copied=not referenced, size=size, name=name,
                source_check=check)

    cache_mod.invalidate_all(name)

    staged = StagedFile(
        path=source,
        original_name=check.dataset.label if check.dataset is not None else source.name,
        size_bytes=size,
    )
    store = jobs_mod.get_job_store(database)
    job = store.submit(
        table_name=name,
        staged=staged,
        mode=mode,
        display_name=display_name,
        event_offset=event_offset,
        # The file belongs to the host, not the application. Deleting a user's
        # dataset as a side effect of reading it would be indefensible.
        delete_source=False,
        force_reingest=force_reingest,
        kind=check.schema.kind,
        schema=check.schema.label,
        origin=source_state.ORIGIN_LOCAL,
        source_meta={**(check.dataset.job_meta() if check.dataset is not None else {}),
                     "referenced": referenced},
    )
    return {"job": job.as_dict(), "poll": f"/api/upload/{job.job_id}"}


@router.get("/api/local-files",
            summary="CSV and Parquet files, and dataset folders, available for server-side ingest")
def local_files(settings: SettingsDep):
    """Each file is one entry; a dataset folder is one entry for all of its parts
    (``format`` ``dataset``, ``relative`` ending in ``/``, ``parts``)."""
    root = settings.local_ingest_dir
    return {
        "root": str(root) if root else None,
        "enabled": root is not None,
        "files": local_ingest.list_local_files(settings),
    }


@router.get("/api/upload/{job_id}", summary="Ingest job status")
def job_status(job_id: str, request: Request):
    store = jobs_mod.get_job_store(request.app.state.database)
    job = store.get(job_id)
    if job is None:
        raise NotFoundError(f"No ingest job with id {job_id!r}.")
    return job.as_dict()


@router.get("/api/upload", summary="Recent ingest jobs")
def recent_jobs(request: Request):
    store = jobs_mod.get_job_store(request.app.state.database)
    return {"jobs": [job.as_dict() for job in store.recent()]}


@router.get("/api/upload-info", summary="Upload limits and guidance")
def upload_info(settings: SettingsDep):
    """What the upload modal needs to warn the user about before they commit."""
    import shutil

    free = shutil.disk_usage(settings.staging_dir).free
    # The worst case of the server's rule (``space.advertised_factor``): the form's estimate
    # never promises less than the checks before and after staging will require.
    upload_factors = {
        fmt: space.advertised_factor(settings, fmt, copied=True, staged=True)
        for fmt in formats.FORMATS
    }
    return {
        "modes": [m.value for m in UploadMode],
        "formats": list(formats.FORMATS),
        "free_bytes": free,
        # The CSV factor, as before; the per-format ones are beside it.
        "headroom_factor": settings.disk_headroom_factor,
        "headroom_factors": upload_factors,
        "max_practical_bytes": int(free / settings.disk_headroom_factor),
        "large_upload_warn_bytes": settings.large_upload_warn_bytes,
        "local_headroom_factor": settings.local_headroom_factor,
        # A file already on the server: copied unless it lies in the drop folder, so the
        # copy is counted - the worst case again.
        "local_headroom_factors": {
            fmt: space.advertised_factor(settings, fmt, copied=True, staged=False)
            for fmt in formats.FORMATS
        },
        "data_free_bytes": shutil.disk_usage(settings.data_dir).free,
        "warning": (
            "Large uploads are supported, but a browser upload has no resume: "
            "if the connection drops the transfer restarts from the beginning. "
            f"Ingestion also needs free disk space of about {upload_factors['csv']:g} times "
            f"a CSV's size, or {upload_factors['parquet']:g} times a Parquet file's, for the "
            "staged file, the Parquet archive and the derived tables. For datasets "
            "already on the server, the offline CLI (python -m calosrv.ingest --input "
            "... --table ...) avoids the transfer entirely."
        ),
        "schema": {
            "name": SCHEMA_NAME,
            "version": SCHEMA_VERSION,
            "n_columns": len(HIT_COLUMN_NAMES),
            "columns": list(HIT_COLUMN_NAMES),
            "note": (
                f"A CSV must carry exactly these {len(HIT_COLUMN_NAMES)} columns in "
                "this order; a Parquet file must carry the same names, in any order, "
                "with a type each column can be cast to. Empty CSV fields are read as "
                "NULL, as is NaN in a Parquet file's undefined-separation columns; "
                "rows with a missing coordinate or a non-positive energy are excluded "
                "from the projections and counted in the ingest report. The retired "
                "29-column v37 format is no longer accepted."
            ),
        },
        # Every accepted input schema; ``schema`` above is the default one,
        # kept as it was for clients that read only it.
        "schemas": schemas.advertised(),
        "accepted": schemas.accepted_sentence(),
    }
