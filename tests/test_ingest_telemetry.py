"""Every ingest job's persistent log and JSON summary, and the routes that list and download them.

A 10x ingest runs for hours, and its log is the measurement the server's
hardware is sized from, so these tests hold: a finished ingest, a rebuild and a
re-ingest each leave a ``.log`` and a ``.json``; a refused file and an exception
mid-pipeline leave their traceback in both; the sampler beats on a slow stage
and stops with the job, and the log handler leaves with it; the listing is read
from the folder, so it survives a restart and holds a table that never reached
the registry; and the download refuses every path that is not a job id.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import re
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from calosrv.db import registry
from calosrv.db.bootstrap import drop_experiment
from calosrv.ingest import jobs as jobs_mod
from calosrv.ingest import pipeline, recipes, telemetry
from calosrv.ingest import source_state as ss
from calosrv.ingest.stream import StagedFile

from conftest import SEED_FILE

JSON_KEYS = {"job_id", "table_name", "mode", "status", "started_at", "finished_at", "source",
             "settings", "stages", "peaks", "result", "error"}
STAGE_KEYS = {"key", "label", "detail", "started_at", "seconds", "peak_rss_bytes",
              "peak_spill_bytes", "min_free_bytes"}
RESULT_KEYS = {"n_hits", "n_events", "archive", "db_file_bytes", "wal_bytes", "checks", "warnings"}


def _await(job, timeout: float = 180.0) -> None:
    """Wait for ``finished_at``: the job's log is closed before it is stamped."""
    end = time.time() + timeout
    while job.finished_at is None and time.time() < end:
        time.sleep(0.05)
    assert job.finished_at is not None, "the job did not finish"


def _telemetry_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name.startswith("calosrv-ingest-telemetry")]


def _handlers() -> int:
    return len(logging.getLogger(telemetry.CAPTURED_LOGGER).handlers)


def _stage_keys(text: str) -> list[str]:
    return re.findall(r"Stage \d+: (\w+) - ", text)


def _read(job) -> tuple[str, dict]:
    log_path = Path(job.log_path)
    return (log_path.read_text(encoding="utf-8"),
            json.loads(log_path.with_suffix(".json").read_text(encoding="utf-8")))


@pytest.fixture
def worker(ingested, monkeypatch, tmp_path):
    """A job store of its own on the shared database, its logs in this test's folder."""
    from calosrv.modelruns import jobs as modelruns_jobs
    from calosrv.query import warming

    monkeypatch.setattr(warming, "warm", lambda *a, **k: None)
    monkeypatch.setattr(modelruns_jobs, "after_ready", lambda name: None)
    # The database's own settings: ``ingested`` reuses the process-wide Database when an
    # earlier fixture created it, and then its own settings name a data folder whose
    # DuckDB file does not exist, so the file size the log reports would read 0.
    settings = dataclasses.replace(ingested["database"].settings, ingest_log_dir=tmp_path / "logs")
    database = type("Db", (), {
        "settings": settings,
        "write_lock": staticmethod(ingested["database"].write_lock),
        "read_cursor": staticmethod(ingested["database"].read_cursor),
    })()
    store = jobs_mod.JobStore(database)
    ns = SimpleNamespace(store=store, settings=settings, database=ingested["database"],
                         names=[], tmp=tmp_path, ingested=ingested)
    yield ns
    store.shutdown()
    with ingested["database"].write_lock() as con:
        for name in ns.names:
            drop_experiment(con, name, settings)


def _staged(directory: Path, stem: str) -> StagedFile:
    path = directory / f"{stem}.parquet"
    shutil.copyfile(SEED_FILE, path)
    return StagedFile(path=path, original_name=path.name, size_bytes=path.stat().st_size)


# ------------------------------------------------------- a finished ingest --


def test_an_ingest_a_rebuild_and_a_reingest_each_leave_a_log_and_a_summary(worker):
    store, settings = worker.store, worker.settings
    handlers = _handlers()
    worker.names.append("telem_ok")

    job = store.submit("telem_ok", _staged(worker.tmp, "telem_ok"), "create_new")
    _await(job)
    assert job.status == jobs_mod.JOB_DONE, job.error
    assert job.as_dict()["log"] == telemetry.log_urls(job.job_id)
    log_path = Path(job.log_path)
    assert log_path.parent == settings.ingest_log_dir / "telem_ok"
    assert re.fullmatch(rf"\d{{8}}T\d{{6}}Z_{job.job_id}_create_new\.log", log_path.name)
    text, doc = _read(job)

    # The header: the job, its source and every resource setting the hardware is sized from.
    for fragment in (f"Ingest job {job.job_id}: create_new of 'telem_ok'",
                     "Source: ", "(file, ", "DuckDB memory limit: 2 GB", "DuckDB threads: ",
                     "Spill cap now: ", "Spill cap set for this job: ", "Preview cap: ",
                     f"DuckDB {duckdb.__version__}, calosrv "):
        assert fragment in text, fragment
    assert all(re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z  ", line)
               for line in text.splitlines() if not line.startswith(" "))

    # Every stage transition, in the recipe's order, each closing the one before with its time.
    keys = _stage_keys(text)
    assert keys[0] == "start" and keys[-1] == "after_commit"
    order = [k for k, _, _ in recipes.stages(job.kind)]
    middle = keys[1:-1]
    assert {"archive", "verify"} <= set(middle)
    assert [order.index(k) for k in middle] == sorted(order.index(k) for k in middle)
    assert len(re.findall(r"Stage \d+: \w+ - .*\(\w+ took [\d.]+ (s|min)", text)) == len(keys) - 1

    # The summary.
    summary = text.split("---- summary ----", 1)[1]
    assert "Status: done" in summary
    assert f"Hits: {worker.ingested['n_hits']:,}" in summary
    assert "Archive: 1 part(s)" in summary and "DuckDB file: " in summary
    assert "Traceback" not in text

    # The JSON: the results file of the server measurement.
    assert JSON_KEYS <= set(doc)
    assert doc["job_id"] == job.job_id and doc["mode"] == "create_new"
    assert doc["status"] == "done" and doc["finished_at"] and doc["error"] is None
    assert [s["key"] for s in doc["stages"]] == keys
    for stage in doc["stages"]:
        assert STAGE_KEYS <= set(stage) and stage["seconds"] >= 0
    assert doc["peaks"]["rss_bytes"] > 0 and doc["peaks"]["spill_bytes"] is not None
    assert all(s["peak_rss_bytes"] > 0 for s in doc["stages"])
    assert RESULT_KEYS <= set(doc["result"])
    assert doc["result"]["n_hits"] == worker.ingested["n_hits"]
    assert doc["result"]["n_events"] == worker.ingested["n_events"]
    assert doc["result"]["archive"]["parts"] == 1 and doc["result"]["archive"]["bytes"] > 0
    assert doc["result"]["db_file_bytes"] > 0 and doc["result"]["checks"]
    assert doc["source"]["kind"] == "file" and doc["source"]["bytes"] == SEED_FILE.stat().st_size
    assert doc["settings"]["memory_gb"] == 2 and doc["settings"]["temp_cap_applied"] is True
    assert doc["settings"]["temp_cap_bytes"] > 0
    assert doc["settings"]["duckdb_version"] == duckdb.__version__

    # A rebuild: its own log, no archive stage, its source the archive.
    rebuild = store.submit_rebuild("telem_ok")
    _await(rebuild)
    assert rebuild.status == jobs_mod.JOB_DONE, rebuild.error
    assert rebuild.log_path != job.log_path and rebuild.log_path.name.endswith("_rebuild.log")
    text, doc = _read(rebuild)
    assert "archive" not in _stage_keys(text) and "Status: done" in text
    assert doc["mode"] == "rebuild" and doc["source"]["kind"] == "archive"
    assert doc["source"]["parts"] == 1

    # A re-ingest from a changed file.
    staged = _staged(worker.tmp, "telem_ok_v2")
    reingest = store.submit_reingest(
        "telem_ok", staged, "reingest", "", 0,
        ss.origin_spec(settings, ss.ORIGIN_CLI, staged.path))
    _await(reingest)
    assert reingest.status == jobs_mod.JOB_DONE, reingest.error
    text, doc = _read(reingest)
    assert reingest.log_path.name.endswith("_reingest.log")
    assert doc["mode"] == "reingest" and doc["status"] == "done" and "archive" in _stage_keys(text)

    # Newest first, from the folder.
    listing = telemetry.list_logs(settings, "telem_ok")
    assert [e["job_id"] for e in listing["logs"]] == [reingest.job_id, rebuild.job_id, job.job_id]
    assert listing["latest"] == {"telem_ok": reingest.job_id}
    assert all(e["status"] == "done" and e["json_url"] for e in listing["logs"])

    assert not _telemetry_threads(), "the sampler outlived its job"
    assert _handlers() == handlers, "the log handler outlived its job"


# ---------------------------------------------------------------- failures --


def test_a_refused_file_leaves_its_traceback_and_is_listed_without_a_registry_row(worker):
    bad = worker.tmp / "telem_bad.parquet"
    bad.write_bytes(b"this is not a Parquet file\n" * 8)
    job = worker.store.submit(
        "telem_bad", StagedFile(path=bad, original_name=bad.name, size_bytes=bad.stat().st_size),
        "create_new", source_meta={"kind": "dataset", "parts": 16, "bytes": 12345})
    worker.names.append("telem_bad")
    _await(job)
    assert job.status == jobs_mod.JOB_FAILED
    assert job.as_dict()["log"] == telemetry.log_urls(job.job_id)
    text, doc = _read(job)
    assert "Status: failed" in text and "Traceback (most recent call last)" in text
    assert _stage_keys(text) == ["start"]
    assert doc["status"] == "failed" and doc["finished_at"]
    assert doc["error"]["message"] == job.error
    assert "Traceback (most recent call last)" in doc["error"]["traceback"]
    assert doc["source"]["kind"] == "dataset" and doc["source"]["parts"] == 16
    assert doc["source"]["bytes"] == 12345
    with worker.database.read_cursor() as con:
        assert registry.get_experiment(con, "telem_bad") is None
    listing = telemetry.list_logs(worker.settings)
    assert listing["latest"]["telem_bad"] == job.job_id
    assert next(e for e in listing["logs"] if e["job_id"] == job.job_id)["status"] == "failed"


def test_an_exception_mid_pipeline_is_logged_and_a_slow_stage_beats(worker, monkeypatch):
    monkeypatch.setattr(telemetry, "SAMPLE_INTERVAL_S", 0.05)
    monkeypatch.setattr(telemetry, "HEARTBEAT_INTERVAL_S", 0.15)

    def slow_failure(*args, **kwargs):
        logging.getLogger("calosrv.ingest.recipes").warning("deriving, and about to fail")
        time.sleep(0.8)
        raise RuntimeError("the derive failed on purpose")

    monkeypatch.setattr(pipeline, "_derive", slow_failure)
    handlers = _handlers()
    job = worker.store.submit("telem_boom", _staged(worker.tmp, "telem_boom"), "create_new")
    worker.names.append("telem_boom")
    _await(job)
    assert job.status == jobs_mod.JOB_FAILED
    text, doc = _read(job)
    assert re.search(r"heartbeat: stage archive \(.*\) for [\d.]+ s; RSS .* \(peak .*\); "
                     r"spill .*; free on the data volume .*; DuckDB file .* \+ WAL ", text)
    assert "WARNING calosrv.ingest.recipes: deriving, and about to fail" in text
    assert "RuntimeError: the derive failed on purpose" in text
    assert doc["error"]["type"] == "RuntimeError"
    assert "the derive failed on purpose" in doc["error"]["traceback"]
    archive = next(s for s in doc["stages"] if s["key"] == "archive")
    assert archive["seconds"] >= 0.7 and archive["peak_rss_bytes"] > 0
    assert job.as_dict()["log"] is not None
    assert not _telemetry_threads() and _handlers() == handlers


# ------------------------------------------------------ the telemetry alone --


def _unit_job(name: str = "telem_unit", job_id: str = "abcdef0123456789") -> jobs_mod.IngestJob:
    return jobs_mod.IngestJob(job_id=job_id, table_name=name, mode="create_new",
                              source_name="x.parquet", size_bytes=0,
                              status=jobs_mod.JOB_RUNNING,
                              started_at=dt.datetime.now(dt.timezone.utc))


@pytest.fixture
def unit_settings(ingested, tmp_path):
    return dataclasses.replace(ingested["settings"], ingest_log_dir=tmp_path / "logs")


def test_only_the_worker_threads_records_are_copied_and_everything_stops_with_the_job(
        unit_settings):
    job = _unit_job()
    handlers = _handlers()
    with telemetry.JobTelemetry(job, unit_settings, sample_interval_s=0.02,
                                heartbeat_interval_s=0.05) as tele:
        assert job.telemetry is tele and _handlers() == handlers + 1
        logging.getLogger("calosrv.unit").warning("from the worker")
        other = threading.Thread(
            target=lambda: logging.getLogger("calosrv.unit").warning("from another thread"))
        other.start()
        other.join()
        tele.stage("archive", "Writing the Parquet archive", "part 1 of 2")
        tele.detail("part 2 of 2")
        time.sleep(0.3)
    text, doc = _read(job)
    assert "WARNING calosrv.unit: from the worker" in text
    assert "from another thread" not in text
    assert "heartbeat: stage archive (Writing the Parquet archive, part 2 of 2)" in text
    assert "archive: part 2 of 2" in text
    # Still "running" at its close: something interrupted the job.
    assert doc["status"] == "failed" and doc["error"]["message"] == telemetry.INTERRUPTED_MESSAGE
    assert job.telemetry is None and _handlers() == handlers and not _telemetry_threads()


def test_an_exception_escaping_the_block_is_recorded_and_propagates(unit_settings):
    job = _unit_job(job_id="1111111111111111")
    with pytest.raises(KeyError):
        with telemetry.JobTelemetry(job, unit_settings):
            raise KeyError("escaped")
    _, doc = _read(job)
    assert doc["error"]["type"] == "KeyError" and "escaped" in doc["error"]["traceback"]


def test_an_unwritable_log_folder_never_stops_the_job(unit_settings, tmp_path):
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("a file where the log root should be\n")
    settings = dataclasses.replace(unit_settings, ingest_log_dir=blocker)
    job = _unit_job(job_id="2222222222222222")
    handlers = _handlers()
    with telemetry.JobTelemetry(job, settings) as tele:
        tele.stage("archive", "Writing")
        tele.detail("part 1")
    assert job.log_path is None and job.as_dict()["log"] is None
    assert _handlers() == handlers and not _telemetry_threads()


def test_paths_are_built_only_from_safe_parts(unit_settings):
    started = dt.datetime(2026, 11, 30, 12, 0, 5, tzinfo=dt.timezone.utc)
    log_path, json_path = telemetry.log_paths(unit_settings, "telem_ok", "0123456789abcdef",
                                              "create_new", started)
    assert log_path.name == "20261130T120005Z_0123456789abcdef_create_new.log"
    assert json_path == log_path.with_suffix(".json")
    for name, job_id, mode in (("../etc", "0123456789abcdef", "create_new"),
                               ("telem_ok", "../../x", "create_new"),
                               ("telem_ok", "0123456789abcdef", "../x")):
        with pytest.raises(Exception):
            telemetry.log_paths(unit_settings, name, job_id, mode, started)
    for job_id in ("", "../x", "0123456789ABCDEF", "0123456789abcde", "0123456789abcdef0", "*"):
        assert telemetry.find_log(unit_settings, job_id) is None


# ---------------------------------------------------------------- the routes --


def _settle(client, timeout: float = 180.0) -> None:
    """Wait until every job the app knows of has finished, so its log is final."""
    end = time.time() + timeout
    while time.time() < end:
        jobs = client.get("/api/upload").json()["jobs"]
        if all(j["finished_at"] for j in jobs):
            return
        time.sleep(0.1)
    raise AssertionError("a job did not finish")


def _plant(root: Path, table: str, job_id: str, status: str, stamp: str = "20260101T000000Z",
           text: str = "line one\n") -> Path:
    folder = root / table
    folder.mkdir(parents=True, exist_ok=True)
    log_path = folder / f"{stamp}_{job_id}_create_new.log"
    log_path.write_text(text, encoding="utf-8")
    log_path.with_suffix(".json").write_text(json.dumps({
        "job_id": job_id, "table_name": table, "mode": "create_new", "status": status,
        "started_at": "2026-01-01T00:00:00+00:00",
        "finished_at": None if status == "running" else "2026-01-01T00:01:00+00:00"}),
        encoding="utf-8")
    return log_path


def test_the_listing_survives_a_restart_and_holds_a_table_without_a_registry_row(client):
    _settle(client)
    settings = client.app.state.settings
    body = client.get("/api/admin/ingest-logs").json()
    seeded = [e for e in body["logs"] if e["table_name"] == ss.BASELINE_TABLE]
    assert seeded and seeded[0]["status"] == "done", body
    assert body["latest"][ss.BASELINE_TABLE] == seeded[0]["job_id"]
    for entry in body["logs"]:
        assert {"job_id", "table_name", "mode", "status", "started_at", "finished_at", "bytes",
                "url", "json_url"} <= set(entry)

    _plant(settings.ingest_log_dir, "never_registered", "0123456789abcdef", "failed")
    _plant(settings.ingest_log_dir, "died_running", "fedcba9876543210", "running")

    jobs_mod.reset_job_store()  # a restart: the job store forgets every job
    after = client.get("/api/admin/ingest-logs").json()
    assert {e["job_id"] for e in body["logs"]} <= {e["job_id"] for e in after["logs"]}
    assert next(e for e in after["logs"] if e["job_id"] == seeded[0]["job_id"])["status"] == "done"
    assert after["latest"]["never_registered"] == "0123456789abcdef"
    statuses = {e["job_id"]: e["status"] for e in after["logs"]}
    assert statuses["0123456789abcdef"] == "failed"
    assert statuses["fedcba9876543210"] == "interrupted", "no process will finish it"

    only = client.get("/api/admin/ingest-logs", params={"table_name": "never_registered"}).json()
    assert [e["job_id"] for e in only["logs"]] == ["0123456789abcdef"]
    assert client.get("/api/admin/ingest-logs",
                      params={"table_name": "../etc"}).status_code == 422
    assert client.get("/api/admin/ingest-logs",
                      params={"table_name": "no_such_table"}).json() == {"logs": [], "latest": {}}


def test_a_log_and_its_summary_download_as_attachments(client):
    settings = client.app.state.settings
    _plant(settings.ingest_log_dir, "never_registered", "0123456789abcdef", "failed",
           text="line one\nline two\n")
    response = client.get("/api/admin/ingest-logs/0123456789abcdef")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["content-disposition"] == (
        'attachment; filename="ingest_never_registered_0123456789abcdef.log"')
    assert response.text == "line one\nline two\n"

    response = client.get("/api/admin/ingest-logs/0123456789abcdef", params={"format": "json"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == (
        'attachment; filename="ingest_never_registered_0123456789abcdef.json"')
    assert response.json()["status"] == "failed"
    assert client.get("/api/admin/ingest-logs/0123456789abcdef",
                      params={"format": "xml"}).status_code == 422

    # The seed ingest's own log downloads by the URL its listing gives.
    _settle(client)
    entry = next(e for e in client.get("/api/admin/ingest-logs").json()["logs"]
                 if e["table_name"] == ss.BASELINE_TABLE)
    text = client.get(entry["url"]).text
    assert "---- summary ----" in text and "Status: done" in text
    assert client.get(entry["json_url"]).json()["job_id"] == entry["job_id"]


@pytest.mark.parametrize("job_id", [
    "../x", "%2e%2e%2f", "%2e%2e%2fconfig.json", "..%2F..%2Fetc%2Fpasswd", "%2Fetc%2Fpasswd",
    "/etc/passwd", "0123456789abcde", "0123456789abcdef0", "0123456789ABCDEF",
    "0123456789abcdeg", "*", "%00",
])
def test_anything_but_a_job_id_names_no_log(client, job_id):
    settings = client.app.state.settings
    _plant(settings.ingest_log_dir, "never_registered", "0123456789abcdef", "failed")
    for fmt in ("log", "json"):
        response = client.get(f"/api/admin/ingest-logs/{job_id}", params={"format": fmt})
        assert response.status_code in (404, 422), (job_id, response.status_code)


def test_a_matching_file_outside_the_logs_root_is_never_served(client, tmp_path):
    settings = client.app.state.settings
    root = settings.ingest_log_dir
    stamp = "20260101T000000Z"
    # Beside the root, not in it.
    outside = Path(settings.data_dir) / f"{stamp}_aaaaaaaaaaaaaaaa_create_new.log"
    outside.write_text("secret\n")
    # A symlink planted in a table folder, pointing out of the root.
    target = tmp_path / "elsewhere.log"
    target.write_text("secret\n")
    folder = root / "planted_link"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stamp}_bbbbbbbbbbbbbbbb_create_new.log").symlink_to(target)
    # A table folder that is itself a symlink out of the root.
    away = tmp_path / "away"
    away.mkdir()
    (away / f"{stamp}_cccccccccccccccc_create_new.log").write_text("secret\n")
    (root / "linked_folder").symlink_to(away, target_is_directory=True)
    try:
        for job_id in ("aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb", "cccccccccccccccc"):
            response = client.get(f"/api/admin/ingest-logs/{job_id}")
            assert response.status_code == 404, job_id
            assert "secret" not in response.text
        listed = {e["job_id"] for e in client.get("/api/admin/ingest-logs").json()["logs"]}
        assert not listed & {"aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb", "cccccccccccccccc"}
    finally:
        outside.unlink()
        (root / "linked_folder").unlink()
        shutil.rmtree(folder)


def test_details_are_rate_limited_within_a_stage_and_the_last_is_kept(unit_settings):
    job = _unit_job(job_id="3333333333333333")
    with telemetry.JobTelemetry(job, unit_settings) as tele:
        tele.stage("archive", "Writing the Parquet archive")
        for part in range(1, 51):
            tele.detail(f"row group {part} of 50")
        tele.stage("lattice", "Measuring the detector lattice")
        tele.detail("first detail of a new stage")
        job.status = jobs_mod.JOB_DONE
    text, doc = _read(job)
    assert "archive: row group 1 of 50" in text and "row group 2 of 50" not in text
    assert "lattice: first detail of a new stage" in text
    assert next(s for s in doc["stages"] if s["key"] == "archive")["detail"] == "row group 50 of 50"
    assert doc["status"] == "done" and doc["error"] is None


def test_the_log_says_whether_the_source_is_read_in_place():
    """The header's source line names the archive's placement when the submitter knew it."""
    from calosrv.ingest import telemetry as telemetry_mod

    assert telemetry_mod._placement_text(True) == "; read in place, not copied"
    assert telemetry_mod._placement_text(False) == "; copied into the archive"
    assert telemetry_mod._placement_text(None) == ""
