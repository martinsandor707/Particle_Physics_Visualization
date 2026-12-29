"""sample.py: slide 11's dashboard sample, in calosrv's v2 hit layout, refused on what calosrv refuses."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import duckdb
import numpy as np
import pytest

from ai4eic import schema
from ai4eic import sample as smp
from synth_helper import write_synth

from calosrv.db.ddl import HIT_COLUMNS_V2

N_PAIRS = 150


@pytest.fixture(scope="module")
def table(tmp_path_factory) -> Path:
    return write_synth(tmp_path_factory.mktemp("synth"), "proton", N_PAIRS)


@pytest.fixture(scope="module")
def written(table, tmp_path_factory):
    out = tmp_path_factory.mktemp("sample") / "proton_sample.parquet"
    return smp.write_sample(table, out), out


def _lit(p) -> str:
    return "'" + str(p).replace("'", "''") + "'"


def _events_d(path) -> dict[int, float]:
    con = duckdb.connect()
    try:
        return {int(e): float(d) for e, d in con.execute(
            f"SELECT event_number, max(CAST(centroid_AB_distance AS DOUBLE)) FROM read_parquet({_lit(path)}) "
            "GROUP BY event_number").fetchall()}
    finally:
        con.close()


# ------------------------------------------------------------------------------------------------ layout --

def test_columns_order_and_types_are_calosrvs_v2(written):
    summary, out = written
    con = duckdb.connect()
    rows = con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(out)})").fetchall()
    sql = {"REAL": "FLOAT"}
    assert [(r[0], r[1]) for r in rows] == [(n, sql.get(t, t)) for n, t in HIT_COLUMNS_V2]
    assert [r[0] for r in rows] == [n for n, _ in HIT_COLUMNS_V2]
    zero = con.execute(f"SELECT max(abs(earliest_contribution_time_A)) + max(abs(earliest_contribution_time_B)), "
                       f"count(*) FROM read_parquet({_lit(out)})").fetchone()
    assert zero[0] == 0.0 and zero[1] == summary["rows"]
    assert summary["checks"] and all(c["ok"] for c in summary["checks"].values())
    # The table's own row order, (event_number, particle_origin, z, cellID), is kept.
    unsorted = con.execute(f"""SELECT count(*) FROM (SELECT (event_number, particle_origin, z, cellID) AS k,
        lag((event_number, particle_origin, z, cellID)) OVER (ORDER BY rn) AS prev
        FROM (SELECT *, row_number() OVER () AS rn FROM read_parquet({_lit(out)}))) WHERE k < prev""").fetchone()[0]
    assert unsorted == 0
    assert not out.with_name(out.name + ".partial").exists()
    assert summary["bytes"] == out.stat().st_size and len(summary["sha256"]) == 64


def test_classes_populated_and_their_d_ranges_respected(written, table):
    summary, out = written
    d = _events_d(out)
    for name, (lo, hi) in smp.DEFAULT_CLASSES.items():
        c = summary["classes"][name]
        assert c["available"] > 0 and c["selected"] == min(2000, c["available"])
        in_class = [e for e, v in d.items() if lo <= v < hi]
        assert len(in_class) == c["selected"]
        assert lo <= c["d_min"] <= c["d_max"] < hi
    # Only the classes' events, and every event of each class (n_per_class above what is available).
    assert len(d) == sum(c["selected"] for c in summary["classes"].values())
    assert all(any(lo <= v < hi for lo, hi in smp.DEFAULT_CLASSES.values()) for v in d.values())
    # The rows are the source's rows of those events, every one of them.
    man, parts = smp.read_manifest(table)
    con = duckdb.connect()
    src = f"read_parquet([{', '.join(_lit(p) for p in parts)}])"
    listed = ", ".join(map(str, d))
    n_src = con.execute(f"SELECT count(*) FROM {src} WHERE event_number IN ({listed})").fetchone()[0]
    assert n_src == summary["rows"]
    cols = ", ".join(f'"{c}"' for c in schema.COLUMNS)
    diff = con.execute(f"SELECT count(*) FROM (SELECT {cols} FROM {src} WHERE event_number IN ({listed}) "
                       f"EXCEPT ALL SELECT {cols} FROM read_parquet({_lit(out)}))").fetchone()[0]
    assert diff == 0


def test_deterministic_for_a_seed(table, tmp_path):
    a = smp.write_sample(table, tmp_path / "a.parquet", n_per_class=5, seed=7)
    b = smp.write_sample(table, tmp_path / "b.parquet", n_per_class=5, seed=7,
                         classes=dict(reversed(list(smp.DEFAULT_CLASSES.items()))))
    c = smp.write_sample(table, tmp_path / "c.parquet", n_per_class=5, seed=8)
    ea, eb, ec = (sorted(_events_d(tmp_path / f"{x}.parquet")) for x in "abc")
    assert ea == eb, "the pick must not depend on the classes' order"
    assert len(ea) == 10 and ea != ec
    assert a["rows"] == b["rows"]


def test_selection_rule():
    cand = np.array([40, 10, 30, 20, 50, 60])
    got = smp.select_events(cand, 3, seed=42)
    ids = np.sort(cand)
    want = np.sort(ids[np.random.default_rng(42).choice(6, size=3, replace=False)])
    assert got.tolist() == want.tolist()
    assert smp.select_events(cand, 10, seed=1).tolist() == ids.tolist()
    assert smp.select_events(np.array([], dtype=np.int64), 3, seed=1).size == 0


def test_tolerances_are_calosrvs():
    from calosrv.ingest import verify

    assert smp.MOMENTUM_TOLERANCE_GEV == verify.MOMENTUM_TOLERANCE_GEV == 1e-5
    assert smp.THETA_TOLERANCE_RAD == verify.THETA_TOLERANCE_RAD == 2e-6


def test_overlapping_or_bad_classes_are_refused(table, tmp_path):
    with pytest.raises(ValueError, match="overlap"):
        smp.write_sample(table, tmp_path / "x.parquet", classes={"a": (0, 100), "b": (50, 200)})
    with pytest.raises(ValueError):
        smp.write_sample(table, tmp_path / "x.parquet", classes={"a": (100, 50)})
    assert not (tmp_path / "x.parquet").exists()


def test_manifest_is_the_only_part_list(table, tmp_path):
    copy = tmp_path / table.name
    shutil.copytree(table, copy)
    # A stale part beside the listed ones is never read.
    shutil.copy(copy / "part-00000.parquet", copy / "part-99999.parquet")
    s = smp.write_sample(copy, tmp_path / "s.parquet")
    assert s["events_total"] == N_PAIRS and s["parts"] == len(json.loads((copy / "_manifest.json").read_text())["parts"])
    man = json.loads((copy / "_manifest.json").read_text())
    man["columns"] = man["columns"][:-1]
    (copy / "_manifest.json").write_text(json.dumps(man))
    with pytest.raises(ValueError, match="v3 layout"):
        smp.write_sample(copy, tmp_path / "t.parquet")


# ---------------------------------------------------------------------------------------------- refusals --

def _close_event(table) -> tuple[int, Path]:
    """An event of the 'close' class and the part holding it."""
    man, parts = smp.read_manifest(table)
    con = duckdb.connect()
    src = f"read_parquet([{', '.join(_lit(p) for p in parts)}])"
    e = con.execute(f"SELECT min(event_number) FROM {src} WHERE centroid_AB_distance < 80").fetchone()[0]
    for p, path in zip(man["parts"], parts):
        if p["event_min"] <= e <= p["event_max"]:
            return int(e), path
    raise AssertionError("no part holds the event")


def _inject(table, tmp_path, column: str, expr: str, where: str) -> tuple[Path, int]:
    """A copy of the folder with ``column`` replaced by ``expr`` on the close event's rows matching ``where``."""
    copy = tmp_path / "faulty" / table.name
    shutil.copytree(table, copy)
    e, path = _close_event(table)
    part = copy / path.name
    tmp = part.with_suffix(".tmp")
    con = duckdb.connect()
    cond = f"event_number = {e} AND ({where})"
    n = con.execute(f"SELECT count(*) FROM read_parquet({_lit(part)}) WHERE {cond}").fetchone()[0]
    typ = dict((r[0], r[1]) for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(part)})").fetchall())
    con.execute(f"COPY (SELECT * REPLACE (CAST(CASE WHEN {cond} THEN {expr} ELSE \"{column}\" END AS {typ[column]}) "
                f"AS \"{column}\") FROM read_parquet({_lit(part)})) TO {_lit(tmp)} (FORMAT parquet)")
    con.close()
    os.replace(tmp, part)
    return copy, int(n)


def _first_a_row(table) -> str:
    e, path = _close_event(table)
    con = duckdb.connect()
    cell = con.execute(f"SELECT min(cellID) FROM read_parquet({_lit(path)}) WHERE event_number = {e} "
                       "AND particle_origin = 'A'").fetchone()[0]
    return f"particle_origin = 'A' AND cellID = {int(cell)}"


@pytest.mark.parametrize("fault", ["nan_model", "origin", "off_grid_z", "truth", "d_varies"])
def test_a_fault_is_refused_with_its_count_and_nothing_written(table, tmp_path, fault):
    one = _first_a_row(table)
    column, expr, where, check = {
        "nan_model": ("energy_absolute_gradcam", "'NaN'::FLOAT", one, "finite_model_columns"),
        "origin": ("particle_origin", "'C'", one, "particle_origin"),
        "off_grid_z": ("z", "z + 3.0", one, "z_layer_grid"),
        "truth": ("energy_absolute_true", "energy_absolute_true + 0.01", "particle_origin = 'A'", "truth_momentum"),
        "d_varies": ("centroid_AB_distance", "centroid_AB_distance + 1.0", one, "d_constant_per_event"),
    }[fault]
    copy, n = _inject(table, tmp_path, column, expr, where)
    assert n >= 1
    out = tmp_path / "out" / "s.parquet"
    with pytest.raises(smp.SampleRefused) as info:
        smp.write_sample(copy, out)
    checks = info.value.summary["checks"]
    assert checks[check]["ok"] is False
    assert checks[check]["count"] == (1 if fault == "d_varies" else n)
    assert check in str(info.value)
    assert not out.exists() and not out.with_name(out.name + ".partial").exists()


# ----------------------------------------------------------------------------------------- calosrv ingest --

def test_calosrv_ingests_the_sample(written, tmp_path, monkeypatch):
    """The sample goes through calosrv's real ingest (pipeline.run_ingest) and verifies."""
    summary, out = written
    from calosrv.config import load_settings
    from calosrv.db import schemas
    from calosrv.db.bootstrap import bootstrap
    from calosrv.db.connection import get_database, reset_database
    from calosrv.ingest import pipeline
    from calosrv.ingest.jobs import reset_job_store
    from calosrv.query.cache import reset_cache

    for k in list(os.environ):
        if k.startswith("CALOSRV_") or k in ("CONTAINER_MEMORY_GB", "DUCKDB_THREADS"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CALOSRV_DATA_DIR", str(tmp_path / "calosrv-data"))
    monkeypatch.setenv("CALOSRV_MODEL_DIR", str(tmp_path / "no-models"))
    monkeypatch.setenv("CALOSRV_LOCAL_INGEST_DIR", "")
    monkeypatch.setenv("DUCKDB_MEMORY_GB", "2")
    monkeypatch.setenv("CALOSRV_ALLOW_RAM_STORAGE", "1")  # pytest's tmp_path may be a tmpfs; the data are small

    con = duckdb.connect()
    found = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(out)})").fetchall()]
    assert schemas.detect_names(out.name, found).columns == HIT_COLUMNS_V2

    reset_database(), reset_job_store(), reset_cache()
    try:
        settings = load_settings()
        database = get_database(settings)
        with database.write_lock() as dcon:
            bootstrap(dcon, settings)
            outcome = pipeline.run_ingest(dcon, settings, "ai4eic_sample", out)
        v = outcome.verification
        assert v.ok, v.as_dict()
        assert outcome.n_events == sum(c["selected"] for c in summary["classes"].values())
        assert outcome.n_hits == summary["rows"]
        assert v.checks["truth_consistency"] == "PASS" and v.checks["per_shower_constancy"] == "PASS"
    finally:
        reset_database(), reset_job_store(), reset_cache()
