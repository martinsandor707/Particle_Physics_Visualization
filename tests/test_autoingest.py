"""The drop folder: each new file becomes an experiment once; nothing existing is touched.

The scan's decisions are checked against the ingested database with a job
store that only records what it is given, so every outcome can be provoked
without running an ingest. A booted server then shows the whole loop: a boot
queues the file, the worker ingests it, and the next scan skips it.
"""

from __future__ import annotations

import csv
import dataclasses
import logging
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from calosrv.db import naming
from calosrv.errors import ValidationError
from calosrv.ingest import autoingest

from conftest import SEED_CSV, SEED_FILE, TABLE, clean_boot_env, settled
from test_dataset_folder import V2, copy_fixture, edit_manifest, repack

OLD = time.time() - 3600  # long settled


class RecordingStore:
    """A job store that queues nothing: it records what the scan submits."""

    def __init__(self, active=()):
        self.submitted: list[dict] = []
        self.active = set(active)

    def active_names(self) -> set[str]:
        return set(self.active)

    def submit(self, **kwargs):
        self.submitted.append(kwargs)
        return SimpleNamespace(job_id=f"job{len(self.submitted)}")


@pytest.fixture
def drop(tmp_path):
    folder = tmp_path / "ingest"
    folder.mkdir()
    return folder


def _put(folder: Path, name: str, source: Path = SEED_CSV, mtime: float = OLD) -> Path:
    path = folder / name
    shutil.copyfile(source, path)
    os.utime(path, (mtime, mtime))
    return path


def _v37(folder: Path, name: str = "old_v37.csv") -> Path:
    path = folder / name
    with path.open("w", newline="") as handle:
        csv.writer(handle).writerow(["event_number", "x", "energy", "voxel_fA_pred"])
    os.utime(path, (OLD, OLD))
    return path


def _scan(ingested, drop, store=None, settle_s: int = 30):
    settings = dataclasses.replace(ingested["settings"], auto_ingest_dir=drop,
                                   auto_ingest_settle_s=settle_s)
    store = store or RecordingStore()
    report = autoingest.scan(ingested["database"], settings, store)
    return report, store, {e.file: e for e in report.entries}


# ---------------------------------------------------------------- names --


@pytest.mark.parametrize("stem, name", [
    ("production_20k", "production_20k"),
    ("Production-20k (v2)", "production_20k_v2"),
    ("hits all models", "hits_all_models"),
    ("2026_run", "exp_2026_run"),
    ("__edge__", "edge"),
    ("a" * 48, "a" * 48),
    # Over 48 characters: the first word and the last words that fit, then a
    # six-character fingerprint of the whole name.
    ("a" * 60, "a" * 41 + "_3e342c"),
])
def test_a_file_name_becomes_an_experiment_name(stem, name):
    assert naming.derive_experiment_name(stem) == name


def test_long_simulation_file_names_stay_distinct_and_readable():
    """All four s1/s2 electron files used to cut to one 48-character name."""
    stems = [
        "electron_standalone_N100000_M0_20GeV_reg_balanced_s1_v3",
        "electron_standalone_N100000_M0_20GeV_reg_balanced_aggr_s1_v3",
        "electron_standalone_N100000_M0_20GeV_reg_balanced_s2_v3",
        "electron_standalone_N100000_M0_20GeV_reg_balanced_aggr_s2_v3",
    ]
    names = [naming.derive_experiment_name(s) for s in stems]
    assert len(set(names)) == 4
    assert all(len(n) <= 48 for n in names)
    assert all(n.startswith("electron_") for n in names)
    assert all(all(c in "0123456789abcdef" for c in n[-6:]) and n[-7] == "_" for n in names)
    assert "_aggr_s1_v3_" in names[1] and "_s2_v3_" in names[2]
    # Stable across processes (blake2b, not the salted built-in hash).
    assert names == [naming.derive_experiment_name(s) for s in stems]


@pytest.mark.parametrize("stem", ["experiment", "run_s10", "---", ""])
def test_a_name_the_rules_refuse_is_not_bent_into_another(stem):
    with pytest.raises(ValidationError):
        naming.derive_experiment_name(stem)


# ------------------------------------------------------------- outcomes --


def test_a_new_file_is_queued_as_a_new_experiment(ingested, drop):
    _put(drop, "run7.csv")
    report, store, entries = _scan(ingested, drop)
    assert report.enabled and report.scanned_at
    assert entries["run7.csv"].action == "submitted"
    assert entries["run7.csv"].job_id == "job1"
    (submitted,) = store.submitted
    assert (submitted["table_name"], submitted["mode"], submitted["display_name"]) == (
        "run7", "create_new", "run7")
    assert submitted["delete_source"] is False, "the file belongs to whoever dropped it"
    assert submitted["origin"] == "drop_folder", "the registry row records where the file came from"
    assert submitted["staged"].path == drop / "run7.csv"


def test_an_existing_experiment_is_skipped_and_logged_as_specified(ingested, drop, caplog):
    _put(drop, f"{TABLE}.csv")
    with caplog.at_level(logging.INFO, logger="calosrv.ingest.autoingest"):
        _, store, entries = _scan(ingested, drop)
    assert entries[f"{TABLE}.csv"].action == "exists"
    assert store.submitted == []
    assert (f"Table '{TABLE}' already exists in database catalog. "
            "Skipping automatic ingestion.") in caplog.messages


def test_an_experiment_of_another_origin_is_never_called_changed_by_a_file_of_its_name(
        ingested, drop):
    """The fixture experiment has no source record and no archive part named for it: just existing."""
    _put(drop, f"{TABLE}.csv", mtime=time.time() - 7200)
    _, store, entries = _scan(ingested, drop)
    assert entries[f"{TABLE}.csv"].action == "exists" and store.submitted == []


def test_tables_without_a_registry_row_also_count_as_existing(ingested, drop):
    stray = naming.event_table("stray_tables")
    with ingested["database"].write_lock() as con:
        con.execute(f'CREATE TABLE "{stray}" AS SELECT 1 AS x')
    try:
        _put(drop, "stray_tables.csv")
        _, store, entries = _scan(ingested, drop)
        assert entries["stray_tables.csv"].action == "exists"
        assert "without a registry row" in entries["stray_tables.csv"].detail
        assert store.submitted == []
    finally:
        with ingested["database"].write_lock() as con:
            con.execute(f'DROP TABLE IF EXISTS "{stray}"')


def test_a_name_with_a_job_under_way_is_not_queued_twice(ingested, drop):
    _put(drop, "busy.csv")
    _, store, entries = _scan(ingested, drop, RecordingStore(active={"busy"}))
    assert entries["busy.csv"].action == "queued"
    assert store.submitted == []


def test_a_file_already_archived_under_another_name_is_not_ingested_again(ingested, drop):
    """The demonstration file is the ingested experiment's source: same name, same bytes."""
    _put(drop, SEED_FILE.name, source=SEED_FILE)
    _, store, entries = _scan(ingested, drop)
    entry = entries[SEED_FILE.name]
    assert entry.action == "same_source"
    assert f"'{TABLE}'" in entry.detail
    assert store.submitted == []


def test_a_file_still_being_written_waits_for_the_next_scan(ingested, drop):
    _put(drop, "arriving.csv", mtime=time.time())
    _, store, entries = _scan(ingested, drop, settle_s=30)
    assert entries["arriving.csv"].action == "unsettled"
    assert entries["arriving.csv"].detail.endswith("by a scan that then runs by itself, or with Scan now.")
    assert store.submitted == []


def test_hidden_temporary_and_other_files_are_passed_over(ingested, drop):
    for name in (".hidden.csv", "~lock.csv", "copying.csv.part", "notes.txt", "readme.md"):
        _put(drop, name)
    (drop / ".cache").mkdir()
    _put(drop / ".cache", "hidden_folder.csv")
    report, store, _ = _scan(ingested, drop)
    assert report.entries == [] and store.submitted == []


def test_a_sub_folder_without_a_manifest_is_reported_not_passed_over(ingested, drop):
    """It used to be skipped without a word; a folder of parts with no manifest is a likely mistake."""
    (drop / "nested").mkdir()
    _put(drop / "nested", "deeper.csv")
    report, store, entries = _scan(ingested, drop)
    assert [e.file for e in report.entries] == ["nested/"]
    entry = entries["nested/"]
    assert entry.action == "not_dataset" and entry.table_name is None
    assert entry.detail.startswith("A folder without _manifest.json.")
    assert store.submitted == []


def test_a_file_that_fails_its_checks_is_reported_not_queued(ingested, drop, part):
    _v37(drop)
    truncated = drop / "half.parquet"
    truncated.write_bytes(part.read_bytes()[: part.stat().st_size // 2])
    os.utime(truncated, (OLD, OLD))
    _, store, entries = _scan(ingested, drop)
    assert entries["old_v37.csv"].action == "rejected"
    assert "retired v37" in entries["old_v37.csv"].detail
    assert entries["half.parquet"].action == "rejected"
    assert "no footer" in entries["half.parquet"].detail
    assert store.submitted == []


def test_two_files_with_one_name_queue_only_the_first(ingested, drop, part):
    _put(drop, "twin.csv")
    _put(drop, "twin.parquet", source=part)
    _, store, entries = _scan(ingested, drop)
    assert entries["twin.csv"].action == "submitted"
    assert entries["twin.parquet"].action == "name_collision"
    assert len(store.submitted) == 1


def test_a_reserved_name_is_reported(ingested, drop):
    _put(drop, "experiment.csv")
    _, store, entries = _scan(ingested, drop)
    assert entries["experiment.csv"].action == "invalid_name"
    assert store.submitted == []


def test_the_scan_is_off_without_a_folder_and_says_why(ingested, tmp_path):
    settings = dataclasses.replace(ingested["settings"], auto_ingest_dir=None)
    report = autoingest.scan(ingested["database"], settings, RecordingStore())
    assert (report.enabled, report.reason) == (False, "CALOSRV_AUTO_INGEST_DIR is not set.")
    settings = dataclasses.replace(settings, auto_ingest_dir=tmp_path / "absent")
    report = autoingest.scan(ingested["database"], settings, RecordingStore())
    assert report.enabled is False and "does not exist" in report.reason


# ------------------------------------------------------------ dataset folders --


def test_a_dataset_folder_is_one_candidate_named_after_the_folder(ingested, drop, monkeypatch):
    copy_fixture(drop / "Pion-10x (v2)")
    sizes = []
    real = autoingest.space.check

    def counted(settings, source, fmt, **kwargs):
        need = real(settings, source, fmt, **kwargs)
        sizes.append((need.source_bytes, fmt, need.copied, need.name))
        return need

    monkeypatch.setattr(autoingest.space, "check", counted)
    report, store, entries = _scan(ingested, drop)
    entry = entries["Pion-10x (v2)/"]
    assert [e.file for e in report.entries] == ["Pion-10x (v2)/"]
    assert entry.action == "submitted" and entry.table_name == "pion_10x_v2"
    assert entry.detail.startswith("Queued as a dataset folder ingest (2 parts, ")
    assert "hits_all_models v2" in entry.detail and "1,000 rows" in entry.detail
    (submitted,) = store.submitted
    total = sum(p.stat().st_size for p in (drop / "Pion-10x (v2)").glob("part-*.parquet"))
    assert submitted["table_name"] == "pion_10x_v2" and submitted["mode"] == "create_new"
    assert submitted["display_name"] == "Pion-10x (v2)"
    assert submitted["delete_source"] is False, "a folder is read in place and never deleted"
    assert submitted["origin"] == "drop_folder"
    assert submitted["staged"].path == drop / "Pion-10x (v2)"
    assert submitted["staged"].original_name == "Pion-10x (v2)/"
    assert submitted["staged"].size_bytes == total
    assert submitted["source_meta"] == {"kind": "dataset", "parts": 2, "bytes": total,
                                        "schema": "hits_all_models v2", "referenced": True}
    assert (submitted["kind"], submitted["schema"]) == ("two_shower_hits", "hits_all_models v2")
    assert sizes == [(total, "dataset", False, "pion_10x_v2")], \
        "the free-space check takes the listed parts' total, read in place: no archive copy"
    assert entry.detail.endswith(autoingest.READ_IN_PLACE)


def test_a_parquet_file_is_queued_to_be_read_in_place_and_a_csv_to_be_copied(ingested, drop):
    _put(drop, "in_place.parquet", source=SEED_FILE)
    _put(drop, "copied.csv")
    _, store, entries = _scan(ingested, drop)
    meta = {s["table_name"]: s["source_meta"] for s in store.submitted}
    assert meta == {"in_place": {"referenced": True}, "copied": {"referenced": False}}
    assert entries["in_place.parquet"].detail.endswith(autoingest.READ_IN_PLACE)
    assert not entries["copied.csv"].detail.endswith(autoingest.READ_IN_PLACE)


def test_a_folder_settles_on_its_newest_listed_file(ingested, drop):
    folder = copy_fixture(drop / "fresh_manifest")
    settled(folder / "_manifest.json", 5)
    other = copy_fixture(drop / "fresh_part")
    settled(other / "part-00001.parquet", 5)
    quiet = copy_fixture(drop / "fresh_stray")
    settled(quiet / "part-00000.parquet", 3600)
    (quiet / "part-00007.parquet").write_bytes(b"stale")       # unlisted: its time is not read
    _, store, entries = _scan(ingested, drop, settle_s=30)
    assert entries["fresh_manifest/"].action == "unsettled"
    assert entries["fresh_part/"].action == "unsettled"
    assert entries["fresh_manifest/"].detail.startswith("Modified 5 s ago.")
    assert entries["fresh_stray/"].action == "submitted"
    assert [s["table_name"] for s in store.submitted] == ["fresh_stray"]


def test_an_incomplete_folder_is_reported_and_never_submitted(ingested, drop):
    missing = copy_fixture(drop / "half_there")
    (missing / "part-00001.parquet").unlink()
    short = copy_fixture(drop / "still_copying")
    part = short / "part-00000.parquet"
    part.write_bytes(part.read_bytes()[:4096])
    settled(part)
    _, store, entries = _scan(ingested, drop)
    assert entries["half_there/"].action == "incomplete"
    assert entries["half_there/"].detail.startswith(
        "The dataset folder is incomplete: 1 of 2 parts present (part-00001.parquet is missing).")
    assert entries["still_copying/"].action == "incomplete"
    assert "part-00000.parquet is 4,096 of its" in entries["still_copying/"].detail
    assert store.submitted == []


def test_a_folder_whose_manifest_breaks_a_rule_is_rejected(ingested, drop):
    bad = copy_fixture(drop / "bad_manifest")
    edit_manifest(bad, lambda m: m["parts"][1].update(file="../escape.parquet"))
    _, store, entries = _scan(ingested, drop)
    assert entries["bad_manifest/"].action == "rejected"
    assert "part-NNNNN.parquet, inside the folder itself" in entries["bad_manifest/"].detail
    assert store.submitted == []


def test_a_folder_already_archived_under_another_name_is_its_twin_by_manifest_digest(
        ingested, drop, tmp_path):
    from calosrv.db.bootstrap import drop_experiment
    from calosrv.ingest import pipeline

    first = copy_fixture(tmp_path / "twin_source")
    with ingested["database"].write_lock() as con:
        assert pipeline.run_ingest(con, ingested["settings"], "twin_source", first,
                                   build_sample=False).ok
    try:
        copy_fixture(drop / "twin_copy")                  # the same manifest, another name
        repack(V2, drop / "twin_other")                   # the same rows packaged again
        _, store, entries = _scan(ingested, drop)
        assert entries["twin_copy/"].action == "same_source"
        assert entries["twin_copy/"].detail.startswith("This dataset folder (2 parts, ")
        assert "already archived as experiment 'twin_source'" in entries["twin_copy/"].detail
        assert entries["twin_other/"].action == "submitted"
        assert [s["table_name"] for s in store.submitted] == ["twin_other"]
    finally:
        with ingested["database"].write_lock() as con:
            drop_experiment(con, "twin_source", ingested["settings"])


def test_a_folder_and_a_file_of_one_name_give_the_name_to_the_folder(ingested, drop, part):
    _put(drop, "both.parquet", source=part)
    copy_fixture(drop / "both")
    _, store, entries = _scan(ingested, drop)
    assert entries["both/"].action == "submitted"
    assert entries["both.parquet"].action == "name_collision"
    assert entries["both.parquet"].detail == "both/ already takes the name 'both' in this scan."
    assert len(store.submitted) == 1


@pytest.fixture
def worker(ingested, monkeypatch):
    """A real job store on the shared database, with warming and the analysis hook stubbed."""
    from calosrv.ingest import jobs as jobs_mod
    from calosrv.modelruns import jobs as modelruns_jobs
    from calosrv.query import warming

    monkeypatch.setattr(warming, "warm", lambda *a, **k: None)
    monkeypatch.setattr(modelruns_jobs, "after_ready", lambda name: None)
    database = type("Db", (), {
        "settings": ingested["settings"],
        "write_lock": staticmethod(ingested["database"].write_lock),
        "read_cursor": staticmethod(ingested["database"].read_cursor),
    })()
    store = jobs_mod.JobStore(database)
    yield store
    store.shutdown()


def _finished(job, timeout: float = 120.0):
    end = time.time() + timeout
    while job.finished_at is None and time.time() < end:
        time.sleep(0.05)
    assert job.finished_at is not None, "the job did not finish"
    return job


def test_a_folder_is_never_deleted_after_its_ingest_or_after_a_failure(ingested, drop, worker):
    from calosrv.db.bootstrap import drop_experiment
    from calosrv.ingest.stream import StagedFile

    folder = copy_fixture(drop / "kept_run")
    listing = sorted(p.name for p in folder.iterdir())
    _scan(ingested, drop, store=worker)
    job = _finished(worker.latest_for("kept_run"))
    try:
        assert job.status == "done", job.error
        assert job.source_meta["kind"] == "dataset" and job.source_meta["parts"] == 2
        assert sorted(p.name for p in folder.iterdir()) == listing

        # A caller that asks for the source to be deleted still cannot delete a folder,
        # and neither can a failure.
        broken = copy_fixture(drop / "broken_run")
        (broken / "part-00001.parquet").unlink()
        failed = _finished(worker.submit(
            table_name="broken_run", mode="create_new", delete_source=True,
            staged=StagedFile(path=broken, original_name="broken_run/", size_bytes=1)))
        assert failed.status == "failed" and "incomplete: 1 of 2 parts present" in failed.error
        assert sorted(p.name for p in broken.iterdir()) == ["_manifest.json", "part-00000.parquet"]
        done = _finished(worker.submit(
            table_name="asked_to_delete", mode="create_new", delete_source=True,
            staged=StagedFile(path=folder, original_name="kept_run/", size_bytes=1)))
        assert done.status == "done", done.error
        assert sorted(p.name for p in folder.iterdir()) == listing
    finally:
        with ingested["database"].write_lock() as con:
            for name in ("kept_run", "broken_run", "asked_to_delete"):
                drop_experiment(con, name, ingested["settings"])


@pytest.fixture(scope="module")
def part(ingested) -> Path:
    from calosrv.db import archive

    return archive.part_paths(ingested["settings"], ingested["table"])[0]


# -------------------------------------------------- a booted server loop --


@pytest.fixture(scope="module")
def auto_client(tmp_path_factory):
    """A server whose drop folder holds one new dataset and one retired-schema file."""
    from fastapi.testclient import TestClient

    from calosrv.app import create_app
    from calosrv.config import load_settings
    from calosrv.db.connection import reset_database
    from calosrv.ingest.jobs import reset_job_store
    from calosrv.query.cache import reset_cache

    reset_database()
    reset_job_store()
    reset_cache()
    clean_boot_env()
    folder = tmp_path_factory.mktemp("drop")
    _put(folder, "dropped_run.csv")
    _v37(folder)
    os.environ["CALOSRV_DATA_DIR"] = str(tmp_path_factory.mktemp("auto-data"))
    os.environ["DUCKDB_MEMORY_GB"] = "2"
    os.environ["CALOSRV_SEED_CSV"] = str(SEED_CSV)
    os.environ["CALOSRV_AUTO_INGEST_DIR"] = str(folder)

    with TestClient(create_app(load_settings())) as client:
        for _ in range(240):
            names = {e["table_name"]: e["status"]
                     for e in client.get("/api/experiments").json()["experiments"]}
            if names.get("dropped_run") in ("ready", "failed"):
                break
            time.sleep(0.25)
        yield client

    reset_database()
    reset_job_store()
    reset_cache()
    clean_boot_env()


def test_a_boot_ingests_the_new_file_and_reports_the_rest(auto_client):
    names = {e["table_name"]: e for e in auto_client.get("/api/experiments").json()["experiments"]}
    assert names["dropped_run"]["status"] == "ready"
    assert names["dropped_run"]["display_name"] == "dropped_run"
    report = auto_client.get("/api/admin/config").json()["auto_ingest"]
    assert report["enabled"] is True
    actions = {e["file"]: e["action"] for e in report["entries"]}
    assert actions == {"dropped_run.csv": "submitted", "old_v37.csv": "rejected"}


def _settled_jobs(client, timeout_s: float = 60.0) -> list:
    """The job list once every job has finished: ``finished_at`` is set last, after the
    warming and the ingest log close, so a snapshot taken before it can differ from the next."""
    end = time.time() + timeout_s
    jobs = client.get("/api/upload").json()["jobs"]
    while any(job["finished_at"] is None for job in jobs) and time.time() < end:
        time.sleep(0.05)
        jobs = client.get("/api/upload").json()["jobs"]
    assert all(job["finished_at"] is not None for job in jobs), "a boot-time job did not finish"
    return jobs


def test_scanning_again_changes_nothing(auto_client):
    before = _settled_jobs(auto_client)
    response = auto_client.post("/api/admin/auto-ingest/scan")
    assert response.status_code == 200, response.text
    actions = {e["file"]: e["action"] for e in response.json()["entries"]}
    assert actions == {"dropped_run.csv": "exists", "old_v37.csv": "rejected"}
    assert auto_client.get("/api/upload").json()["jobs"] == before, "no job may be queued"


def test_scan_now_is_refused_when_the_scanner_is_off(client):
    response = client.post("/api/admin/auto-ingest/scan")
    assert response.status_code == 409
    assert "CALOSRV_AUTO_INGEST_DIR" in response.json()["detail"]


# ------------------------------------------- arrivals just before a boot --


def _settings(ingested, drop, settle_s):
    return dataclasses.replace(ingested["settings"], auto_ingest_dir=drop, auto_ingest_settle_s=settle_s)


def test_a_file_still_settling_is_scanned_again_once_it_has(ingested, drop):
    """A dataset downloaded moments before the boot is still queued at that boot."""
    _put(drop, "arriving.csv", mtime=time.time())
    settings = _settings(ingested, drop, settle_s=1)
    store = RecordingStore()
    first = autoingest.scan(ingested["database"], settings, store)
    assert {e.file: e.action for e in first.entries} == {"arriving.csv": "unsettled"}

    published = []
    watch = autoingest.SettleWatch(ingested["database"], settings, store, publish=published.append)
    try:
        assert watch.delay_s == 2.0
        assert watch.after(first) is True
        deadline = time.time() + 15
        while not published and time.time() < deadline:
            time.sleep(0.05)
    finally:
        watch.stop()
    assert published, "the follow-up scan never ran"
    assert {e.file: e.action for e in published[0].entries} == {"arriving.csv": "submitted"}
    assert len(store.submitted) == 1, "queued once, by the follow-up"
    assert len(published) == 1, "nothing was left settling, so nothing more is scheduled"


def test_nothing_settling_schedules_nothing_and_stop_cancels_a_pending_scan(ingested, drop):
    _put(drop, "settled.csv")
    settings = _settings(ingested, drop, settle_s=1)
    published = []
    watch = autoingest.SettleWatch(ingested["database"], settings, RecordingStore(), publish=published.append)
    assert watch.after(autoingest.scan(ingested["database"], settings, RecordingStore())) is False

    _put(drop, "arriving.csv", mtime=time.time())
    assert watch.after(autoingest.scan(ingested["database"], settings, RecordingStore())) is True
    watch.stop()
    time.sleep(watch.delay_s + 0.5)
    assert published == [], "a stopped watch scans no more"
    assert watch.after(autoingest.scan(ingested["database"], settings, RecordingStore())) is False
