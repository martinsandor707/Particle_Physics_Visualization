"""The free-space preflight (``calosrv/ingest/space.py``): its rule, its sentence, and every place that asks it.

A Parquet file or a dataset folder of ``S`` bytes needs
``(2.0·S + min(T, S) + (S if copied else 0)) × m`` free, ``T`` being DuckDB's spill
cap and ``m`` ``CALOSRV_SPACE_CHECK_MULTIPLIER`` (0 skips the check); a CSV keeps
its factor. The rule is held here in numbers, then at each queue point - the
drop-folder scan, Re-ingest, Upload before and after staging, "Already on the
server", the command line - and in the worker, which checks again before its first
write. Free space is faked through ``space._free``, the module's one measurement.
"""

from __future__ import annotations

import dataclasses
import shutil
import time

import pytest

from calosrv.db import archive, bootstrap, registry
from calosrv.errors import InsufficientStorageError
from calosrv.ingest import formats, pipeline, space

from conftest import SEED_CSV, SEED_FILE, rewrite_parquet, settled
from test_autoingest import RecordingStore
from test_dataset_folder import copy_fixture

GB = 1_000_000_000
#: A spill cap larger than any source here, so ``min(T, S)`` is ``S``.
BIG_CAP = 10 ** 15


def _with(ingested, **changes):
    return dataclasses.replace(ingested["settings"], **changes)


def _free_is(monkeypatch, free: int) -> None:
    monkeypatch.setattr(space, "_free", lambda directory: free)


# ------------------------------------------------------------------ the rule --


@pytest.mark.parametrize("size, copied, expected", [
    (101 * GB, False, 303 * GB),
    (101 * GB, True, 404 * GB),
    (134_100_000_000, False, 402_300_000_000),
    (134_100_000_000, True, 536_400_000_000),
])
def test_a_parquet_source_needs_twice_itself_for_the_tables_plus_spill_plus_its_copy(
        ingested, size, copied, expected):
    for fmt in (formats.PARQUET, formats.DATASET):
        need = space.required_bytes(ingested["settings"], size, fmt, copied=copied,
                                    temp_cap=BIG_CAP)
        assert need.required_bytes == expected
        assert need.spill_bytes == size and need.copied is copied


def test_a_spill_cap_below_the_source_is_the_allowance(ingested):
    need = space.required_bytes(ingested["settings"], 101 * GB, formats.DATASET, copied=False,
                                temp_cap=40 * GB)
    assert need.spill_bytes == 40 * GB and need.required_bytes == 242 * GB
    measured = space.required_bytes(_with(ingested, max_temp_gb=7.0), 101 * GB, formats.PARQUET,
                                    copied=True)
    assert measured.spill_bytes == 7 * GB, "CALOSRV_MAX_TEMP_GB bounds T, as the ingest applies it"
    assert measured.required_bytes == 2 * 101 * GB + 7 * GB + 101 * GB


def test_the_multiplier_scales_the_ingest_and_zero_skips_the_check(ingested, monkeypatch):
    scaled = space.required_bytes(_with(ingested, space_check_multiplier=1.5), 100 * GB,
                                  formats.PARQUET, copied=False, temp_cap=BIG_CAP)
    assert scaled.required_bytes == 450 * GB
    off = _with(ingested, space_check_multiplier=0.0)
    assert space.required_bytes(off, 100 * GB, formats.PARQUET, copied=True).required_bytes == 0

    def never(directory):
        raise AssertionError("a skipped check measures nothing")

    monkeypatch.setattr(space, "_free", never)
    assert space.check(off, None, formats.PARQUET, copied=True, size=10 ** 15) is None


def test_a_csv_keeps_its_factor(ingested):
    settings = ingested["settings"]
    size = 8 * GB
    local = space.required_bytes(settings, size, formats.CSV, copied=True)
    assert local.required_bytes == int(settings.local_headroom_factor * size)
    staged = space.required_bytes(settings, size, formats.CSV, copied=True, staged=True)
    assert staged.required_bytes == int(settings.disk_headroom_factor * size)
    doubled = space.required_bytes(_with(ingested, space_check_multiplier=2.0), size, formats.CSV,
                                   copied=True, staged=True)
    assert doubled.required_bytes == 2 * staged.required_bytes


def test_an_upload_adds_its_staged_copy_and_credits_what_is_already_on_the_volume(ingested):
    """Today's ``factor - 1`` before staging (the spool held) and ``factor - 2`` after."""
    settings, size = ingested["settings"], 10 * GB
    ingest = space.required_bytes(settings, size, formats.PARQUET, copied=True, temp_cap=BIG_CAP)
    before = space.required_bytes(settings, size, formats.PARQUET, copied=True, staged=True,
                                  held_bytes=size, temp_cap=BIG_CAP)
    after = space.required_bytes(settings, size, formats.PARQUET, copied=True, staged=True,
                                 held_bytes=2 * size, temp_cap=BIG_CAP)
    assert (ingest.required_bytes, before.required_bytes, after.required_bytes) == (
        40 * GB, 40 * GB, 30 * GB)
    csv_before = space.required_bytes(settings, size, formats.CSV, copied=True, staged=True,
                                      held_bytes=size)
    csv_after = space.required_bytes(settings, size, formats.CSV, copied=True, staged=True,
                                     held_bytes=2 * size)
    factor = settings.disk_headroom_factor
    assert (csv_before.required_bytes, csv_after.required_bytes) == (
        int((factor - 1) * size), int((factor - 2) * size))


# --------------------------------------------------------------- the sentence --


def test_the_refusal_names_every_term_in_gigabytes(ingested, monkeypatch):
    _free_is(monkeypatch, 280_500_000_000)       # T is half of it: above the source's size
    settings = ingested["settings"]
    with pytest.raises(InsufficientStorageError) as info:
        space.check(settings, None, formats.DATASET, copied=False, size=134_100_000_000,
                    name="pion_hits_10x")
    assert info.value.detail == (
        "Ingesting pion_hits_10x needs about 402.3 GB free on the data volume (2 × 134.1 GB "
        "for the DuckDB tables + 134.1 GB of spill allowance; the parts are read in place), "
        "but 280.5 GB is available.")
    assert info.value.extra == {"required_bytes": 402_300_000_000, "free_bytes": 280_500_000_000}
    assert info.value.status_code == 507

    with pytest.raises(InsufficientStorageError) as info:
        space.check(settings, None, formats.PARQUET, copied=True, size=134_100_000_000,
                    name="pion_hits_10x")
    assert info.value.detail == (
        "Ingesting pion_hits_10x needs about 536.4 GB free on the data volume (2 × 134.1 GB "
        "for the DuckDB tables + 134.1 GB of spill allowance + 134.1 GB for the archive copy), "
        "but 280.5 GB is available.")

    with pytest.raises(InsufficientStorageError) as info:
        space.check(settings, None, formats.PARQUET, copied=False, size=134_100_000_000,
                    name="one_file")
    assert info.value.detail.endswith("; the file is read in place), but 280.5 GB is available.")

    _free_is(monkeypatch, 5 * GB)
    with pytest.raises(InsufficientStorageError) as info:
        space.check(settings, None, formats.CSV, copied=True, staged=True, size=4 * GB,
                    held_bytes=4 * GB, name="csv_run")
    assert info.value.detail == (
        "Ingesting csv_run needs about 8.0 GB free on the data volume (3 × the CSV's 4.0 GB for "
        "the archive, the derived tables and the write-ahead log, the staged upload included, "
        "less 4.0 GB already on the volume), but 5.0 GB is available.")
    assert space.check(settings, None, formats.CSV, copied=True, size=4 * GB) is not None


def test_the_advertised_factors_never_promise_less_than_the_checks_require(ingested):
    for m in (1.0, 1.5, 0.0):
        settings = _with(ingested, space_check_multiplier=m)
        for fmt in formats.FORMATS:
            upload = space.advertised_factor(settings, fmt, copied=True, staged=True)
            local = space.advertised_factor(settings, fmt, copied=True, staged=False)
            for size in (1, 10 ** 6, 101 * GB):
                for cap in (1, 10 ** 9, BIG_CAP):
                    # The check rounds up to a whole byte; the quote is a multiple.
                    worst = space.required_bytes(settings, size, fmt, copied=True, staged=True,
                                                 temp_cap=cap).required_bytes
                    assert upload * size >= worst - 1, (m, fmt, size, cap)
                    here = space.required_bytes(settings, size, fmt, copied=True,
                                                temp_cap=cap).required_bytes
                    assert local * size >= here - 1, (m, fmt, size, cap)
    settings = ingested["settings"]
    assert space.advertised_factor(settings, formats.PARQUET, copied=True, staged=True) == 5.0
    assert space.advertised_factor(settings, formats.PARQUET, copied=True, staged=False) == 4.0
    assert space.advertised_factor(settings, formats.CSV, copied=True, staged=True) == 3.0


def test_upload_info_quotes_the_factors_the_server_checks(client):
    body = client.get("/api/upload-info").json()
    assert body["headroom_factors"] == {"csv": 3.0, "parquet": 5.0}
    assert body["local_headroom_factors"]["parquet"] == 4.0
    assert body["headroom_factor"] == 3.0 and "5 times a Parquet file's" in body["warning"]


# ----------------------------------------------------------- the queue points --


def test_the_drop_folder_scan_reports_no_space_for_a_file_and_a_folder(ingested, tmp_path,
                                                                        monkeypatch):
    from calosrv.ingest import autoingest

    drop = tmp_path / "drop"
    drop.mkdir()
    settled(shutil.copyfile(SEED_FILE, drop / "tight_file.parquet"))
    copy_fixture(drop / "tight_fold")
    _free_is(monkeypatch, 1000)
    settings = _with(ingested, auto_ingest_dir=drop, auto_ingest_settle_s=0)
    store = RecordingStore()
    report = autoingest.scan(ingested["database"], settings, store)
    entries = {e.file: e for e in report.entries}
    assert store.submitted == []
    for label, name, tail in (("tight_file.parquet", "tight_file", "the file is read in place"),
                              ("tight_fold/", "tight_fold", "the parts are read in place")):
        entry = entries[label]
        assert entry.action == "no_space", entry
        assert entry.detail.startswith(f"Ingesting {name} needs about "), entry.detail
        assert f"; {tail}), but 0.0 GB is available." in entry.detail


def test_the_worker_checks_again_before_its_first_write(ingested, tmp_path, monkeypatch):
    """A job queued while there was room is refused when the room has gone by the time it runs."""
    source = settled(shutil.copyfile(SEED_FILE, tmp_path / "late_run.parquet"))
    before = source.read_bytes()
    _free_is(monkeypatch, 1000)
    with ingested["database"].write_lock() as con:
        with pytest.raises(InsufficientStorageError) as info:
            # As the job workers call it: they no longer opt out of the check.
            pipeline.run_ingest(con, ingested["settings"], "late_run", source)
    assert info.value.detail.startswith("Ingesting late_run needs about ")
    assert "+ 0.0 GB for the archive copy" in info.value.detail
    with ingested["database"].read_cursor() as con:
        assert registry.get_experiment(con, "late_run") is None, "nothing was written"
    assert not archive.archive_path(ingested["settings"], "late_run").exists()
    assert source.read_bytes() == before


def test_check_space_false_is_an_explicit_opt_out(ingested, tmp_path, monkeypatch):
    """A caller that has just made the same check may skip it; nothing else does."""
    seen = []
    monkeypatch.setattr(pipeline.space, "check", lambda *a, **k: seen.append(k))
    source = settled(shutil.copyfile(SEED_FILE, tmp_path / "opt_out.parquet"))
    with ingested["database"].write_lock() as con:
        try:
            pipeline.run_ingest(con, ingested["settings"], "opt_out", source, check_space=False)
            assert seen == []
            pipeline.run_ingest(con, ingested["settings"], "opt_out", source, force_reingest=True)
            assert len(seen) == 1
        finally:
            # The session's database is shared: leave no experiment behind.
            bootstrap.drop_experiment(con, "opt_out", ingested["settings"])


def test_a_queued_job_whose_space_vanished_fails_with_the_sentence(ingested, tmp_path,
                                                                   monkeypatch):
    from calosrv.ingest import jobs as jobs_mod
    from calosrv.ingest.stream import StagedFile
    from calosrv.modelruns import jobs as modelruns_jobs
    from calosrv.query import warming

    monkeypatch.setattr(warming, "warm", lambda *a, **k: None)
    monkeypatch.setattr(modelruns_jobs, "after_ready", lambda name: None)
    source = settled(shutil.copyfile(SEED_FILE, tmp_path / "queued_run.parquet"))
    database = type("Db", (), {
        "settings": ingested["settings"],
        "write_lock": staticmethod(ingested["database"].write_lock),
        "read_cursor": staticmethod(ingested["database"].read_cursor),
    })()
    store = jobs_mod.JobStore(database)
    try:
        _free_is(monkeypatch, 1000)                       # the room went after the queue point
        job = store.submit(table_name="queued_run", mode="create_new", delete_source=False,
                           staged=StagedFile(path=source, original_name=source.name,
                                             size_bytes=source.stat().st_size))
        end = time.time() + 60
        while job.finished_at is None and time.time() < end:
            time.sleep(0.05)
        assert job.status == "failed"
        assert job.error.startswith("Ingesting queued_run needs about "), job.error
    finally:
        store.shutdown()
    with ingested["database"].read_cursor() as con:
        record = registry.get_experiment(con, "queued_run")
    assert record is None or record.status == registry.STATUS_FAILED
    assert source.is_file()


def test_the_re_ingest_worker_checks_again_and_leaves_the_experiment_as_it_was(
        ingested, tmp_path, monkeypatch):
    from calosrv.db.bootstrap import drop_experiment
    from calosrv.ingest import source_state as ss

    drop = tmp_path / "drop"
    drop.mkdir()
    settings = _with(ingested, auto_ingest_dir=drop, auto_ingest_settle_s=0)
    source = settled(rewrite_parquet(SEED_FILE, drop / "tight_swap.parquet", compression="zstd"))
    spec = ss.origin_spec(settings, ss.ORIGIN_DROP_FOLDER, source)
    with ingested["database"].write_lock() as con:
        assert pipeline.run_ingest(con, settings, "tight_swap", source, build_sample=False,
                                   provenance={**spec, "job_id": "first"}).ok
    try:
        manifest = (archive.archive_path(settings, "tight_swap") / "manifest.json").read_bytes()
        rewrite_parquet(SEED_FILE, source, event_shift=1000)
        _free_is(monkeypatch, 1000)
        with ingested["database"].write_lock() as con:
            with pytest.raises(InsufficientStorageError) as info:
                pipeline.reingest_atomic(con, settings, "tight_swap", source,
                                         source_name=source.name, provenance=spec, job_id="new",
                                         build_sample=False)
        assert "; the file is read in place)" in info.value.detail
        assert (archive.archive_path(settings, "tight_swap") / "manifest.json").read_bytes() \
            == manifest
        with ingested["database"].read_cursor() as con:
            record = registry.get_experiment(con, "tight_swap")
        assert record.is_ready and record.source_info["job_id"] == "first"
    finally:
        with ingested["database"].write_lock() as con:
            drop_experiment(con, "tight_swap", settings)


def test_the_command_line_refuses_before_it_opens_the_database(ingested, tmp_path, monkeypatch):
    from calosrv.ingest import cli

    folder = copy_fixture(tmp_path / "cli_tight")
    monkeypatch.setattr(cli, "load_settings", lambda: ingested["settings"])

    def no_database(settings):
        raise AssertionError("the preflight answers before the database is opened")

    monkeypatch.setattr(cli, "get_database", no_database)
    _free_is(monkeypatch, 1000)
    args = cli.build_parser().parse_args(
        ["--input", str(folder), "--table", "cli_tight", "--direct", "--no-sample"])
    with pytest.raises(InsufficientStorageError) as info:
        cli.run(args)
    assert info.value.detail.startswith("Ingesting cli_tight needs about ")
    assert "for the archive copy" in info.value.detail, "outside the drop folder: copied"
    assert cli.main(["--input", str(folder), "--table", "cli_tight", "--direct"]) == 2


def test_upload_is_refused_before_and_after_staging(source_client, monkeypatch):
    client, database = source_client["client"], source_client["database"]
    staging = database.settings.staging_dir
    before = sorted(staging.iterdir())
    _free_is(monkeypatch, 1000)
    early = client.post("/api/upload", files={"file": ("tight.csv", SEED_CSV.read_bytes(),
                                                        "text/csv")},
                        data={"table_name": "tight_upload", "mode": "create_new"})
    assert early.status_code == 507, early.text
    assert early.json()["detail"].startswith("Ingesting tight_upload needs about ")
    assert "the staged upload included" in early.json()["detail"]
    assert sorted(staging.iterdir()) == before, "refused before a byte was staged"

    answers = iter([10 ** 15])                          # room before staging, none after

    monkeypatch.setattr(space, "_free", lambda directory: next(answers, 1000))
    late = client.post("/api/upload", files={"file": ("tight.csv", SEED_CSV.read_bytes(),
                                                       "text/csv")},
                       data={"table_name": "tight_upload", "mode": "create_new"})
    assert late.status_code == 507, late.text
    assert "already on the volume" in late.json()["detail"]
    assert sorted(staging.iterdir()) == before, "the staged file is deleted with the refusal"
    with database.read_cursor() as con:
        assert registry.get_experiment(con, "tight_upload") is None


def test_already_on_the_server_and_re_ingest_are_refused(source_client, monkeypatch):
    client, drop = source_client["client"], source_client["drop"]
    _free_is(monkeypatch, 1000)
    reply = client.post("/api/ingest-local", data={
        "path": "local_run.parquet", "table_name": "tight_local", "mode": "create_new"})
    assert reply.status_code == 507, reply.text
    assert reply.json()["detail"].startswith("Ingesting tight_local needs about ")
    assert "for the archive copy" in reply.json()["detail"], "the local folder is copied"

    monkeypatch.undo()
    path = drop / "dropped_run.parquet"
    rewrite_parquet(SEED_FILE, path.with_suffix(".tmp.parquet"), event_shift=7,
                    compression="snappy")
    shutil.move(path.with_suffix(".tmp.parquet"), path)
    settled(path, 600)
    _free_is(monkeypatch, 1000)
    full = client.post("/api/admin/experiments/dropped_run/reingest")
    assert full.status_code == 507, full.text
    detail = full.json()["detail"]
    assert detail.startswith("Ingesting dropped_run needs about ")
    assert "; the file is read in place)" in detail, "a drop-folder file is referenced"
    assert "A re-ingest keeps the old and the new copy side by side" in detail
