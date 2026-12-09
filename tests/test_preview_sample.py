"""The drag preview's hash sample (10x round, C3): reproducible, bounded, and scaled right.

``proj_<name>_s10`` used to be ``USING SAMPLE 10 PERCENT (bernoulli, 42)`` in scan
order, which kept different hits in two ingests of one file and grew with the
data. It is now a murmur3 ``fmix32`` hash of each hit's key below
``floor(p * 2**32)``, with ``p = min(0.10, cap / n_hits)`` stored on the record.
These tests hold the hash to its pure-Python twin (and murmur3's own reference
value), the sample to the same rows under any row order, its size to the
binomial expectation, and the readers' ``100 / percent`` scale to the stored p.
"""

from __future__ import annotations

import contextlib
import dataclasses
import math
from pathlib import Path

import duckdb
import pytest

from calosrv.db import naming, registry
from calosrv.db.naming import quote
from calosrv.ingest import derive_proj, pipeline
from calosrv.query import filters, projections, sampling

from conftest import SEED_FILE

KEY = "event_number, ix, iy, iz, org"

INT32_MIN, INT32_MAX = -(2 ** 31), 2 ** 31 - 1


# ------------------------------------------------------------ the hash --

#: Extreme and ordinary keys: the INT32 ends of event_number, ordinals at 0, at
#: 0xFFFF, and above it, where the 16-bit mask applies.
GRID = [
    (e, ix, iy, iz, org)
    for e in (INT32_MIN, INT32_MIN + 1, -1, 0, 1, 12_345, INT32_MAX - 1, INT32_MAX)
    for ix, iy in ((0, 0), (211, 103), (0xFFFF, 0xFFFF), (0x10000, 70_000), (0x1FFFF, 3))
    for iz, org in ((0, 0), (59, 2), (0xFFFF, 0xFFFF), (0x10005, 0x10001))
]

#: Pinned values: a change of the hash silently changes every experiment's preview
#: rows, so it must be a deliberate edit of this table.
PINNED = {
    (INT32_MIN, 0, 0, 0, 0): 3_150_898_711,
    (INT32_MAX, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF): 1_825_400_799,
    (0, 70_000, 1, 2, 3): 4_104_711_284,
    (12_345, 211, 103, 59, 2): 3_657_967_761,
}


def _key_table(con: duckdb.DuckDBPyConnection, keys) -> None:
    # INTEGER ordinals, so values above 0xFFFF reach the mask (proj_ stores
    # USMALLINT / UTINYINT, which cannot hold them).
    con.execute("CREATE TABLE k (event_number INTEGER, ix INTEGER, iy INTEGER, iz INTEGER, "
                "org INTEGER)")
    con.executemany("INSERT INTO k VALUES (?, ?, ?, ?, ?)", [list(k) for k in keys])


def test_fmix32_is_murmur3s_finaliser():
    # The reference implementation's fmix32(1) (MurmurHash3.cpp, Appleby).
    assert derive_proj._fmix32(1) == 0x514E28B7
    assert derive_proj._fmix32(0) == 0


def test_the_python_twin_equals_both_sql_forms_on_extreme_keys():
    con = duckdb.connect()
    _key_table(con, GRID)
    # No DuckDB overflow error on any key: the masks and the % 2**32 steps hold.
    expression = dict(
        (tuple(r[:5]), r[5]) for r in con.execute(
            f"SELECT {KEY}, {derive_proj.preview_hash_sql('k')} FROM k").fetchall())
    staged = dict(
        (tuple(r[:5]), r[5]) for r in con.execute(
            f"SELECT {KEY}, _preview_h FROM {derive_proj.preview_hash_relation('k')}").fetchall())
    assert len(expression) == len(GRID)
    for key in GRID:
        python = derive_proj.preview_hash(*key)
        assert 0 <= python < 2 ** 32
        assert expression[key] == python, key
        assert staged[key] == python, key
    for key, value in PINNED.items():
        assert derive_proj.preview_hash(*key) == value, key


def test_the_masks_drop_bits_above_sixteen():
    assert derive_proj.preview_hash(5, 0x10000 + 7, 3, 4, 1) == derive_proj.preview_hash(5, 7, 3, 4, 1)
    assert derive_proj.preview_hash(5, 7, 3, 0x30004, 0x10001) == derive_proj.preview_hash(5, 7, 3, 4, 1)
    assert derive_proj.preview_hash(5, 7, 3, 4, 1) != derive_proj.preview_hash(6, 7, 3, 4, 1)


# --------------------------------------------------------- the fraction --

@pytest.mark.parametrize(("n_hits", "cap", "expected"), [
    (0, 10_000_000, 0.10),
    (1_000, 10_000_000, 0.10),
    (24_161_893, 10_000_000, 0.10),
    (100_000_000, 10_000_000, 0.10),          # the boundary: cap / 0.10
    (100_000_001, 10_000_000, 10_000_000 / 100_000_001),
    (221_000_000, 10_000_000, 10_000_000 / 221_000_000),
    (300_000, 5_000, 5_000 / 300_000),
])
def test_the_fraction_is_ten_percent_up_to_the_cap_and_cap_over_n_above(n_hits, cap, expected):
    assert derive_proj.preview_fraction(n_hits, cap) == pytest.approx(expected, rel=1e-15)
    assert derive_proj.preview_fraction(n_hits, cap) <= derive_proj.PREVIEW_MAX_FRACTION


def test_the_threshold_is_the_floor_of_p_times_two_to_the_32():
    assert derive_proj.preview_threshold(0.10) == 429_496_729
    assert derive_proj.preview_threshold(1.0) == 2 ** 32
    assert derive_proj.preview_threshold(0.0) == 0


# ----------------------------------------------- a synthetic projection --

N_SYNTH = 300_000


def _projection(con: duckdb.DuckDBPyConnection, name: str, order: str) -> None:
    """A projection-shaped table of N_SYNTH unique keys, inserted in ``order``."""
    con.execute(
        f"CREATE TABLE {quote(naming.proj_table(name))} AS "
        f"SELECT (i // 600)::INTEGER AS event_number, (i % 212)::USMALLINT AS ix, "
        f"((i // 212) % 104)::USMALLINT AS iy, ((i // 3) % 60)::UTINYINT AS iz, "
        f"(i % 3)::UTINYINT AS org, 1e-3 * (1 + (i * 7919) % 1000)::DOUBLE AS energy "
        f"FROM range({N_SYNTH}) t(i) ORDER BY {order}"
    )


@pytest.fixture(scope="module")
def synth():
    con = duckdb.connect()
    con.execute("SET threads = 4")
    con.execute("SET preserve_insertion_order = false")
    _projection(con, "synth", "i")
    _projection(con, "shuffled", "md5(CAST(i AS VARCHAR))")
    keys = con.execute(f"SELECT count(DISTINCT ({KEY})) FROM proj_synth").fetchone()[0]
    assert keys == N_SYNTH, "the synthetic keys must be unique"
    yield con
    con.close()


def _difference(con, left: str, right: str, columns: str = "*") -> int:
    a, b = quote(left), quote(right)
    return int(con.execute(
        f"SELECT (SELECT count(*) FROM (SELECT {columns} FROM {a} EXCEPT ALL SELECT {columns} FROM {b})) "
        f"+ (SELECT count(*) FROM (SELECT {columns} FROM {b} EXCEPT ALL SELECT {columns} FROM {a}))"
    ).fetchone()[0])


def _within_five_sigma(rows: int, p: float, n: int) -> None:
    sigma = math.sqrt(n * p * (1 - p))
    assert abs(rows - p * n) < 5 * sigma, (rows, p * n, sigma)


@pytest.mark.parametrize("cap", [10_000_000, 5_000])
def test_the_sample_size_is_binomial_about_p_n(synth, cap):
    rows, fraction = derive_proj.build_sample(synth, "synth", cap, N_SYNTH)
    assert fraction == derive_proj.preview_fraction(N_SYNTH, cap)
    _within_five_sigma(rows, fraction, N_SYNTH)
    assert rows == synth.execute("SELECT count(*) FROM proj_synth_s10").fetchone()[0]


def test_the_sample_keeps_the_projections_columns_in_order(synth):
    derive_proj.build_sample(synth, "synth", 10_000_000, N_SYNTH)
    columns = [synth.execute(f"SELECT column_name, data_type FROM information_schema.columns "
                             f"WHERE table_name = '{t}' ORDER BY ordinal_position").fetchall()
               for t in ("proj_synth", "proj_synth_s10")]
    assert columns[0] == columns[1]


def test_the_sample_is_the_same_under_any_row_order_and_any_rebuild(synth):
    derive_proj.build_sample(synth, "synth", 5_000, N_SYNTH)
    first = synth.execute("SELECT * FROM proj_synth_s10").fetchall()
    synth.execute("CREATE OR REPLACE TABLE first_sample AS SELECT * FROM proj_synth_s10")
    derive_proj.build_sample(synth, "synth", 5_000, N_SYNTH)
    assert _difference(synth, "first_sample", "proj_synth_s10") == 0
    derive_proj.build_sample(synth, "shuffled", 5_000, N_SYNTH)
    assert _difference(synth, "first_sample", "proj_shuffled_s10") == 0
    assert len(first) > 0
    # Every kept row is exactly the rows whose hash is below the threshold.
    threshold = derive_proj.preview_threshold(5_000 / N_SYNTH)
    expected = sum(1 for k in synth.execute(f"SELECT {KEY} FROM proj_synth").fetchall()
                   if derive_proj.preview_hash(*k) < threshold)
    assert expected == len(first)


def test_the_scaled_sample_sum_estimates_the_exact_sum(synth, monkeypatch):
    monkeypatch.setattr(sampling, "SAMPLE_THRESHOLD_ROWS", 0)
    rows, fraction = derive_proj.build_sample(synth, "synth", 5_000, N_SYNTH)
    record = registry.ExperimentRecord(table_name="synth", n_hits=N_SYNTH, has_sample=True,
                                       sample_fraction=fraction)
    decision = sampling.decide(record, True, 10.0)
    assert decision.sampled and decision.percent == pytest.approx(100.0 * fraction)
    exact, squares = synth.execute("SELECT sum(energy), sum(energy * energy) FROM proj_synth").fetchone()
    sampled = synth.execute("SELECT sum(energy) FROM proj_synth_s10").fetchone()[0]
    estimate = sampled * 100.0 / decision.percent
    # The Horvitz-Thompson standard error of a Poisson-sampled sum.
    se = math.sqrt((1 - fraction) / fraction * squares)
    assert abs(estimate - exact) < 5 * se, (estimate, exact, se)


# -------------------------------------------------------- the decision --

def _record(fraction: float | None, n_hits: int) -> registry.ExperimentRecord:
    return registry.ExperimentRecord(table_name="r", n_hits=n_hits, has_sample=True,
                                     sample_fraction=fraction)


def test_a_capped_fraction_sets_the_percent_and_names_the_cap():
    n = 2_222_222_222
    decision = sampling.decide(_record(10_000_000 / n, n), True, 10.0)
    assert decision.sampled
    assert decision.percent == pytest.approx(100.0 * 10_000_000 / n)
    assert decision.reason == (
        "Drag preview served from a fixed sample of about 10,000,000 hits (0.45% of the table, "
        "cap 10,000,000 hits); release the slider for the exact result.")


def test_an_uncapped_fraction_reads_ten_percent_and_names_the_cap_it_is_given():
    record = _record(0.10, 24_161_893)
    decision = sampling.decide(record, True, 10.0, cap_rows=10_000_000)
    assert decision.percent == 10.0
    assert "about 2,416,189 hits (10% of the table, below the cap of 10,000,000 hits)" \
        in decision.reason
    # Without the cap, or with one lowered below the sample since it was built,
    # no number is named that did not build this table.
    for cap in (None, 1_000_000):
        assert "below the hit cap)" in sampling.decide(record, True, 10.0, cap_rows=cap).reason


def test_a_legacy_row_reads_the_passed_ten_percent():
    decision = sampling.decide(_record(None, 24_161_893), True, 10.0)
    assert decision.sampled and decision.percent == 10.0
    assert decision.reason.startswith("Drag preview served from a 10% unbiased sample")


def test_the_other_branches_are_unchanged():
    assert not sampling.decide(_record(0.05, 24_161_893), False, 10.0).sampled
    assert not sampling.decide(_record(0.05, 1_000), True, 10.0).sampled
    absent = dataclasses.replace(_record(0.05, 24_161_893), has_sample=False)
    assert not sampling.decide(absent, True, 10.0).sampled


@pytest.mark.parametrize(("percent", "text"), [
    (10.0, "10"), (4.52, "4.5"), (1.0, "1"), (0.452, "0.45"), (0.0452, "0.045")])
def test_a_small_percent_keeps_two_significant_digits(percent, text):
    assert sampling.percent_text(percent) == text


# ------------------------------------------------ through a real ingest --

@contextlib.contextmanager
def _experiment(ingested, name: str, source: Path, cap: int):
    from calosrv.db.bootstrap import drop_experiment

    database = ingested["database"]
    settings = dataclasses.replace(ingested["settings"], preview_cap_rows=cap)
    try:
        with database.write_lock() as con:
            pipeline.run_ingest(con, settings, name, source, build_sample=True)
        with database.read_cursor() as con:
            yield con, registry.require_ready(con, name)
    finally:
        with database.write_lock() as con:
            drop_experiment(con, name, settings)


def _shuffled(source: Path, destination: Path) -> Path:
    con = duckdb.connect()
    con.execute(
        f"COPY (SELECT * EXCLUDE (file_row_number) FROM read_parquet('{source}', file_row_number = true) "
        f"ORDER BY md5(CAST(file_row_number AS VARCHAR))) TO '{destination}' (FORMAT parquet)")
    con.close()
    return destination


def test_two_ingests_of_reordered_files_keep_the_same_preview_rows(ingested, tmp_path):
    shuffled = _shuffled(SEED_FILE, tmp_path / "shuffled.parquet")
    order = "SELECT x, y, z, energy FROM read_parquet('{}') LIMIT 50"
    reader = duckdb.connect()
    assert reader.execute(order.format(SEED_FILE)).fetchall() \
        != reader.execute(order.format(shuffled)).fetchall(), "the copy must be reordered"
    cap = 50
    with _experiment(ingested, "preview_order_a", SEED_FILE, cap) as (con_a, rec_a):
        keys_a = sorted(con_a.execute(
            f"SELECT {KEY} FROM {quote(naming.proj_table('preview_order_a', sampled=True))}").fetchall())
        fraction_a = rec_a.sample_fraction
    with _experiment(ingested, "preview_order_b", shuffled, cap) as (con_b, rec_b):
        keys_b = sorted(con_b.execute(
            f"SELECT {KEY} FROM {quote(naming.proj_table('preview_order_b', sampled=True))}").fetchall())
        assert rec_b.sample_fraction == fraction_a
    assert keys_a and keys_a == keys_b
    assert fraction_a == pytest.approx(cap / rec_a.n_hits)
    assert rec_a.has_sample


def test_the_stored_fraction_drives_a_readers_scale(ingested, monkeypatch):
    monkeypatch.setattr(sampling, "SAMPLE_THRESHOLD_ROWS", 0)
    with _experiment(ingested, "preview_scale", SEED_FILE, 50) as (con, record):
        p = record.sample_fraction
        assert p == pytest.approx(50 / record.n_hits) and p < derive_proj.PREVIEW_MAX_FRACTION
        decision = sampling.decide(record, True, ingested["settings"].sample_percent)
        assert decision.sampled and decision.percent == pytest.approx(100.0 * p)
        assert "cap 50 hits" in decision.reason
        spec = filters.build(record)
        exact = projections.fetch_native(con, record, spec)
        preview = projections.scale_sample(
            projections.fetch_native(con, record, spec, sampled=True), decision.percent)
        assert not preview.exact
        total_exact = float(exact.xz.planes["e"].sum())
        total_preview = float(preview.xz.planes["e"].sum())
        squares = con.execute(
            f"SELECT sum(energy * energy) FROM {quote(naming.proj_table('preview_scale'))}"
        ).fetchone()[0]
        se = math.sqrt((1 - p) / p * squares)
        assert abs(total_preview - total_exact) < 5 * se, (total_preview, total_exact, se)
        # The hit count scales by the same 1/p.
        assert preview.n_hits == pytest.approx(record.n_hits, rel=5 / math.sqrt(50))
