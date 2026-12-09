"""Drop-folder Parquet sources archived by reference: read in place, never copied, deleted or modified.

A Parquet file or a dataset folder in the drop folder (outside the data directory) is
not copied into ``data/archive/<name>/``: its manifest entries reference the source
(``archive.should_reference``), and every reader reads it through the projection a
copy would have written (``archive.read_relation``). These tests hold:

* **equality** - a referenced v1 file, the v2 dataset folder, a standalone hits file
  and an aggregate derive the tables of the same source copied from outside the drop
  folder; a rebuild from the references equals the ingest; the served payloads and
  the XGBoost pairing's event ids read the same;
* **safety** - the SHA-256 of every source file is unchanged by every archive
  operation, crashes included, and ``archive.unlink_owned`` refuses a source, a path
  outside the archive and a link leading out;
* **broken references** - a changed or missing source blocks rebuild and append with
  the Admin sentence while the experiment is served, the Admin row says so, and a
  source changed between the load and the commit fails the job;
* **old manifests** load and round-trip byte for byte.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import math
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

import contract_check
from calosrv.db import archive, naming, registry
from calosrv.db.bootstrap import bootstrap, drop_experiment
from calosrv.errors import ConflictError, IngestError
from calosrv.ingest import dataset_folder as df
from calosrv.ingest import formats, load, pipeline, recipes
from calosrv.ingest import source_state as ss

from conftest import SEED_FILE, rewrite_parquet, settled
from test_dataset_folder import V1, V2, copy_fixture, edit_manifest, repack

BASELINE = "experiment_baseline"


# ------------------------------------------------------------------ helpers --


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sources(root: Path) -> dict[str, str]:
    """The SHA-256 of every file below ``root``: what no archive operation may change."""
    return {p.relative_to(root).as_posix(): sha256(p)
            for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()}


@pytest.fixture
def ref(ingested, tmp_path):
    """The shared database with a drop folder of its own, outside the data directory.

    ``settings`` reference what lies in ``drop``; ``outside`` holds the copies the
    equality tests ingest the copied way. ``made`` lists the experiments to drop.
    """
    drop, outside = tmp_path / "drop", tmp_path / "outside"
    drop.mkdir()
    outside.mkdir()
    settings = dataclasses.replace(ingested["settings"], auto_ingest_dir=drop,
                                   auto_ingest_settle_s=0)
    ns = SimpleNamespace(database=ingested["database"], settings=settings, drop=drop,
                         outside=outside, made=[])
    yield ns
    with ns.database.write_lock() as con:
        for name in ns.made:
            drop_experiment(con, name, settings)


def _ingest(ns, name: str, source: Path, **kwargs):
    if name not in ns.made:
        ns.made.append(name)
    kwargs.setdefault("build_sample", True)
    with ns.database.write_lock() as con:
        return pipeline.run_ingest(con, ns.settings, name, source, **kwargs)


def _rebuild(ns, name: str):
    with ns.database.write_lock() as con:
        return pipeline.rebuild_atomic(con, ns.settings, name)


def _same(a, b, double: bool) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        # A stored REAL is exact; a DOUBLE aggregate may move in its last bits with the
        # order of a multi-threaded sum.
        return a == b or (double and math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12))
    return a == b


def assert_equal_tables(database, a: str, b: str) -> int:
    """Every derived table of ``a`` equals ``b``'s, row for row, order aside. Returns the tables compared."""
    compared = 0
    with database.read_cursor() as con:
        present = {r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables").fetchall()}
        for left_name, right_name in zip(naming.all_tables(a), naming.all_tables(b)):
            assert (left_name in present) == (right_name in present), (left_name, right_name)
            if left_name not in present:
                continue
            types = [r[1] for r in con.execute(f'DESCRIBE "{left_name}"').fetchall()]
            assert types == [r[1] for r in con.execute(f'DESCRIBE "{right_name}"').fetchall()]
            left = con.execute(f'SELECT * FROM "{left_name}" ORDER BY ALL').fetchall()
            right = con.execute(f'SELECT * FROM "{right_name}" ORDER BY ALL').fetchall()
            assert len(left) == len(right), left_name
            for row_a, row_b in zip(left, right):
                bad = [(i, x, y) for i, (x, y, t) in enumerate(zip(row_a, row_b, types))
                       if not _same(x, y, t == "DOUBLE")]
                assert not bad, f"{left_name} and {right_name} differ at {bad[:3]}"
            compared += 1
    return compared


def _record(ns, name: str) -> registry.ExperimentRecord:
    with ns.database.read_cursor() as con:
        return registry.get_experiment(con, name)


def _events(ns, name: str) -> list[int]:
    with ns.database.read_cursor() as con:
        return [r[0] for r in con.execute(
            f'SELECT DISTINCT event_number FROM "{naming.event_table(name)}" ORDER BY 1').fetchall()]


def _swap_in(path: Path, shift: int = 0) -> Path:
    """Replace ``path`` with the seed's rows written again (another codec): what hf-sync does."""
    tmp = path.with_name(path.name + ".incoming")
    rewrite_parquet(SEED_FILE, tmp, event_shift=shift, compression="snappy")
    os.replace(tmp, path)
    return settled(path, 600)


# ---------------------------------------------------------------- the rule --


def test_only_a_parquet_file_or_folder_inside_the_drop_folder_is_referenced(ref, tmp_path):
    settings = ref.settings
    inside = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "in.parquet")))
    nested = ref.drop / "sub"
    nested.mkdir()
    deeper = Path(shutil.copyfile(SEED_FILE, nested / "deep.parquet"))
    outside = Path(shutil.copyfile(SEED_FILE, ref.outside / "out.parquet"))
    folder = copy_fixture(ref.drop / "fold")
    members = [p.path for p in df.read(folder).parts]

    assert archive.should_reference(settings, inside, formats.PARQUET)
    assert archive.reference_relpath(settings, deeper) == "sub/deep.parquet"
    assert archive.should_reference(settings, deeper, formats.PARQUET)
    assert archive.should_reference(settings, folder, formats.DATASET, members)
    assert not archive.should_reference(settings, inside, formats.CSV), "a CSV is copied"
    assert not archive.should_reference(settings, outside, formats.PARQUET)
    assert not archive.should_reference(settings, ref.drop, formats.DATASET), "not the folder itself"
    off = dataclasses.replace(settings, auto_ingest_dir=None)
    assert not archive.should_reference(off, inside, formats.PARQUET)

    # A link inside the drop folder leading out of it, and a folder with such a part, are copied.
    link = ref.drop / "link.parquet"
    link.symlink_to(outside)
    assert not archive.should_reference(settings, link, formats.PARQUET)
    linked = copy_fixture(ref.drop / "linked_fold")
    part = linked / "part-00001.parquet"
    shutil.move(part, ref.outside / "moved.parquet")
    part.symlink_to(ref.outside / "moved.parquet")
    assert not archive.should_reference(settings, linked, formats.DATASET,
                                        [p.path for p in df.read(linked).parts])
    check = SimpleNamespace(dataset=df.read(linked))
    assert not load.is_referenced(settings, linked, formats.DATASET, check)

    # Nothing in the data directory, the archive or the staging folder, whatever the drop folder.
    for own in (settings.data_dir, settings.staging_dir, settings.archive_dir):
        own.mkdir(parents=True, exist_ok=True)
        held = Path(shutil.copyfile(SEED_FILE, own / "held.parquet"))
        try:
            wide = dataclasses.replace(settings, auto_ingest_dir=settings.data_dir.parent)
            assert not archive.should_reference(wide, held, formats.PARQUET), own
        finally:
            held.unlink()


def test_the_reference_helpers_agree_with_the_ingest_package(ref):
    assert archive.REFERENCED_FORMATS == (formats.PARQUET, formats.DATASET)
    assert archive.DATASET_MANIFEST == df.MANIFEST_NAME
    folder = copy_fixture(ref.drop / "agree")
    assert archive.folder_manifest_digest(folder) == df.read(folder).manifest_digest
    for path in (SEED_FILE, folder / "part-00000.parquet"):
        assert archive.sample_fingerprint(path) == ss.fingerprint(path)
    assert archive.ref_file(3) == "ref-00003" and archive.part_index("ref-00003") == 3
    assert archive.part_index("part-00007.parquet") == 7 and archive.part_index("ref-x") is None


# ------------------------------------------------------------------ equality --


def test_a_v1_file_read_in_place_derives_the_tables_of_its_copy(ref):
    source = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "ref_v1.parquet")))
    copy = settled(Path(shutil.copyfile(SEED_FILE, ref.outside / "copy_v1.parquet")))
    before = sources(ref.drop)
    assert _ingest(ref, "ref_v1", source).ok
    assert _ingest(ref, "copy_v1", copy).ok

    manifest = archive.read_manifest(ref.settings, "ref_v1")
    (part,) = manifest.parts
    print_ = archive.sample_fingerprint(source)
    assert (part.file, part.referenced, part.source_root, part.source_relpath) == (
        "ref-00000", True, "drop_folder", "ref_v1.parquet")
    assert (part.bytes, part.source_bytes, part.source_digest) == (0, print_["bytes"],
                                                                  print_["digest"])
    assert part.source_mtime_ns == print_["mtime_ns"] and part.source_sha256 is None
    copied = archive.read_manifest(ref.settings, "copy_v1").parts[0]
    assert (part.rows, part.event_min, part.event_max) == (copied.rows, copied.event_min,
                                                           copied.event_max)
    assert sorted(p.name for p in archive.archive_path(ref.settings, "ref_v1").iterdir()) == [
        "manifest.json"], "the archive holds no copy"
    assert archive.owned_paths(ref.settings, "ref_v1") == []
    assert archive.read_paths(ref.settings, "ref_v1") == [source.resolve()]
    record = _record(ref, "ref_v1")
    assert record.archive_parts == 1 and record.archive_rows == 1000 and record.archive_bytes == 0
    assert assert_equal_tables(ref.database, "ref_v1", "copy_v1") == 5

    # A rebuild reads the reference, and gives the same tables again.
    result = _rebuild(ref, "ref_v1")
    assert result.ok, result.warnings
    assert assert_equal_tables(ref.database, "ref_v1", "copy_v1") == 5
    assert sources(ref.drop) == before


def test_the_v2_folder_read_in_place_derives_the_tables_of_its_copy(ref):
    folder = copy_fixture(ref.drop / "ref_fold")
    copy = copy_fixture(ref.outside / "copy_fold")
    before = sources(ref.drop)
    stages = []
    result = _ingest(ref, "ref_fold", folder, progress=lambda *a: stages.append(a[:3]))
    assert result.ok, result.warnings
    assert _ingest(ref, "copy_fold", copy).ok
    assert [s for s in stages if s[0] == "archive"] == [
        ("archive", "two_shower_hits", "referencing part 1 of 2"),
        ("archive", "two_shower_hits", "referencing part 2 of 2")]

    manifest = archive.read_manifest(ref.settings, "ref_fold")
    dataset = df.read(folder)
    assert [p.file for p in manifest.parts] == ["ref-00000", "ref-00001"]
    assert [p.source_relpath for p in manifest.parts] == ["ref_fold/part-00000.parquet",
                                                         "ref_fold/part-00001.parquet"]
    assert [p.source_sha256 for p in manifest.parts] == [p.sha256 for p in dataset.parts]
    assert [p.source_name for p in manifest.parts] == ["ref_fold/part-00000.parquet",
                                                      "ref_fold/part-00001.parquet"]
    # A folder read in place also records where it is (review W5 #1).
    assert manifest.source_dataset == {**dataset.source_block(), "relpath": "ref_fold"}
    assert manifest.source_count() == 1
    assert manifest.read_bytes == dataset.total_bytes and manifest.bytes == 0
    copied = archive.read_manifest(ref.settings, "copy_fold")
    assert [(p.rows, p.event_min, p.event_max) for p in manifest.parts] == [
        (p.rows, p.event_min, p.event_max) for p in copied.parts]
    assert result.verification.checks["archive_row_count"] == "PASS"
    assert assert_equal_tables(ref.database, "ref_fold", "copy_fold") == 5
    assert _rebuild(ref, "ref_fold").ok
    assert assert_equal_tables(ref.database, "ref_fold", "copy_fold") == 5
    assert archive.reference_state(ref.settings, manifest)["state"] == "ok"
    assert sources(ref.drop) == before


def _shuffled_parquet(csv_path: Path, out: Path, key: str) -> Path:
    """The CSV's rows as Parquet, out of order: a copy and a reference must both put them back."""
    con = duckdb.connect()
    try:
        con.execute(f"COPY (SELECT * FROM read_csv('{csv_path}', header = true) "
                    f"ORDER BY hash({key}) DESC) TO '{out}' (FORMAT parquet)")
    finally:
        con.close()
    return settled(out)


def _key_order(ns, name: str, keys: str) -> list[tuple]:
    """The archive's rows in read order, as every reader sees them."""
    relation = archive.read_relation(ns.settings, name)
    with ns.database.read_cursor() as con:
        return con.execute(f"SELECT {keys} FROM {relation}").fetchall()


def test_a_standalone_hits_file_read_in_place_keeps_the_archive_order(ref, tmp_path):
    import synthetic_single_shower

    hits_csv = tmp_path / "hits.csv"
    synthetic_single_shower.write(hits_csv)
    source = _shuffled_parquet(hits_csv, ref.drop / "ref_hits.parquet", "event_number, cellID")
    copy = Path(shutil.copyfile(source, ref.outside / "copy_hits.parquet"))
    before = sources(ref.drop)
    assert _ingest(ref, "ref_hits", source).ok
    assert _ingest(ref, "copy_hits", copy).ok
    assert archive.read_manifest(ref.settings, "ref_hits").parts[0].referenced
    assert assert_equal_tables(ref.database, "ref_hits", "copy_hits") >= 3
    order = _key_order(ref, "ref_hits", '"event_number", "cellID"')
    assert order == _key_order(ref, "copy_hits", '"event_number", "cellID"')
    assert order == sorted(order), "the schema's archive order, as the copy is written"
    assert sources(ref.drop) == before


def test_an_aggregate_read_in_place_pairs_as_its_copy(ref, tmp_path):
    import synthetic_single_shower
    from calosrv.modelruns import store

    hits_csv = tmp_path / "hits.csv"
    synthetic_single_shower.write(hits_csv)
    aggregate_csv = tmp_path / "aggregate.csv"
    synthetic_single_shower.write_aggregated(hits_csv, aggregate_csv)
    source = _shuffled_parquet(aggregate_csv, ref.drop / "ref_aggr.parquet", "event_id")
    copy = Path(shutil.copyfile(source, ref.outside / "copy_aggr.parquet"))
    assert _ingest(ref, "ref_aggr", source).ok
    assert _ingest(ref, "copy_aggr", copy).ok
    assert archive.read_manifest(ref.settings, "ref_aggr").parts[0].referenced
    assert assert_equal_tables(ref.database, "ref_aggr", "copy_aggr") >= 1
    ids = _key_order(ref, "ref_aggr", "event_id")
    assert ids == _key_order(ref, "copy_aggr", "event_id") and ids == sorted(ids)
    with ref.database.read_cursor() as con:
        assert store.archive_increasing(con, ref.settings, _record(ref, "ref_aggr")) is \
            store.archive_increasing(con, ref.settings, _record(ref, "copy_aggr")) is True
    # A changed or missing reference says nothing about the tables: no answer, not a wrong one.
    rewritten = source.with_name("rewritten.parquet")
    other = duckdb.connect()
    try:
        other.execute(f"COPY (SELECT * FROM read_parquet('{source}')) TO '{rewritten}' "
                      "(FORMAT parquet, COMPRESSION zstd)")
    finally:
        other.close()
    os.replace(rewritten, source)
    with ref.database.read_cursor() as con:
        assert store.archive_increasing(con, ref.settings, _record(ref, "ref_aggr")) is None
        source.unlink()
        assert store.archive_increasing(con, ref.settings, _record(ref, "ref_aggr")) is None
        assert store.archive_increasing(con, ref.settings, _record(ref, "copy_aggr")) is True


def test_a_copied_archive_takes_a_referenced_append_and_reads_both_in_order(ref):
    """Copied parts and referenced ones in one manifest: one relation, the manifest's order."""
    base = settled(Path(shutil.copyfile(SEED_FILE, ref.outside / "mixed_base.parquet")))
    more = settled(rewrite_parquet(SEED_FILE, ref.drop / "mixed_more.parquet", event_shift=500))
    more_copy = Path(shutil.copyfile(more, ref.outside / "mixed_more_copy.parquet"))
    before = sources(ref.drop)
    assert _ingest(ref, "mixed", base).ok
    assert _ingest(ref, "mixed", more, mode="append").ok
    assert _ingest(ref, "all_copied", base).ok
    assert _ingest(ref, "all_copied", more_copy, mode="append").ok
    manifest = archive.read_manifest(ref.settings, "mixed")
    assert [(p.file, p.referenced) for p in manifest.parts] == [("part-00000.parquet", False),
                                                                ("ref-00001", True)]
    assert archive.owned_paths(ref.settings, "mixed") == [
        archive.archive_path(ref.settings, "mixed") / "part-00000.parquet"]
    assert "UNION ALL" in archive.read_relation(ref.settings, "mixed")
    assert _events(ref, "mixed") == [0, 1, 500, 501]
    assert assert_equal_tables(ref.database, "mixed", "all_copied") == 5
    assert _rebuild(ref, "mixed").ok
    assert assert_equal_tables(ref.database, "mixed", "all_copied") == 5
    assert sources(ref.drop) == before


def test_a_referenced_folder_is_re_ingested_in_place_from_its_new_packaging(ref):
    settings = ref.settings
    folder = copy_fixture(ref.drop / "refold")
    assert _ingest(ref, "refold", folder, build_sample=False).ok
    shutil.rmtree(folder)
    repack(V2, folder, shift=1000)
    base = sources(ref.drop)
    loaded = _stage(ref, "refold", folder, "job-peek")
    assert loaded.part is None and loaded.parts == [] and loaded.referenced
    assert [e.file for e in loaded.entries] == ["ref-00002", "ref-00003"]
    with ref.database.write_lock() as con:
        result = pipeline.reingest_atomic(
            con, settings, "refold", folder, source_name="refold/",
            provenance=ss.origin_spec(settings, ss.ORIGIN_DROP_FOLDER, folder, "refold/"),
            job_id="job-2", build_sample=False)
    assert result.ok, result.warnings
    manifest = archive.read_manifest(settings, "refold")
    assert [p.file for p in manifest.parts] == ["ref-00002", "ref-00003"]
    assert manifest.source_dataset["manifest_digest"] == df.read(folder).manifest_digest
    assert _events(ref, "refold") == [1000, 1001]
    assert archive.reference_problems(settings, manifest) == []
    assert sorted(p.name for p in archive.archive_path(settings, "refold").iterdir()) == [
        "manifest.json"]
    assert sources(ref.drop) == base


#: The panels whose payloads a referenced experiment must serve as its copy does.
PANELS = (
    ("/api/projections", {}),
    ("/api/projections", {"frame": "canonical"}),
    ("/api/profiles", {}),
    ("/api/distributions", {}),
    ("/api/model-performance", {}),
)
_VOLATILE = {"query_ms", "total_ms", "elapsed_ms", "cached", "cache", "created_at", "updated_at",
             "display_name", "timings"}


def _comparable(value, name: str):
    if isinstance(value, dict):
        return {k: _comparable(v, name) for k, v in value.items() if k not in _VOLATILE}
    if isinstance(value, list):
        return [_comparable(v, name) for v in value]
    if isinstance(value, str):
        return value.replace(name, "<experiment>")
    if isinstance(value, float):
        return float(f"{value:.12g}")
    return value


def _wait(client, job_id: str, timeout: float = 120.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/upload/{job_id}").json()
        if job["status"] in ("done", "failed") and job.get("finished_at"):
            return job
        time.sleep(0.1)
    raise AssertionError("the job did not finish")


def _row(client, name: str) -> dict:
    body = client.get("/api/admin/experiments").json()
    contract_check.check(body, "admin_experiments")
    return next(e for e in body["experiments"] if e["table_name"] == name)


def test_a_referenced_experiment_serves_its_copys_payloads_and_its_admin_row_says_so(
        xgb_boot, tmp_path):
    """The drop folder's copy of the seed against the baseline seeded from it, served."""
    drop = tmp_path / "drop"
    drop.mkdir()
    source = settled(Path(shutil.copyfile(SEED_FILE, drop / "ref_run.parquet")))
    env = {"CALOSRV_DATA_DIR": str(tmp_path / "data"), "CALOSRV_AUTO_INGEST_DIR": str(drop)}
    with xgb_boot(env, wait_ready=2) as client:
        listed = {e["table_name"]: e["status"]
                  for e in client.get("/api/experiments").json()["experiments"]}
        assert listed == {BASELINE: "ready", "ref_run": "ready"}
        settings = client.app.state.database.settings
        assert archive.read_manifest(settings, "ref_run").parts[0].referenced
        assert not archive.read_manifest(settings, BASELINE).parts[0].referenced

        served = {}
        for path, params in PANELS:
            base = client.get(path, params={**params, "table_name": BASELINE})
            mine = client.get(path, params={**params, "table_name": "ref_run"})
            assert base.status_code == mine.status_code == 200, (path, mine.text)
            assert _comparable(mine.json(), "ref_run") == _comparable(base.json(), BASELINE), path
            served[(path, tuple(params.items()))] = _comparable(mine.json(), "ref_run")

        row = _row(client, "ref_run")
        assert row["reference"] == {
            "parts": 1, "state": "ok",
            "detail": "1 part of ref_run.parquet read in place from the drop folder, unchanged "
                      "since the ingest; the archive holds no copy."}
        assert row["actions"]["rebuild"] == {"available": True, "reason": None}
        assert _row(client, BASELINE)["reference"] is None

        # hf-sync refreshes the file: the experiment keeps serving what was ingested.
        _swap_in(source, shift=1000)
        row = _row(client, "ref_run")
        sentence = ("The referenced source ref_run.parquet changed after it was ingested (its "
                    "size or sampled content differs). The experiment is served from its tables "
                    "as ingested; Re-ingest it to read the new source. Rebuild and Append are "
                    "blocked until then.")
        assert row["reference"] == {"parts": 1, "state": "changed", "detail": sentence}
        assert row["actions"]["rebuild"] == {"available": False, "reason": sentence}
        assert row["actions"]["reingest"]["available"] is True
        refused = client.post("/api/admin/experiments/ref_run/rebuild")
        assert refused.status_code == 409
        assert refused.json()["detail"] == f"Experiment 'ref_run' cannot be rebuilt. {sentence}"
        assert refused.json()["reference"]["state"] == "changed"
        for (path, params), payload in served.items():
            again = client.get(path, params={**dict(params), "table_name": "ref_run"}).json()
            assert _comparable(again, "ref_run") == payload, "still served as ingested"

        hidden = source.rename(drop / ".hidden_while_testing")
        row = _row(client, "ref_run")
        assert row["reference"]["state"] == "missing"
        assert row["reference"]["detail"].startswith(
            "The referenced source ref_run.parquet is missing (it is not in the drop folder).")
        hidden.rename(source)

        # A re-ingest reads the new source in place, and the reference is whole again.
        reply = client.post("/api/admin/experiments/ref_run/reingest")
        assert reply.status_code == 202, reply.text
        assert reply.json()["job"]["mode"] == "reingest"
        job = _wait(client, reply.json()["job"]["job_id"])
        assert job["status"] == "done", job
        row = _row(client, "ref_run")
        assert row["reference"]["state"] == "ok" and row["source"]["state"] == "unchanged"
        manifest = archive.read_manifest(settings, "ref_run")
        assert [p.file for p in manifest.parts] == ["ref-00001"]
        assert sorted(p.name for p in archive.archive_path(settings, "ref_run").iterdir()) == [
            "manifest.json"]
        assert source.is_file()


# --------------------------------------------------------------------- safety --


def test_no_archive_operation_touches_a_referenced_source(ref, monkeypatch):
    settings = ref.settings
    file_ = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "safe_run.parquet")))
    folder = repack(V1, ref.drop / "safe_more", shift=100)
    base = sources(ref.drop)

    # create_new, and a successful append of a folder to a file's experiment.
    assert _ingest(ref, "safe_run", file_).ok
    assert sources(ref.drop) == base
    assert _ingest(ref, "safe_run", folder, mode="append").ok
    manifest = archive.read_manifest(settings, "safe_run")
    assert [p.file for p in manifest.parts] == ["ref-00000", "ref-00001", "ref-00002"]
    assert _events(ref, "safe_run") == [0, 1, 100, 101]
    assert sources(ref.drop) == base

    # A failed append: its new part leaves the manifest, nothing on disk moves.
    more = settled(rewrite_parquet(SEED_FILE, ref.drop / "safe_extra.parquet", event_shift=500))
    base = sources(ref.drop)
    real = recipes.derive
    monkeypatch.setattr(recipes, "derive", lambda ctx: (_ for _ in ()).throw(
        RuntimeError("injected")) if ctx.source == more else real(ctx))
    with pytest.raises(IngestError, match="The new part was discarded"):
        _ingest(ref, "safe_run", more, mode="append")
    monkeypatch.undo()
    assert [p.file for p in archive.read_manifest(settings, "safe_run").parts] == [
        "ref-00000", "ref-00001", "ref-00002"]
    assert _record(ref, "safe_run").is_ready and _events(ref, "safe_run") == [0, 1, 100, 101]
    assert sources(ref.drop) == base

    # Replace: create_new over the experiment, forced.
    assert _ingest(ref, "safe_run", file_, force_reingest=True).ok
    assert sources(ref.drop) == base

    # sweep_tmp and reconcile, as a boot runs them.
    with ref.database.write_lock() as con:
        bootstrap(con, settings)
    assert sources(ref.drop) == base
    assert _record(ref, "safe_run").is_ready

    # Delete: the archive folder goes, the source stays.
    with ref.database.write_lock() as con:
        drop_experiment(con, "safe_run", settings)
    assert not archive.archive_path(settings, "safe_run").exists()
    assert sources(ref.drop) == base


def _stage(ref, name: str, source: Path, job_id: str) -> load.LoadResult:
    with ref.database.write_lock() as con:
        fmt = formats.detect_format(source)
        check = formats.validate(con, source, fmt)
        return load.stage_replacement(con, ref.settings, name, source, fmt=fmt, check=check,
                                      job_id=job_id)


def _reconcile(ref, name: str | None = None) -> list[str]:
    """What a boot's reconcile does, to ``name``'s archive alone when it is given."""
    with ref.database.read_cursor() as con:
        actions = archive.reconcile(ref.settings, registry.list_experiments(con))
    return [a for a in actions if name is None or f"Archive {name}:" in a]


def test_a_re_ingest_crash_at_each_step_is_settled_without_touching_a_source(ref, monkeypatch):
    """A copied experiment re-ingested from the drop folder: its old part is the archive's, the new a reference."""
    settings = ref.settings
    old = settled(Path(shutil.copyfile(SEED_FILE, ref.outside / "crash_run.parquet")))
    assert _ingest(ref, "crash_run", old, build_sample=False).ok
    directory = archive.archive_path(settings, "crash_run")
    committed = (directory / "manifest.json").read_bytes()
    source = settled(rewrite_parquet(SEED_FILE, ref.drop / "crash_run.parquet", event_shift=1000))
    base = sources(ref.drop)

    # 1. The new part is staged (referenced: nothing written), then the process dies.
    loaded = _stage(ref, "crash_run", source, "job-1")
    assert loaded.parts == [] and loaded.referenced and loaded.entries[0].file == "ref-00001"
    assert _reconcile(ref, "crash_run") == [] and (directory / "manifest.json").read_bytes() == committed

    # 2. The next manifest is written, the commit never happens: abandoned.
    archive.write_next(settings, "crash_run", loaded.manifest)
    actions = _reconcile(ref, "crash_run")
    assert actions == ["Archive crash_run: removed manifest.json.next of an uncommitted re-ingest"]
    assert (directory / "manifest.json").read_bytes() == committed
    assert sorted(p.name for p in directory.iterdir()) == ["manifest.json", "part-00000.parquet"]

    # 3. Committed, the rename never happens: rolled forward, and the old copied part swept.
    archive.write_next(settings, "crash_run", loaded.manifest)
    with ref.database.write_lock() as con:
        record = registry.get_experiment(con, "crash_run")
        record.source_info = {**(record.source_info or {}), "job_id": "job-1"}
        registry.upsert(con, record)
    actions = _reconcile(ref, "crash_run")
    assert actions[0].startswith("Archive crash_run: finished the re-ingest of job job-1")
    assert actions[1] == "Archive crash_run: removed part-00000.parquet, which the manifest does not list"
    assert [p.file for p in archive.read_manifest(settings, "crash_run").parts] == ["ref-00001"]
    assert sorted(p.name for p in directory.iterdir()) == ["manifest.json"]
    assert sources(ref.drop) == base

    # 4. A committed re-ingest whose old part could not be deleted: boot sweeps the archive only.
    newer = _swap_in(source, shift=2000)
    base = sources(ref.drop)
    with ref.database.write_lock() as con:
        result = pipeline.reingest_atomic(
            con, settings, "crash_run", newer, source_name=newer.name,
            provenance=ss.origin_spec(settings, ss.ORIGIN_DROP_FOLDER, newer), job_id="job-2",
            build_sample=False)
    assert result.ok, result.warnings
    assert [p.file for p in archive.read_manifest(settings, "crash_run").parts] == ["ref-00002"]
    assert _events(ref, "crash_run") == [2000, 2001]
    assert sorted(p.name for p in directory.iterdir()) == ["manifest.json"]
    assert _reconcile(ref, "crash_run") == [] and sources(ref.drop) == base

    # A failed re-ingest rolls back and leaves the source as it found it.
    _swap_in(source, shift=3000)
    base = sources(ref.drop)
    before = (directory / "manifest.json").read_bytes()
    real = recipes.derive
    monkeypatch.setattr(recipes, "derive", lambda ctx: (_ for _ in ()).throw(RuntimeError("boom")))
    with ref.database.write_lock() as con:
        with pytest.raises(IngestError, match="was rolled back"):
            pipeline.reingest_atomic(
                con, settings, "crash_run", source, source_name=source.name,
                provenance=ss.origin_spec(settings, ss.ORIGIN_DROP_FOLDER, source),
                job_id="job-3", build_sample=False)
    monkeypatch.setattr(recipes, "derive", real)
    assert (directory / "manifest.json").read_bytes() == before
    assert not (directory / "manifest.json.next").exists()
    assert _events(ref, "crash_run") == [2000, 2001] and sources(ref.drop) == base


def test_unlink_owned_deletes_only_inside_the_experiments_archive(ref, caplog):
    settings = ref.settings
    source = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "guard.parquet")))
    assert _ingest(ref, "guard_run", Path(shutil.copyfile(SEED_FILE, ref.outside / "g.parquet")),
                   build_sample=False).ok
    directory = archive.archive_path(settings, "guard_run")
    own = directory / "part-00000.parquet"
    stray = directory / "part-00009.parquet"
    shutil.copyfile(own, stray)
    outward = directory / "part-00008.parquet"
    outward.symlink_to(source)
    inward = ref.drop / "inward.parquet"
    inward.symlink_to(own)
    base = sha256(source)

    with caplog.at_level(logging.ERROR, logger="calosrv.db.archive"):
        assert archive.unlink_owned(settings, "guard_run", source) is False
        assert archive.unlink_owned(settings, "guard_run", ref.outside / "g.parquet") is False
        assert archive.unlink_owned(settings, "guard_run", outward) is False
        assert archive.unlink_owned(settings, "guard_run", inward) is False
        assert archive.unlink_owned(settings, "guard_run", directory / ".." / "guard_run") is False
        assert archive.unlink_owned(settings, "other_run", stray) is False
    refusals = [r for r in caplog.records
                if r.name == "calosrv.db.archive" and r.levelno == logging.ERROR]
    assert len(refusals) == 6 and all("Refusing to delete" in r.getMessage() for r in refusals)
    assert source.is_file() and sha256(source) == base and outward.is_symlink() and inward.is_symlink()
    assert (ref.outside / "g.parquet").is_file() and own.is_file()

    assert archive.unlink_owned(settings, "guard_run", stray) is True and not stray.exists()
    assert archive.unlink_owned(settings, "guard_run", stray) is True, "already gone is fine"
    load.remove_parts(settings, "guard_run", [source, outward])
    assert source.is_file() and sha256(source) == base


def test_the_boot_sweeps_never_follow_a_link_out_of_the_archive(ref):
    settings = ref.settings
    source = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "lure.parquet")))
    assert _ingest(ref, "lure_run", source, build_sample=False).ok
    directory = archive.archive_path(settings, "lure_run")
    (directory / "part-00005.parquet").symlink_to(source)       # unlisted, leads out
    (directory / "part-00006.parquet.tmp").symlink_to(source)   # a "tmp" leading out
    real_tmp = directory / "part-00007.parquet.tmp"
    real_tmp.write_bytes(b"half written")
    # A whole experiment folder that is a link to a source folder holding a stale manifest.
    lured = ref.drop / "lured_folder"
    lured.mkdir()
    (lured / "manifest.json").write_text(json.dumps({"schema_name": "hits_all_models",
                                                     "schema_version": 1, "parts": []}))
    shutil.copyfile(source, lured / "part-00000.parquet")
    (settings.archive_dir / "lured_run").symlink_to(lured, target_is_directory=True)
    base = sources(ref.drop)
    try:
        assert archive.sweep_tmp(settings) >= 1 and not real_tmp.exists()
        assert (directory / "part-00006.parquet.tmp").is_symlink(), "a link leading out is kept"
        _reconcile(ref)
        assert sources(ref.drop) == base
        assert (directory / "part-00005.parquet").is_symlink()
        assert (lured / "part-00000.parquet").is_file()
        assert archive.remove(settings, "lured_run") is False, "a link is not the archive's folder"
        assert (lured / "part-00000.parquet").is_file() and sources(ref.drop) == base
    finally:
        (settings.archive_dir / "lured_run").unlink()
    assert archive.remove(settings, "lure_run") is True
    assert source.is_file() and sources(ref.drop) == base


# ---------------------------------------------------------- broken references --


@pytest.mark.parametrize("break_it, state, phrase", [
    (lambda path: _swap_in(path), "changed",
     "The referenced source broken_run.parquet changed after it was ingested (its size or "
     "sampled content differs)."),
    (lambda path: path.unlink(), "missing",
     "The referenced source broken_run.parquet is missing (it is not in the drop folder)."),
])
def test_a_broken_reference_blocks_rebuild_and_append_and_the_experiment_is_served(
        ref, break_it, state, phrase, caplog):
    settings = ref.settings
    source = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "broken_run.parquet")))
    assert _ingest(ref, "broken_run", source, build_sample=False).ok
    with ref.database.read_cursor() as con:
        counts = con.execute(f'SELECT count(*) FROM "{naming.proj_table("broken_run")}"').fetchone()
    manifest_bytes = (archive.archive_path(settings, "broken_run") / "manifest.json").read_bytes()
    break_it(source)

    problems = archive.reference_problems(settings, archive.read_manifest(settings, "broken_run"))
    assert [p.state for p in problems] == [state]
    sentence = archive.reference_sentence(problems)
    assert sentence.startswith(phrase)
    assert sentence.endswith("Rebuild and Append are blocked until then.")

    with pytest.raises(ConflictError) as info:
        _rebuild(ref, "broken_run")
    assert info.value.status_code == 409
    assert info.value.detail == f"Experiment 'broken_run' cannot be rebuilt. {sentence}"
    extra = settled(rewrite_parquet(SEED_FILE, ref.outside / "extra.parquet", event_shift=50))
    with pytest.raises(ConflictError) as info:
        _ingest(ref, "broken_run", extra, mode="append", build_sample=False)
    assert info.value.detail == f"Experiment 'broken_run' cannot be appended to. {sentence}"

    assert _record(ref, "broken_run").is_ready
    with ref.database.read_cursor() as con:
        assert con.execute(
            f'SELECT count(*) FROM "{naming.proj_table("broken_run")}"').fetchone() == counts
    assert (archive.archive_path(settings, "broken_run") / "manifest.json").read_bytes() == \
        manifest_bytes, "nothing was written"
    block = archive.reference_state(settings, archive.read_manifest(settings, "broken_run"))
    assert block == {"parts": 1, "state": state, "detail": sentence}

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="calosrv.db.bootstrap"):
        with ref.database.write_lock() as con:
            bootstrap(con, settings)
    said = [r.getMessage() for r in caplog.records
            if r.name == "calosrv.db.bootstrap" and "broken_run" in r.getMessage()]
    assert said == [f"Experiment 'broken_run': {sentence}"], "one warning at start-up"
    assert _record(ref, "broken_run").is_ready, "and it is still served"


def test_a_folders_reference_breaks_on_a_part_its_manifest_or_an_unset_drop_folder(ref):
    settings = ref.settings
    folder = copy_fixture(ref.drop / "brittle")
    assert _ingest(ref, "brittle", folder, build_sample=False).ok
    manifest = archive.read_manifest(settings, "brittle")
    assert archive.reference_problems(settings, manifest) == []

    edit_manifest(folder, lambda m: m.update(created="2026-12-24T00:00:00+00:00"))
    (problem,) = archive.reference_problems(settings, manifest)
    assert (problem.source, problem.state, problem.reason) == (
        "brittle/", "changed", "its _manifest.json differs")

    part = folder / "part-00001.parquet"
    data = part.read_bytes()
    part.write_bytes(data[:-8] + b"\0" * 4 + data[-4:])      # same size, another footer
    reasons = [p.reason for p in archive.reference_problems(settings, manifest)]
    assert reasons == ["part-00001.parquet differs", "its _manifest.json differs"]
    assert archive.reference_sentence(archive.reference_problems(settings, manifest)).startswith(
        "The referenced source brittle/ changed after it was ingested (part-00001.parquet differs; "
        "its _manifest.json differs).")

    unset = dataclasses.replace(settings, auto_ingest_dir=None)
    states = {(p.state, p.reason) for p in archive.reference_problems(unset, manifest)}
    assert states == {("missing", "the drop folder is not configured (CALOSRV_AUTO_INGEST_DIR)")}
    with pytest.raises(ConflictError):
        archive.read_relation(unset, "brittle")


# ------------------------------------------------------------ mid-ingest change --


def _changing(monkeypatch, path: Path, shift: int = 7000) -> list:
    """Make ``recipes.derive`` rewrite ``path`` once its tables are built: a swap before the commit."""
    real = recipes.derive
    done = []

    def derive(ctx):
        result = real(ctx)
        if not done:
            _swap_in(path, shift=shift)
            done.append(True)
        return result

    monkeypatch.setattr(recipes, "derive", derive)
    return done


def test_a_source_changed_before_the_commit_fails_a_create_new(ref, monkeypatch):
    source = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "moving.parquet")))
    _changing(monkeypatch, source)
    with pytest.raises(IngestError) as info:
        _ingest(ref, "moving", source, build_sample=False)
    assert info.value.detail.startswith(
        "The referenced source moving.parquet (its size or sampled content differs) changed while "
        "experiment 'moving' was being ingested")
    record = _record(ref, "moving")
    assert record.status == registry.STATUS_FAILED and record.error == info.value.detail


def test_a_source_changed_before_the_commit_leaves_an_append_undone(ref, monkeypatch):
    base = settled(Path(shutil.copyfile(SEED_FILE, ref.outside / "steady.parquet")))
    assert _ingest(ref, "steady", base, build_sample=False).ok
    before = archive.read_manifest(ref.settings, "steady").as_dict()
    more = settled(rewrite_parquet(SEED_FILE, ref.drop / "steady_more.parquet", event_shift=100))
    _changing(monkeypatch, more, shift=200)
    with pytest.raises(IngestError) as info:
        _ingest(ref, "steady", more, mode="append", build_sample=False)
    assert "changed while steady_more.parquet was being appended to 'steady'" in info.value.detail
    assert "The new part was discarded" in info.value.detail
    monkeypatch.undo()
    assert archive.read_manifest(ref.settings, "steady").as_dict() == before
    assert _record(ref, "steady").is_ready and _events(ref, "steady") == [0, 1]


def test_a_source_changed_before_the_commit_rolls_a_re_ingest_and_a_rebuild_back(ref, monkeypatch):
    settings = ref.settings
    source = settled(Path(shutil.copyfile(SEED_FILE, ref.drop / "rolling.parquet")))
    assert _ingest(ref, "rolling", source, build_sample=False).ok
    directory = archive.archive_path(settings, "rolling")
    manifest = (directory / "manifest.json").read_bytes()

    _changing(monkeypatch, source, shift=5000)
    with ref.database.write_lock() as con:
        with pytest.raises(IngestError) as info:
            pipeline.rebuild_atomic(con, settings, "rolling", build_sample=False)
    assert "changed while experiment 'rolling' was being rebuilt" in info.value.detail
    monkeypatch.undo()
    assert _record(ref, "rolling").is_ready and _events(ref, "rolling") == [0, 1]
    assert (directory / "manifest.json").read_bytes() == manifest

    _swap_in(source, shift=1000)                     # a genuine change, to re-ingest from
    _changing(monkeypatch, source, shift=9000)       # and another during the re-ingest
    with ref.database.write_lock() as con:
        with pytest.raises(IngestError) as info:
            pipeline.reingest_atomic(
                con, settings, "rolling", source, source_name=source.name,
                provenance=ss.origin_spec(settings, ss.ORIGIN_DROP_FOLDER, source),
                job_id="job-x", build_sample=False)
    assert "changed while rolling.parquet was being re-ingested" in info.value.detail
    assert "was rolled back; the experiment is served as it was" in info.value.detail
    assert _record(ref, "rolling").is_ready and _events(ref, "rolling") == [0, 1]
    assert (directory / "manifest.json").read_bytes() == manifest
    assert not (directory / "manifest.json.next").exists()


# ---------------------------------------------------------------- the manifest --


#: A manifest as the release before references wrote it: no reference key anywhere.
OLD_MANIFEST = {
    "parts": [{
        "bytes": 141537, "duckdb_version": "1.5.5", "event_max": 1, "event_min": 0,
        "event_offset": 0, "file": "part-00000.parquet", "rows": 1000,
        "source_bytes": 141866, "source_format": "parquet",
        "source_name": "hits_all_models_dummy.parquet", "written_at": "2026-11-20T10:00:00+00:00",
    }],
    "schema_name": "hits_all_models", "schema_version": 1,
}


def test_a_manifest_written_before_references_loads_and_round_trips_byte_for_byte(ingested):
    settings = ingested["settings"]
    name = "old_manifest_run"
    directory = archive.archive_path(settings, name)
    directory.mkdir(parents=True)
    try:
        written = json.dumps(OLD_MANIFEST, indent=1, sort_keys=True)
        (directory / "manifest.json").write_text(written, encoding="utf-8")
        manifest = archive.read_manifest(settings, name)
        (part,) = manifest.parts
        assert part.referenced is False and part.source_relpath is None
        assert archive.owned_paths(settings, name) == [directory / "part-00000.parquet"]
        assert archive.next_part_index(settings, name) == 1
        archive.write_manifest(settings, name, manifest)
        assert (directory / "manifest.json").read_text(encoding="utf-8") == written

        # A referenced entry keeps its keys; the next index follows both kinds of name.
        manifest.parts.append(archive.new_part(
            file=archive.ref_file(1), rows=10, size=0, source_name="r.parquet", source_bytes=9,
            event_offset=0, event_range=(5, 6), duckdb_version="1.5.5",
            source_format="parquet",
            reference={"relpath": "r.parquet", "digest": "ab", "mtime_ns": 3}))
        archive.write_manifest(settings, name, manifest)
        again = archive.read_manifest(settings, name)
        assert again.parts[1].as_dict()["referenced"] is True
        assert again.parts[1].source_sha256 is None and "source_sha256" not in \
            again.parts[1].as_dict()
        assert archive.next_part_index(settings, name) == 2
        assert archive.owned_paths(settings, name) == [directory / "part-00000.parquet"]
        assert again.bytes == 141537 and again.read_bytes == 141537 + 9
    finally:
        archive.remove(settings, name)


def test_the_admin_view_reuses_a_digest_until_the_file_changes(tmp_path, monkeypatch):
    """``sample_fingerprint(cached=True)`` reads an unchanged file once, and a rewrite again."""
    from calosrv.db import archive as archive_mod

    source = tmp_path / "part-00000.parquet"
    source.write_bytes(b"x" * (3 << 20))
    reads = []
    real_open = archive_mod.Path.open

    def counting_open(self, *args, **kwargs):
        if self == source:
            reads.append(self)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(archive_mod.Path, "open", counting_open)
    first = archive_mod.sample_fingerprint(source, cached=True)
    again = archive_mod.sample_fingerprint(source, cached=True)
    assert again == first
    # The handle is opened for the stat each time; the digest is computed once.
    hits_before = len(archive_mod._DIGESTS)
    source.write_bytes(b"y" * (3 << 20))   # same size, new content: mtime and ctime move
    changed = archive_mod.sample_fingerprint(source, cached=True)
    assert changed["digest"] != first["digest"]
    assert len(archive_mod._DIGESTS) == hits_before + 1
    # An uncached read never trusts the cache.
    assert archive_mod.sample_fingerprint(source)["digest"] == changed["digest"]


def test_a_folder_part_that_links_inside_the_drop_folder_is_read_in_place_and_stays_whole(ref):
    """A listed part may be a link to a file elsewhere in the drop folder (review W5 #1).

    The part is referenced at its target; the folder's own ``_manifest.json`` is found
    from ``source_dataset.relpath``, so the reference reads whole after the load, and a
    rebuild is allowed.
    """
    folder = copy_fixture(ref.drop / "linked_fold")
    store = ref.drop / "store"
    store.mkdir()
    blob = store / "blob0.parquet"
    (folder / "part-00000.parquet").rename(blob)
    (folder / "part-00000.parquet").symlink_to(Path("..") / "store" / "blob0.parquet")
    before = sources(ref.drop)

    result = _ingest(ref, "linked_fold", folder, build_sample=False)
    assert result.ok, result.warnings
    manifest = archive.read_manifest(ref.settings, "linked_fold")
    assert all(p.referenced for p in manifest.parts)
    assert manifest.source_dataset["relpath"] == "linked_fold"
    assert [p.source_relpath for p in manifest.parts] == ["store/blob0.parquet",
                                                         "linked_fold/part-00001.parquet"]
    assert archive.reference_problems(ref.settings, manifest) == []
    with ref.database.read_cursor() as con:
        assert registry.get_experiment(con, "linked_fold").status == "ready"
    assert _rebuild(ref, "linked_fold").ok
    assert sources(ref.drop) == before

    edit_manifest(folder, lambda m: m.update(created="2026-12-24T00:00:00+00:00"))
    (problem,) = archive.reference_problems(ref.settings, manifest)
    assert (problem.source, problem.state, problem.reason) == (
        "linked_fold/", "changed", "its _manifest.json differs")
