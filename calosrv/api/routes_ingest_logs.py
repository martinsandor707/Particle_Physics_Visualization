"""``/api/admin/ingest-logs`` - every ingest's log and its JSON summary, for the Admin panel's Download log.

``GET /api/admin/ingest-logs`` lists the logs on disk, newest first, with the
newest job of each table; ``GET /api/admin/ingest-logs/{job_id}`` downloads one
job's ``.log`` (``?format=json`` its summary) as an attachment.

The list is read from the logs folder, not from the job store or the registry:
it survives a restart, and it holds a table whose very first ingest failed
before any registry row was written, which is exactly the ingest whose log an
operator most needs.

The trust model is the other admin routes': no authentication. Paths are what
needs care. A job id is accepted only as the 16 lower-case hex digits the job
store makes, so nothing a client sends becomes part of a path; the file is
looked up by pattern inside the logs root, and one whose resolved path leaves
the root is ignored. Anything that names no log is a 404, never a 500.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from ..db import naming
from ..errors import NotFoundError
from ..ingest import jobs as jobs_mod
from ..ingest import telemetry
from ..models.common import json_safe
from .deps import SettingsDep

router = APIRouter()

_MEDIA_TYPES = {"log": "text/plain; charset=utf-8", "json": "application/json"}


def _live_status(request: Request, job_id: str) -> str | None:
    """The job store's status of ``job_id`` in this process; None when it does not know the job."""
    database = getattr(request.app.state, "database", None)
    if database is None:
        return None
    try:
        job = jobs_mod.get_job_store(database).get(job_id)
    except Exception:  # noqa: BLE001 - the listing stands without the live status
        return None
    return job.status if job is not None else None


@router.get("/api/admin/ingest-logs", summary="The ingest logs on disk, newest first")
def list_ingest_logs(
    request: Request,
    settings: SettingsDep,
    table_name: str | None = Query(
        None, description="Only this experiment's logs. Its folder is read even when the "
                          "registry has no row for it."),
):
    if table_name is not None:
        table_name = naming.validate_experiment_name(table_name)
    body = telemetry.list_logs(settings, table_name)
    for entry in body["logs"]:
        if entry["status"] in (jobs_mod.JOB_QUEUED, jobs_mod.JOB_RUNNING):
            live = _live_status(request, entry["job_id"])
            if live is None:
                # The JSON was last written by a process that is gone: the job
                # never reached its end, and no worker will finish it now.
                entry["status"] = "interrupted"
            else:
                entry["status"] = live
    return json_safe(body)


@router.get("/api/admin/ingest-logs/{job_id}", summary="Download one ingest job's log")
def download_ingest_log(
    job_id: str,
    settings: SettingsDep,
    fmt: str = Query("log", alias="format", pattern="^(log|json)$",
                     description="log (the human-readable log) or json (its summary)."),
):
    found = telemetry.find_log(settings, job_id, fmt)
    if found is None:
        raise NotFoundError(f"No ingest {'log' if fmt == 'log' else 'summary'} for job "
                            f"{job_id!r}.")
    path, table = found
    try:
        # Read once, then send: a running job appends to its log, and a file
        # streamed while it grows would overrun the Content-Length it was sent
        # with. A snapshot is what the operator asked for at that moment.
        content = path.read_bytes()
    except OSError as exc:
        raise NotFoundError(f"The log of job {job_id!r} could not be read.") from exc
    filename = f"ingest_{table}_{job_id}.{fmt}"
    return Response(
        content=content,
        media_type=_MEDIA_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "Cache-Control": "no-store"},
    )
