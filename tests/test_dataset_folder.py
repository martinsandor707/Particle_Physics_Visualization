"""Dataset folders: a packaged table as parts plus ``_manifest.json``, checked and ingested as one.

``calosrv/ingest/dataset_folder.py`` reads a folder written by ``tools/pack_hits.py``
(the fixtures in ``tests/fixtures/dataset_v{1,2}_dummy/`` are two such folders, two
parts each, made by the real packer from the demonstration file). These tests hold
the manifest's rules, the presence check that never globs, the per-part footer
checks, the folder fingerprint, the format dispatch, and the ingest: a folder's
tables equal the same rows ingested as one file, with **one** derive however many
parts it has, written all or nothing.

The helpers at the top (:func:`copy_fixture`, :func:`repack`, :func:`one_file`) are
imported by the drop-folder, source-state and re-ingest tests too.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import shutil
import time
from pathlib import Path

import duckdb
import pytest

from calosrv.db import archive, naming, registry
from calosrv.db.bootstrap import drop_experiment
from calosrv.errors import EventRangeCollisionError, IngestError
from calosrv.ingest import dataset_folder as df
from calosrv.ingest import formats, load, pipeline, recipes, verify
from calosrv.ingest import source_state as ss
from calosrv.ingest.stream import StagedFile

from conftest import REPO_ROOT, TABLE, settled

FIXTURES = REPO_ROOT / "tests" / "fixtures"
V2 = FIXTURES / "dataset_v2_dummy"
V1 = FIXTURES / "dataset_v1_dummy"


# ------------------------------------------------------------------ helpers --


def settle_folder(folder: Path, age_s: float = 3600.0) -> Path:
    """Backdate the manifest and every file in ``folder``, so it reads as long since written."""
    for path in folder.iterdir():
        settled(path, age_s)
    return folder


def copy_fixture(dest: Path, source: Path = V2, age_s: float = 3600.0) -> Path:
    """A copy of a packaged fixture folder at ``dest`` (whose name the experiment takes)."""
    shutil.copytree(source, dest)
    return settle_folder(dest, age_s)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def edit_manifest(folder: Path, change) -> dict:
    """Apply ``change(raw)`` to the folder's manifest and write it back as the packer does."""
    path = folder / df.MANIFEST_NAME
    raw = json.loads(path.read_text(encoding="utf-8"))
    change(raw)
    path.write_text(json.dumps(raw, indent=1), encoding="utf-8")
    return raw


def repack(source: Path, dest: Path, *, shift: int = 0, compression: str = "snappy",
           age_s: float = 3600.0) -> Path:
    """``source``'s parts written again into ``dest``: another packaging of the same (shifted) rows.

    Another codec gives every part another size and SHA-256, as a fresh run of the
    packer does; ``shift`` adds to every event number, so new data can be told from
    old. The manifest is rewritten to match, with a new creation time.
    """
    raw = json.loads((source / df.MANIFEST_NAME).read_text(encoding="utf-8"))
    dest.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    try:
        for entry in raw["parts"]:
            target = dest / entry["file"]
            select = ("*" if not shift else
                      f"* REPLACE (CAST(event_number + {int(shift)} AS INTEGER) AS event_number)")
            con.execute(f"COPY (SELECT {select} FROM read_parquet('{source / entry['file']}')) "
                        f"TO '{target}' (FORMAT parquet, COMPRESSION {compression})")
            entry["bytes"] = target.stat().st_size
            entry["sha256"] = _sha256(target)
            entry["event_min"] += shift
            entry["event_max"] += shift
    finally:
        con.close()
    raw["created"] = f"2026-12-01T00:00:{int(time.time() * 1000) % 60:02d}+00:00"
    (dest / df.MANIFEST_NAME).write_text(json.dumps(raw, indent=1), encoding="utf-8")
    return settle_folder(dest, age_s)


def one_file(folder: Path, dest: Path, age_s: float = 3600.0) -> Path:
    """The folder's parts, in order, as one Parquet file: the same rows, the same layout."""
    raw = json.loads((folder / df.MANIFEST_NAME).read_text(encoding="utf-8"))
    listed = ", ".join(f"'{folder / e['file']}'" for e in raw["parts"])
    con = duckdb.connect()
    try:
        con.execute(f"COPY (SELECT * FROM read_parquet([{listed}])) TO '{dest}' "
                    "(FORMAT parquet, COMPRESSION zstd)")
    finally:
        con.close()
    return settled(dest, age_s)


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return a == b


def assert_same_tables(database, a: str, b: str) -> None:
    """Every derived table of experiments ``a`` and ``b`` holds the same rows, order aside.

    Floats to 1e-9 relative: DuckDB's parallel float sums may differ in the last
    bit between two runs, which nothing a reader sees could show.
    """
    for table in (naming.proj_table, naming.event_table, naming.layers_table,
                  naming.profiles_table):
        with database.read_cursor() as con:
            left = con.execute(f'SELECT * FROM "{table(a)}" ORDER BY ALL').fetchall()
            right = con.execute(f'SELECT * FROM "{table(b)}" ORDER BY ALL').fetchall()
        assert len(left) == len(right), table(a)
        bad = [(x, y) for x, y in zip(left, right) if not _same(list(x), list(y))]
        assert not bad, f"{table(a)} and {table(b)} differ, first at {bad[0]}"


@pytest.fixture
def con():
    connection = duckdb.connect()
    yield connection
    connection.close()


@pytest.fixture
def folder(tmp_path) -> Path:
    return copy_fixture(tmp_path / "pion_run")


def _refused(path: Path, *phrases: str) -> str:
    with pytest.raises(IngestError) as info:
        df.read(path)
    detail = info.value.detail
    assert detail.startswith(f"Dataset folder {path.name}/: "), detail
    for phrase in phrases:
        assert phrase in detail, detail
    return detail


# ---------------------------------------------------------------- the manifest --


def test_a_real_manifest_reads_as_its_schema_parts_rows_and_digest(folder):
    dataset = df.read(folder)
    assert dataset.name == "pion_run" and dataset.label == "pion_run/"
    assert (dataset.schema.name, dataset.schema.version) == ("hits_all_models", 2)
    assert [p.file for p in dataset.parts] == ["part-00000.parquet", "part-00001.parquet"]
    assert [p.rows for p in dataset.parts] == [921, 79] and dataset.rows == 1000
    assert dataset.events == 2 and dataset.event_range() == (0, 1)
    assert dataset.total_bytes == sum(p.stat().st_size for p in folder.glob("part-*.parquet"))
    data = (folder / df.MANIFEST_NAME).read_bytes()
    assert dataset.manifest_digest == hashlib.blake2b(data, digest_size=16).hexdigest()
    assert dataset.rebuild_check["tolerance_mm"] == 0.01
    assert dataset.part_source_name(dataset.parts[1]) == "pion_run/part-00001.parquet"
    assert dataset.source_block() == {
        "name": "pion_run", "manifest_digest": dataset.manifest_digest, "rows": 1000,
        "events": 2, "parts": 2, "rebuild_check": dataset.rebuild_check}
    assert dataset.job_meta() == {"kind": "dataset", "parts": 2, "bytes": dataset.total_bytes,
                                  "schema": "hits_all_models v2"}
    v1 = df.read(copy_fixture(folder.parent / "v1_run", V1))
    assert (v1.schema.version, v1.rebuild_check) == (1, None), "an empty block is no check"


@pytest.mark.parametrize("change, phrases", [
    (lambda m: m.update(schema="hits_with_gradcam"), ("'hits_with_gradcam'", "two-shower layout")),
    (lambda m: m.update(schema_version=3), ("version 3", "hits_all_models v1, hits_all_models v2")),
    (lambda m: m.update(schema="standalone_hits", schema_version=3), ("'standalone_hits'",)),
    (lambda m: m.update(schema_version="2"), ("version '2'",)),
    (lambda m: m.update(parts=[]), ("lists no parts",)),
    (lambda m: m["parts"][1].update(file="../part-00001.parquet"),
     ("'../part-00001.parquet'", "part-NNNNN.parquet, inside the folder itself")),
    (lambda m: m["parts"][1].update(file="sub/part-00001.parquet"), ("'sub/part-00001.parquet'",)),
    (lambda m: m["parts"][1].update(file="part-1.parquet"), ("'part-1.parquet'",)),
    (lambda m: m["parts"][1].update(file="part-00000.parquet"), ("lists part-00000.parquet twice",)),
    (lambda m: m["parts"][1].update(event_min=0, event_max=0),
     ("must increase without overlapping", "part-00001.parquet (events 0 to 0)")),
    (lambda m: m["parts"].reverse(), ("must increase without overlapping",)),
    (lambda m: m["parts"][0].update(event_min=3, event_max=2), ("first event comes after its last",)),
    (lambda m: m["parts"][0].update(rows=-1), ("whole, non-negative rows and bytes",)),
    (lambda m: m["parts"][0].update(bytes=True), ("whole, non-negative rows and bytes",)),
    (lambda m: m.update(rows=999), ("hold 1,000 rows in all, but the manifest says 999",)),
])
def test_every_manifest_rule_refuses_naming_the_folder_and_the_rule(folder, change, phrases):
    edit_manifest(folder, change)
    _refused(folder, *phrases)


def test_a_manifest_that_is_not_json_or_not_an_object_or_absent_is_refused(folder, tmp_path):
    (folder / df.MANIFEST_NAME).write_text("{ not json", encoding="utf-8")
    _refused(folder, "is not valid JSON")
    (folder / df.MANIFEST_NAME).write_text("[1, 2]", encoding="utf-8")
    _refused(folder, "is not a JSON object")
    bare = tmp_path / "bare"
    bare.mkdir()
    _refused(bare, "holds no _manifest.json")
    assert not df.is_dataset_folder(bare) and df.is_dataset_folder(folder)
    assert not df.is_dataset_folder(folder / "part-00000.parquet")


# ------------------------------------------------------------------ presence --


def test_presence_counts_the_listed_parts_at_their_listed_size_and_never_globs(folder):
    dataset = df.read(folder)
    assert df.presence(dataset) == (2, 2, [])
    # A stale part from an earlier packaging, and stray files: ignored, never listed.
    shutil.copyfile(folder / "part-00000.parquet", folder / "part-00002.parquet")
    (folder / "notes.txt").write_text("not a part")
    assert df.presence(df.read(folder)) == (2, 2, [])
    (folder / "part-00001.parquet").unlink()
    assert df.presence(dataset) == (1, 2, ["part-00001.parquet is missing"])


def test_a_short_part_is_still_being_copied_and_the_folder_is_incomplete(folder, con):
    part = folder / "part-00001.parquet"
    data = part.read_bytes()
    part.write_bytes(data[:1000])
    dataset = df.read(folder)
    present, total, problems = df.presence(dataset)
    assert (present, total) == (1, 2)
    assert problems == [f"part-00001.parquet is 1,000 of its {len(data):,} bytes"]
    with pytest.raises(IngestError) as info:
        df.validate(con, folder)
    assert "incomplete: 1 of 2 parts present" in info.value.detail
    assert df.incomplete_text(1, 2) == "incomplete: 1 of 2 parts present"


# ------------------------------------------------------------- footer checks --


def _replace_part(folder: Path, file: str, select: str) -> None:
    """Rewrite one part from a SELECT over its own rows, and list its new size, so it is present."""
    part = folder / file
    tmp = folder / "rewrite.tmp"
    c = duckdb.connect()
    try:
        c.execute(f"COPY ({select.format(part=f'read_parquet({chr(39)}{part}{chr(39)})')}) "
                  f"TO '{tmp}' (FORMAT parquet)")
    finally:
        c.close()
    os.replace(tmp, part)
    edit_manifest(folder, lambda m: next(e for e in m["parts"] if e["file"] == file).update(
        bytes=part.stat().st_size))


def test_validate_checks_every_part_and_reports_each_step(folder, con):
    steps = []
    check = df.validate(con, folder, progress=lambda k, n: steps.append((k, n)))
    assert steps == [(1, 2), (2, 2)]
    assert check.format == "dataset" and check.rows == 1000 and check.notices == []
    assert check.dataset.name == "pion_run" and check.schema.version == 2
    summary = check.as_dict()["dataset"]
    assert summary == {"name": "pion_run", "parts": 2, "bytes": check.dataset.total_bytes,
                       "rows": 1000, "events": 2,
                       "manifest_digest": check.dataset.manifest_digest,
                       "rebuild_check": check.dataset.rebuild_check}


def test_a_part_with_other_columns_is_refused_naming_it(folder, con):
    _replace_part(folder, "part-00001.parquet", "SELECT * EXCLUDE (energy_trans_shapcam) FROM {part}")
    with pytest.raises(IngestError) as info:
        df.validate(con, folder)
    detail = info.value.detail
    assert detail.startswith("Dataset folder pion_run/: part-00001.parquet does not match")
    assert "energy_trans_shapcam" in detail


def test_a_part_of_the_other_layout_than_its_manifest_names_is_refused(folder, con):
    edit_manifest(folder, lambda m: m.update(schema_version=1))
    with pytest.raises(IngestError) as info:
        df.validate(con, folder)
    assert ("part-00000.parquet holds the hits_all_models v2 columns, but the manifest names "
            "hits_all_models.") in info.value.detail


def test_a_part_with_a_column_of_the_wrong_type_is_refused(folder, con):
    _replace_part(folder, "part-00000.parquet",
                  "SELECT * REPLACE (CAST(event_number AS DOUBLE) AS event_number) FROM {part}")
    with pytest.raises(IngestError) as info:
        df.validate(con, folder)
    assert "part-00000.parquet has columns of the wrong type: event_number is DOUBLE" in info.value.detail


def test_a_footer_whose_rows_differ_from_the_manifest_is_refused(folder, con):
    def change(m):
        m["parts"][1]["rows"] = 80
        m["rows"] = 1001
    edit_manifest(folder, change)
    with pytest.raises(IngestError, match="part-00001.parquet holds 79 rows, but the manifest lists 80"):
        df.validate(con, folder)


def test_a_footer_whose_events_leave_the_listed_range_is_refused(folder, con):
    edit_manifest(folder, lambda m: m["parts"][1].update(event_min=5, event_max=9))
    with pytest.raises(IngestError) as info:
        df.validate(con, folder)
    assert ("part-00001.parquet holds events 1 to 1, outside the range 5 to 9 the manifest lists "
            "for it.") in info.value.detail


def test_count_rows_sums_the_footers(folder, con):
    assert df.count_rows(con, folder) == 1000 == formats.count_rows(con, folder, formats.DATASET)


# ---------------------------------------------------------------- fingerprint --


def test_the_fingerprint_reads_no_part_and_sums_the_listed_sizes(folder):
    listed = sum((folder / f).stat().st_size for f in ("part-00000.parquet", "part-00001.parquet"))
    mode = (folder / "part-00000.parquet").stat().st_mode
    for part in folder.glob("part-*.parquet"):
        part.chmod(0)                    # unreadable: only their sizes and times may be used
    try:
        first = ss.fingerprint(folder)
    finally:
        for part in folder.glob("part-*.parquet"):
            part.chmod(mode)
    assert first == df.fingerprint(folder)
    assert first["bytes"] == listed and len(first["digest"]) == 32
    newest = max(p.stat().st_mtime_ns for p in folder.iterdir())
    assert first["mtime_ns"] == newest


def test_the_fingerprint_changes_on_any_re_packaging_and_only_then(folder, tmp_path):
    before = df.fingerprint(folder)
    (folder / "part-00009.parquet").write_bytes(b"stale")         # unlisted: ignored
    assert df.fingerprint(folder)["digest"] == before["digest"]
    settled(folder / "part-00000.parquet", 10)                     # touched: same digest
    touched = df.fingerprint(folder)
    assert touched["digest"] == before["digest"] and touched["mtime_ns"] != before["mtime_ns"]

    # The same parts, the manifest rewritten (a fresh run of the packer stamps its time).
    edit_manifest(folder, lambda m: m.update(created="2026-12-24T00:00:00+00:00"))
    assert df.fingerprint(folder)["digest"] != before["digest"]
    assert df.fingerprint(folder)["bytes"] == before["bytes"]

    # The parts written again: other sizes and hashes in the manifest.
    other = repack(V2, tmp_path / "again")
    assert df.fingerprint(other)["digest"] != before["digest"]
    assert df.fingerprint(other)["bytes"] != before["bytes"]

    # A listed part being copied in place: the manifest is the same, a size is not.
    copied = copy_fixture(tmp_path / "copying")
    complete = df.fingerprint(copied)
    part = copied / "part-00001.parquet"
    part.write_bytes(part.read_bytes()[:100])
    assert df.fingerprint(copied)["digest"] != complete["digest"]
    part.unlink()
    assert df.fingerprint(copied)["digest"] != complete["digest"]


def test_a_malformed_manifest_still_has_a_fingerprint(folder):
    (folder / df.MANIFEST_NAME).write_text("{ not json", encoding="utf-8")
    print_ = df.fingerprint(folder)
    assert print_["bytes"] == 0 and len(print_["digest"]) == 32


# ------------------------------------------------------------------- formats --


def test_the_format_of_a_folder_is_dataset_and_a_folder_without_a_manifest_is_refused(
        folder, tmp_path, con):
    assert formats.detect_format(folder) == formats.DATASET == "dataset"
    assert formats.DATASET not in formats.FORMATS, "a folder is never an upload"
    empty = tmp_path / "plain"
    empty.mkdir()
    with pytest.raises(IngestError, match="plain/ is a folder without _manifest.json"):
        formats.detect_format(empty)
    settings = type("S", (), {"parquet_headroom_factor": 2.5, "disk_headroom_factor": 3.0,
                              "local_headroom_factor": 1.2})()
    assert formats.headroom_factor(settings, formats.DATASET, staged=False) == \
        formats.headroom_factor(settings, formats.PARQUET, staged=False)
    assert formats.source_bytes(folder, formats.DATASET) == df.read(folder).total_bytes
    check = formats.validate(con, folder, formats.DATASET)
    assert check.dataset is not None and formats.source_bytes(folder, "dataset", check) == \
        check.dataset.total_bytes
    with pytest.raises(ValueError):
        formats.select_sql(folder, formats.DATASET)


def test_a_file_check_carries_no_dataset_block(con):
    check = formats.validate(con, REPO_ROOT / "hits_all_models_dummy.parquet", formats.PARQUET)
    assert check.dataset is None and "dataset" not in check.as_dict()


def test_a_staged_folder_is_never_deleted(tmp_path):
    kept = copy_fixture(tmp_path / "kept")
    StagedFile(path=kept, original_name="kept/", size_bytes=1).unlink()
    assert (kept / df.MANIFEST_NAME).is_file() and len(list(kept.iterdir())) == 3
    staged = tmp_path / "upload.csv"
    staged.write_text("a\n")
    StagedFile(path=staged, original_name="u.csv", size_bytes=2).unlink()
    assert not staged.exists()


# ------------------------------------------------------------------- the ingest --


@pytest.fixture
def derives(monkeypatch):
    """Counts the calls to ``recipes.derive``: a folder of n parts is derived once."""
    calls: list[str] = []
    real = recipes.derive

    def counted(ctx):
        calls.append(ctx.name)
        return real(ctx)

    monkeypatch.setattr(recipes, "derive", counted)
    return calls


@pytest.fixture
def made(ingested):
    """Experiment names a test creates, dropped afterwards."""
    names: list[str] = []
    yield names
    with ingested["database"].write_lock() as c:
        for name in names:
            drop_experiment(c, name, ingested["settings"])


def _ingest(ingested, name: str, source: Path, **kwargs):
    with ingested["database"].write_lock() as c:
        return pipeline.run_ingest(c, ingested["settings"], name, source, build_sample=False,
                                   **kwargs)


def test_a_two_part_v2_folder_gives_the_tables_of_the_same_rows_as_one_file(
        ingested, tmp_path, derives, made):
    database, settings = ingested["database"], ingested["settings"]
    folder = copy_fixture(tmp_path / "fold_v2")
    single = one_file(folder, tmp_path / "file_v2.parquet")
    made += ["fold_v2", "file_v2"]
    stages = []
    result = _ingest(ingested, "fold_v2", folder, progress=lambda *a: stages.append(a[:3]))
    assert result.ok, result.warnings
    assert derives == ["fold_v2"], "one derive over the whole manifest"
    assert result.warnings == []
    assert _ingest(ingested, "file_v2", single).ok
    assert_same_tables(database, "fold_v2", "file_v2")

    manifest = archive.read_manifest(settings, "fold_v2")
    dataset = df.read(folder)
    assert [p.file for p in manifest.parts] == ["part-00000.parquet", "part-00001.parquet"]
    assert [p.source_name for p in manifest.parts] == ["fold_v2/part-00000.parquet",
                                                      "fold_v2/part-00001.parquet"]
    assert [p.rows for p in manifest.parts] == [921, 79]
    assert [(p.event_min, p.event_max, p.event_offset) for p in manifest.parts] == [(0, 0, 0),
                                                                                  (1, 1, 0)]
    assert manifest.source_dataset == dataset.source_block()
    assert manifest.source_count() == 1 and (manifest.schema_name, manifest.schema_version) == (
        "hits_all_models", 2)
    with database.read_cursor() as c:
        record = registry.get_experiment(c, "fold_v2")
    assert record.is_ready and record.archive_parts == 2 and record.archive_rows == 1000
    assert record.source_files == ["fold_v2/"]
    report = record.ingest_report["source"]
    assert report["format"] == "dataset" and report["dataset"]["parts"] == 2
    # The packer's rebuild check reaches the verification through the manifest.
    assert result.verification.values["rebuild_check"] == dataset.rebuild_check
    assert result.verification.checks["archive_row_count"] == "PASS"
    assert [s for s in stages if s[0] in ("validate", "archive", "commit")] == [
        ("validate", None, "checking fold_v2/"),
        ("validate", None, "checking part 1 of 2"), ("validate", None, "checking part 2 of 2"),
        ("archive", "two_shower_hits", "copying part 1 of 2"),
        ("archive", "two_shower_hits", "copying part 2 of 2"),
        ("commit", "two_shower_hits")]
    assert stages[-1][0] == "commit"


def test_the_v1_folder_gives_the_tables_of_the_demonstration_file(ingested, tmp_path, derives, made):
    folder = copy_fixture(tmp_path / "fold_v1", V1)
    made.append("fold_v1")
    result = _ingest(ingested, "fold_v1", folder)
    assert result.ok, result.warnings
    assert derives == ["fold_v1"]
    assert_same_tables(ingested["database"], "fold_v1", TABLE)
    assert archive.read_manifest(ingested["settings"], "fold_v1").schema_version == 1


def test_a_failure_part_way_leaves_no_part_behind(ingested, tmp_path, monkeypatch, made):
    folder = copy_fixture(tmp_path / "fold_fail")
    made.append("fold_fail")
    real = load._archive_dataset_part
    seen = []

    def second_fails(con, part, dataset, listed, check, **kwargs):
        seen.append(part.name)
        if len(seen) == 2:
            raise OSError(28, "No space left on device")
        return real(con, part, dataset, listed, check, **kwargs)

    monkeypatch.setattr(load, "_archive_dataset_part", second_fails)
    with pytest.raises(OSError):
        _ingest(ingested, "fold_fail", folder)
    directory = archive.archive_path(ingested["settings"], "fold_fail")
    assert seen == ["part-00000.parquet", "part-00001.parquet"]
    assert not list(directory.glob("part-*")), "every part this load wrote is gone"
    assert (folder / df.MANIFEST_NAME).is_file() and len(list(folder.iterdir())) == 3


def test_a_folder_takes_no_event_offset_and_an_overlapping_append_is_refused(
        ingested, tmp_path, made):
    folder = copy_fixture(tmp_path / "fold_off")
    made.append("fold_off")
    with pytest.raises(IngestError, match="keeps the event numbers its parts carry"):
        _ingest(ingested, "fold_off", folder, event_offset=10)
    assert _ingest(ingested, "fold_off", folder).ok
    before = archive.read_manifest(ingested["settings"], "fold_off")
    from calosrv.ingest import load as load_mod

    written = []
    real_write = load_mod._write_dataset
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(load_mod, "_write_dataset",
                      lambda *a, **k: written.append(1) or real_write(*a, **k))
        with pytest.raises(EventRangeCollisionError, match="ingest the folder into a new experiment"):
            _ingest(ingested, "fold_off", folder, mode="append")
    assert written == [], "the manifest's ranges refuse the append before any part is copied"
    directory = archive.archive_path(ingested["settings"], "fold_off")
    assert sorted(p.name for p in directory.glob("part-*")) == ["part-00000.parquet",
                                                                "part-00001.parquet"]
    assert archive.read_manifest(ingested["settings"], "fold_off").as_dict() == before.as_dict()


def test_a_folder_appended_to_a_file_adds_its_parts_and_keeps_the_experiments_identity(
        ingested, tmp_path, made):
    settings = ingested["settings"]
    first = one_file(V2, tmp_path / "base.parquet")
    folder = repack(V2, tmp_path / "more", shift=100)
    made.append("fold_app")
    assert _ingest(ingested, "fold_app", first).ok
    result = _ingest(ingested, "fold_app", folder, mode="append")
    assert result.ok, result.warnings
    manifest = archive.read_manifest(settings, "fold_app")
    assert [p.source_name for p in manifest.parts] == [
        "base.parquet", "more/part-00000.parquet", "more/part-00001.parquet"]
    assert manifest.source_dataset is None and manifest.source_count() == 2
    with ingested["database"].read_cursor() as c:
        events = [r[0] for r in c.execute(
            f'SELECT DISTINCT event_number FROM "{naming.event_table("fold_app")}" ORDER BY 1'
        ).fetchall()]
        record = registry.get_experiment(c, "fold_app")
    assert events == [0, 1, 100, 101]
    assert record.source_files == ["base.parquet", "more/"]


def test_check_rows_compares_the_archive_with_the_folders_footers(ingested, tmp_path, made):
    folder = copy_fixture(tmp_path / "fold_rows")
    made.append("fold_rows")
    assert _ingest(ingested, "fold_rows", folder).ok
    relation = archive.relation(ingested["settings"], "fold_rows")
    with ingested["database"].read_cursor() as c:
        good = verify.VerificationResult()
        assert verify.check_rows(good, c, folder, relation, 1000, 1000, "dataset") == 1000
        assert good.ok and good.checks["archive_row_count"] == "PASS"
        bad = verify.VerificationResult()
        verify.check_rows(bad, c, folder, relation, 1000, 999, "dataset")
    assert not bad.ok
    assert ("The dataset folder's parts hold 1,000 data rows but their archive parts hold 999."
            in bad.warnings[0])


def test_the_command_line_ingests_a_folder_in_place(ingested, tmp_path, monkeypatch, made):
    from calosrv.ingest import cli

    folder = copy_fixture(tmp_path / "cli_fold")
    monkeypatch.setattr(cli, "load_settings", lambda: ingested["settings"])
    monkeypatch.setattr(cli, "get_database", lambda settings: ingested["database"])
    made.append("cli_fold")
    args = cli.build_parser().parse_args(
        ["--input", str(folder), "--table", "cli_fold", "--direct", "--no-sample"])
    assert cli.run(args) == 0
    with ingested["database"].read_cursor() as c:
        record = registry.get_experiment(c, "cli_fold")
    assert record.is_ready and record.archive_parts == 2
    assert record.source_info["origin"] == "cli" and record.source_info["name"] == "cli_fold/"
    assert record.source_info["path"] == str(folder.resolve())
    assert record.source_info["digest"] == df.fingerprint(folder)["digest"]
    assert len(list(folder.iterdir())) == 3, "the folder is left as it was"
    bare = tmp_path / "bare"
    bare.mkdir()
    args = cli.build_parser().parse_args(["--input", str(bare), "--table", "x_bare", "--direct"])
    assert cli.run(args) == 2


def test_the_source_name_of_a_folder_is_its_name_with_a_slash(ingested, tmp_path):
    folder = copy_fixture(tmp_path / "named")
    assert pipeline.default_source_name(folder) == "named/"
    assert pipeline.default_source_name(folder / "part-00000.parquet") == "part-00000.parquet"
    settings = dataclasses.replace(ingested["settings"], auto_ingest_dir=tmp_path)
    spec = ss.origin_spec(settings, ss.ORIGIN_DROP_FOLDER, folder, "named/")
    assert (spec["name"], spec["relpath"]) == ("named/", "named")
