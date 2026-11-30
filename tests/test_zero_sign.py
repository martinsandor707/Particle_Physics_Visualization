"""−0.0 is read as +0.0 at ingest for the two-shower layouts, and kept for the single-shower ones.

DuckDB's dictionary-encoded Parquet writer stores +0.0 and −0.0 as one value,
whichever it met first, so an archive written from a file that holds both
signs keeps one of them at random. φ = atan2(±0, x < 0) is ±π, so two ingests
of one sorted file differed in ``sum_phi_*_loc`` (by up to 31 × 2π in 293
events on full pion). The two-shower readers add ``+ 0.0`` inside the cast,
so no −0.0 reaches the archive. The single-shower files are read as they are:
their features are pinned to the producer's aggregate.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import duckdb
import numpy as np
import pytest

from calosrv.db import archive, ddl, naming, registry, schemas
from calosrv.db.naming import quote
from calosrv.ingest import csv_spec, parquet_spec, pipeline
from calosrv.query import features, filters

from conftest import SEED_CSV, SEED_FILE


@contextlib.contextmanager
def _experiment(ingested, name: str, source: Path):
    from calosrv.db.bootstrap import drop_experiment

    database, settings = ingested["database"], ingested["settings"]
    try:
        with database.write_lock() as con:
            result = pipeline.run_ingest(con, settings, name, source, build_sample=False)
        yield result
    finally:
        with database.write_lock() as con:
            drop_experiment(con, name, settings)


def _signed_zeros(path: Path) -> int:
    """−0.0 values over every float column of a Parquet file."""
    con = duckdb.connect()
    columns = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()
               if r[1] in ("FLOAT", "DOUBLE")]
    return int(con.execute(
        "SELECT " + " + ".join(f"count(*) FILTER (WHERE {quote(c)} = 0 AND signbit({quote(c)}))"
                               for c in columns)
        + f" FROM read_parquet('{path}')").fetchone()[0])


def test_the_demonstration_file_holds_negative_zeros_its_archive_does_not(ingested):
    assert _signed_zeros(SEED_FILE) > 0, "the seed must exercise the rule"
    part = archive.part_paths(ingested["settings"], ingested["table"])[0]
    assert _signed_zeros(part) == 0


def test_a_csv_with_negative_zeros_is_archived_without_them(ingested):
    assert "-0.0" in SEED_CSV.read_text(encoding="utf-8")
    with _experiment(ingested, "zero_sign_csv", SEED_CSV) as result:
        assert result.ok, result.warnings
        part = archive.part_paths(ingested["settings"], "zero_sign_csv")[0]
        assert _signed_zeros(part) == 0
        # And the values are otherwise the Parquet ingest's, to the bit.
        reference = archive.part_paths(ingested["settings"], ingested["table"])[0]
        con = duckdb.connect()
        assert con.execute(
            f"SELECT count(*) FROM (SELECT * FROM read_parquet('{part}') EXCEPT ALL "
            f"SELECT * FROM read_parquet('{reference}'))").fetchone()[0] == 0


@pytest.fixture(scope="module")
def sorted_file(tmp_path_factory) -> Path:
    """The demonstration file in the packer's sort order, its −0.0 values kept."""
    out = tmp_path_factory.mktemp("sorted") / "sorted.parquet"
    duckdb.connect().execute(
        f"COPY (SELECT * FROM read_parquet('{SEED_FILE}') "
        "ORDER BY event_number, particle_origin, z, cellID) TO '" + str(out) + "' (FORMAT parquet)")
    return out


def test_two_ingests_of_one_sorted_file_give_the_same_azimuths_and_features(ingested, sorted_file):
    with _experiment(ingested, "sorted_once", sorted_file) as first, \
            _experiment(ingested, "sorted_twice", sorted_file) as second:
        assert first.ok and second.ok
        phi = [f"sum_phi_{s}_loc" for s in "ab"] + [f"sum_cos_phi_{s}_loc" for s in "ab"] \
            + [f"sum_sin_phi_{s}_loc" for s in "ab"]
        with ingested["database"].read_cursor() as cur:
            differing = cur.execute(
                f"SELECT count(*) FROM {quote(naming.event_table('sorted_once'))} a "
                f"FULL JOIN {quote(naming.event_table('sorted_twice'))} b USING (event_number) WHERE "
                + " OR ".join(f"a.{c} IS DISTINCT FROM b.{c}" for c in phi)).fetchone()[0]
            assert differing == 0
            records = [registry.get_experiment(cur, n) for n in ("sorted_once", "sorted_twice")]
            assert all(features.direction_counts(r) for r in records)
            for coord in ("lab", "trans", "local"):
                for shower in ("a", "b"):
                    one, two = (features._fetch(cur, r, filters.build(r), coord, shower)
                                for r in records)
                    assert one.values.keys() == two.values.keys()
                    for fid in one.values:
                        assert np.array_equal(one.values[fid], two.values[fid], equal_nan=True), \
                            (coord, shower, fid)


def _standalone_select(tmp_path: Path) -> list[tuple]:
    """One standalone_hits row with −0.0 in its DOUBLE and REAL columns, read both ways."""
    values = []
    for name, sql_type in ddl.STANDALONE_HIT_COLUMNS:
        if sql_type == "VARCHAR":
            values.append(f"'e-' AS {name}")
        elif name in ("x_local", "y_trans", "y"):
            values.append(f"CAST('-0.0' AS {sql_type}) AS {name}")
        else:
            values.append(f"CAST(1 AS {sql_type}) AS {name}")
    parquet = tmp_path / "standalone.parquet"
    csv = tmp_path / "standalone.csv"
    con = duckdb.connect()
    con.execute(f"COPY (SELECT {', '.join(values)}) TO '{parquet}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT {', '.join(values)}) TO '{csv}' (HEADER)")
    check = parquet_spec.validate(con, parquet)
    assert check.schema is schemas.STANDALONE_HITS
    out = []
    for sql in (parquet_spec.select_sql(parquet, 0, check),
                csv_spec.select_sql(csv, 0, csv_spec.validate_header(csv))):
        out.append(con.execute(
            f"SELECT signbit(x_local), signbit(y_trans), signbit(y) FROM ({sql})").fetchone())
    return out


def test_a_standalone_file_keeps_its_signs(tmp_path):
    assert _standalone_select(tmp_path) == [(True, True, True), (True, True, True)]
    # The two-shower readers normalise the same spelling, inside the pinned cast.
    for schema in (schemas.HITS_ALL_MODELS, schemas.HITS_ALL_MODELS_V2):
        sql = csv_spec.select_sql(Path("x.csv"), 0, schema)
        assert 'CAST("x_local" + 0.0 AS REAL) AS "x_local"' in sql or \
            ("x_local" not in schema.names and 'CAST("x" + 0.0 AS REAL) AS "x"' in sql)
        assert 'CAST("energy" + 0.0 AS DOUBLE)' in sql and '"cellID"' in sql
        assert 'CAST("cellID"' not in sql and 'CAST("particle_origin"' not in sql
    standalone = csv_spec.select_sql(Path("x.csv"), 0, schemas.STANDALONE_HITS)
    assert "+ 0.0" not in standalone
