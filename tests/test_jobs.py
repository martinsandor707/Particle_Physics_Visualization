"""The ingest job store's bookkeeping and live progress, without running an ingest."""

from __future__ import annotations

import datetime as dt

import pytest

from calosrv.db.ddl import KIND_TWO_SHOWER
from calosrv.ingest import recipes
from calosrv.ingest.jobs import (
    JOB_DONE, JOB_QUEUED, JOB_RUNNING, MODE_REBUILD, IngestJob, JobStore,
)


def _job(job_id: str, submitted: dt.datetime, status: str, started: dt.datetime | None) -> IngestJob:
    return IngestJob(job_id=job_id, table_name=f"t_{job_id}", mode="create_new",
                     source_name=f"{job_id}.csv", size_bytes=1, status=status,
                     submitted_at=submitted, started_at=started)


def test_recent_orders_a_running_and_a_queued_job_by_submission():
    """One running job beside a queued one used to raise: naive min vs aware start."""
    store = JobStore(database=None)
    try:
        t0 = dt.datetime(2026, 9, 27, 12, 0, tzinfo=dt.timezone.utc)
        running = _job("run", t0, JOB_RUNNING, t0)
        queued = _job("wait", t0 + dt.timedelta(seconds=5), JOB_QUEUED, None)
        store._jobs = {running.job_id: running, queued.job_id: queued}
        assert [job.job_id for job in store.recent()] == ["wait", "run"]
    finally:
        store.shutdown()


def test_every_job_reports_when_it_was_submitted():
    job = IngestJob(job_id="x", table_name="t", mode="create_new", source_name="x.csv",
                    size_bytes=1)
    stamped = dt.datetime.fromisoformat(job.as_dict()["submitted_at"])
    assert stamped.tzinfo is not None


# ------------------------------------------------------------ live progress --


def _bare(mode: str = "create_new") -> IngestJob:
    job = IngestJob(job_id="0123456789abcdef", table_name="t", mode=mode, source_name="x.parquet",
                    size_bytes=1, status=JOB_RUNNING)
    job.started_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=30)
    return job


def test_a_stage_reports_its_place_its_detail_and_its_clock():
    job = _bare()
    table = recipes.stages(KIND_TWO_SHOWER)
    JobStore._advance(job, "archive", KIND_TWO_SHOWER, "part 1 of 16")
    body = job.as_dict()
    assert body["stage"] == "archive" and body["stage_label"] == table[1][1]
    assert body["stage_index"] == 2 and body["stage_count"] == len(table)
    assert body["stage_detail"] == "part 1 of 16"
    assert body["stage_started_at"] is not None and body["stage_elapsed_s"] >= 0
    assert 29 <= body["elapsed_s"] <= 120
    assert body["log"] is None, "no log before the telemetry wrote one"
    assert body["progress"] == round(table[0][2], 4)


def test_a_fraction_moves_progress_inside_the_stage_and_never_back():
    job = _bare()
    validate_w, archive_w = (w for _, _, w in recipes.stages(KIND_TWO_SHOWER)[:2])
    JobStore._advance(job, "archive", KIND_TWO_SHOWER)
    started = job.stage_started_at
    JobStore._advance(job, "archive", None, "copying part 3 of 16", 0.5)
    assert job.progress == pytest.approx(validate_w + 0.5 * archive_w)
    assert job.stage_detail == "copying part 3 of 16"
    assert job.stage_started_at == started, "a detail is not a transition"
    JobStore._advance(job, "archive", None, None, 0.25)
    assert job.progress == pytest.approx(validate_w + 0.5 * archive_w), "progress never goes back"
    assert job.stage_detail == "copying part 3 of 16", "no detail keeps the last one"
    JobStore._advance(job, "archive", None, None, 7.0)
    assert job.progress == pytest.approx(validate_w + archive_w), "a fraction is clamped to 1"
    JobStore._advance(job, "frames", None)
    assert job.stage_detail is None and job.stage_index == 3
    assert job.progress == pytest.approx(validate_w + archive_w)


def test_a_rebuild_counts_its_own_stage_table():
    job = _bare(MODE_REBUILD)
    JobStore._advance(job, "lattice", KIND_TWO_SHOWER)
    table = recipes.stages(KIND_TWO_SHOWER, rebuild=True)
    assert job.stage_count == len(table)
    assert job.stage_index == [k for k, _, _ in table].index("lattice") + 1


def test_a_settled_job_stops_its_clocks():
    """Done or failed stops the clocks, before the optional steps and ``finished_at``,
    so a settled job reads the same from one poll to the next."""
    job = _bare()
    JobStore._advance(job, "archive", KIND_TWO_SHOWER)
    assert job.settled_at is None
    job.status = JOB_DONE
    assert job.settled_at is not None
    first = job.as_dict()
    job.finished_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=5)
    later = job.as_dict()
    assert (later["elapsed_s"], later["stage_elapsed_s"]) == (first["elapsed_s"],
                                                              first["stage_elapsed_s"])
    job.settled_at = job.started_at + dt.timedelta(seconds=12)
    job.stage_started_at = job.started_at + dt.timedelta(seconds=10)
    body = job.as_dict()
    assert body["elapsed_s"] == 12.0 and body["stage_elapsed_s"] == 2.0


def test_a_job_built_settled_is_stamped():
    finished = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.timezone.utc)
    job = IngestJob(job_id="x", table_name="t", mode="create_new", source_name="x.csv",
                    size_bytes=1, status=JOB_DONE, finished_at=finished)
    assert job.settled_at == finished


def test_every_earlier_field_is_still_reported():
    body = _bare().as_dict()
    for key in ("job_id", "table_name", "mode", "source_name", "size_bytes", "status", "stage",
                "stage_label", "progress", "error", "warnings", "submitted_at", "force_reingest",
                "started_at", "finished_at", "result", "kind", "schema"):
        assert key in body
