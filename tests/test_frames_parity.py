"""The per-shower frame rebuild of a ``hits_all_models`` v2 archive, bit for bit with the packer.

``tools/pack_hits.py`` rebuilt the six frame columns before it dropped them, and
checked the rebuild against the producer's own columns. calosrv rebuilds them
again when it reads the archive (``ingest/frames.py``), and the two must agree
to the last bit, or the packer's ``rebuild_check`` would describe a rebuild
calosrv does not make. Three relations are compared:

* the demonstration file, its stored frame columns dropped;
* a synthetic one holding every edge the rule has: 'A+B' rows, a first layer
  whose hits share one x, hits exactly on the axis and at the entry point,
  rows that define no P0, a shower with no usable row, and −0.0 inputs;
* the packed v2 fixture, against the v1 demonstration file's stored columns,
  which must reproduce the manifest's ``rebuild_check`` exactly.

The packer imports pyarrow, which this environment does not carry, so its
``rebuild_sql`` is read with ``ast`` and executed alone, never imported. Every
connection runs one thread: DuckDB sums a group's DOUBLEs in the order its
threads deliver them, and the comparisons here are to the bit.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import duckdb
import pytest

from calosrv.db import archive, ddl
from calosrv.ingest import frames

REPO = Path(__file__).resolve().parent.parent
PACKER = REPO / "tools" / "pack_hits.py"
SEED = REPO / "hits_all_models_dummy.parquet"
V2_DIR = REPO / "tests" / "fixtures" / "dataset_v2_dummy"


def _packer_rebuild_sql():
    """``pack_hits.rebuild_sql``, compiled from its source alone."""
    tree = ast.parse(PACKER.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "rebuild_sql")
    namespace: dict = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(PACKER), "exec"), namespace)
    return namespace["rebuild_sql"]


PACKER_REBUILD = _packer_rebuild_sql()


def _con() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET threads = 1")
    return con


def _same_bits(left: str, right: str) -> str:
    """A predicate true where two REAL frame columns hold the same value with the same sign."""
    return " AND ".join(
        f"{left}.{c} IS NOT DISTINCT FROM {right}.{c} "
        f"AND signbit({left}.{c}) IS NOT DISTINCT FROM signbit({right}.{c})"
        for c in frames.FRAME_COLUMNS)


def _compare_all_three(con: duckdb.DuckDBPyConnection, part: Path) -> int:
    """Rows of ``part`` (stored columns plus ``rn``) where the packer, ``frames.rebuild_sql``
    and the read view do not agree to the bit; asserts the row counts match."""
    con.execute(f"CREATE OR REPLACE TABLE chk AS SELECT * FROM read_parquet('{part}')")
    table = frames.p0_table_name("parity")
    frames.build_p0_table(con, archive.relation_sql([part]), table)
    view = archive.relation_sql([part], frames=frames.frame_columns(table))
    n_rows = con.execute("SELECT count(*) FROM chk").fetchone()[0]
    counts = con.execute(
        f"""SELECT count(*),
                   count(*) FILTER (WHERE NOT ({_same_bits('a', 'b')})),
                   count(*) FILTER (WHERE NOT ({_same_bits('a', 'v')}))
            FROM ({PACKER_REBUILD('chk')}) a
            JOIN ({frames.rebuild_sql('chk')}) b USING (rn)
            JOIN {view} v USING (rn)"""
    ).fetchone()
    assert counts[0] == n_rows
    frames.drop_p0_table(con, table)
    return counts[1] + counts[2]


def test_the_restated_rebuild_and_the_read_view_match_the_packer_on_the_demonstration_file(tmp_path):
    con = _con()
    part = tmp_path / "stored.parquet"
    # The stored frame columns are what is rebuilt, so the archive does not hold them.
    dropped = ", ".join(ddl.FRAME_REBUILT)
    con.execute(f"COPY (SELECT * EXCLUDE ({dropped}), row_number() OVER () AS rn "
                f"FROM read_parquet('{SEED}')) TO '{part}' (FORMAT parquet)")
    assert _compare_all_three(con, part) == 0


def _synthetic_rows() -> list[tuple]:
    """``(rn, event, origin, x, y, z, energy, theta_A, theta_B, phi_A, phi_B)``.

    Event 1: shower A's first layer (z 3662.4) holds three hits sharing x = 100,
    so P0x = 100 exactly, and two at y = ±10 with equal energy beside a
    heavier one at y = 0, so P0y = 0 exactly; a deeper hit sits on the axis
    (x 100, y 0) and one at the entry point itself; an 'A+B' row in the first
    layer counts for both showers; shower B carries −0.0 positions and angles.
    Event 2: no 'A' row at all (no P0 of A), a zero-energy row and a NULL-energy
    row that define no P0 but still get frame coordinates, and −0.0 everywhere
    the rule allows.
    """
    th_a, th_b, ph_a, ph_b = 0.2, -0.0, -0.0, 2.5
    z0 = 3662.39990234375
    rows = [
        (1, 1, "A", 100.0, 10.0, z0, 0.25, th_a, th_b, ph_a, ph_b),
        (2, 1, "A", 100.0, -10.0, z0, 0.25, th_a, th_b, ph_a, ph_b),
        (3, 1, "A", 100.0, 0.0, z0, 0.5, th_a, th_b, ph_a, ph_b),
        (4, 1, "A", 100.0, 0.0, z0 + 20.5, 0.75, th_a, th_b, ph_a, ph_b),       # on the axis
        (5, 1, "A", 148.27, 52.4, z0 + 41.0, 0.1, th_a, th_b, ph_a, ph_b),
        (6, 1, "A+B", 100.0, 0.0, z0, 0.05, th_a, th_b, ph_a, ph_b),            # both first layers
        (7, 1, "B", -0.0, -0.0, z0, 0.3, th_a, th_b, ph_a, ph_b),
        (8, 1, "B", -0.0, 48.6, z0 + 20.5, 0.2, th_a, th_b, ph_a, ph_b),
        (9, 1, "B", -48.27, -0.0, z0 + 41.0, 1e-12, th_a, th_b, ph_a, ph_b),
        (10, 2, "B", -200.0, -0.0, z0 + 20.5, 0.4, -0.0, 0.3, -0.0, -0.0),
        (11, 2, "B", -151.73, 48.6, z0 + 20.5, 0.6, -0.0, 0.3, -0.0, -0.0),
        (12, 2, "B", -200.0, -0.0, z0, 0.0, -0.0, 0.3, -0.0, -0.0),            # zero energy
        (13, 2, "B", -200.0, 97.2, z0 + 41.0, None, -0.0, 0.3, -0.0, -0.0),    # NULL energy
        (14, 2, "B", -200.0, -0.0, z0 + 61.5, 0.2, -0.0, 0.3, -0.0, -0.0),    # on B's axis
    ]
    return rows


def test_every_edge_of_the_rule_matches_the_packer_to_the_bit(tmp_path):
    con = _con()
    con.execute("""CREATE TABLE src (rn BIGINT, event_number INTEGER, particle_origin VARCHAR,
                   x REAL, y REAL, z REAL, energy DOUBLE, incoming_theta_A REAL,
                   incoming_theta_B REAL, incoming_phi_A REAL, incoming_phi_B REAL)""")
    con.executemany("INSERT INTO src VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", _synthetic_rows())
    assert con.execute("SELECT count(*) FILTER (WHERE signbit(x) AND x = 0) FROM src").fetchone()[0] > 0
    part = tmp_path / "synthetic.parquet"
    con.execute(f"COPY src TO '{part}' (FORMAT parquet)")
    assert _compare_all_three(con, part) == 0

    # What the rule says, read off the view.
    table = frames.p0_table_name("edges")
    assert frames.build_p0_table(con, archive.relation_sql([part]), table) == 3   # A1, B1, B2
    view = archive.relation_sql([part], frames=frames.frame_columns(table))
    got = {row[0]: row[1:] for row in con.execute(
        f"SELECT rn, {', '.join(frames.FRAME_COLUMNS)} FROM {view} ORDER BY rn").fetchall()}
    p0 = {(ev, sh): (pz, px, py) for ev, sh, pz, px, py in con.execute(
        f"SELECT ev, sh, pz, px, py FROM {table}").fetchall()}
    assert p0[(1, "a")][1:] == (100.0, 0.0)              # shared x, symmetric y: exact
    assert got[4][:2] == (0.0, 0.0) and got[3][:3] == (0.0, 0.0, 0.0)
    assert got[6] == (0.0,) * 6                          # 'A+B' at the origin of both frames
    assert (2, "a") not in p0                            # no shower A in event 2
    # No stored −0.0: every result is normalised.
    signed = con.execute(
        f"SELECT count(*) FROM {view} WHERE "
        + " OR ".join(f"({c} = 0 AND signbit({c}))" for c in frames.FRAME_COLUMNS)).fetchone()[0]
    assert signed == 0


def test_the_v2_fixtures_rebuild_reproduces_its_manifests_rebuild_check():
    """The packer's own numbers, from the packed parts against the producer's columns."""
    manifest = json.loads((V2_DIR / "_manifest.json").read_text(encoding="utf-8"))
    check = manifest["rebuild_check"]
    assert check["tolerance_mm"] == frames.PACKER_TOLERANCE_MM
    parts = [V2_DIR / p["file"] for p in manifest["parts"]]
    con = _con()
    table = frames.p0_table_name("fixture")
    frames.build_p0_table(con, archive.relation_sql(parts), table)
    view = archive.relation_sql(parts, frames=frames.frame_columns(table))
    aggregates = []
    for c in frames.FRAME_COLUMNS:
        d = f"(CAST(r.{c} AS DOUBLE) - CAST(s.{c} AS DOUBLE))"
        aggregates += [f"max(abs({d}))", f"count(*) FILTER (WHERE r.{c} IS DISTINCT FROM s.{c})",
                       f"count(*) FILTER (WHERE (r.{c} IS NULL) <> (s.{c} IS NULL) "
                       f"OR coalesce(abs({d}) > {check['tolerance_mm']}, false))"]
    row = con.execute(
        f"SELECT count(*), {', '.join(aggregates)} FROM {view} r "
        f"JOIN read_parquet('{SEED}') s USING (event_number, particle_origin, cellID)"
    ).fetchone()
    assert row[0] == manifest["rows"] == 1000
    for i, c in enumerate(frames.FRAME_COLUMNS):
        expected = check["columns"][c]
        assert row[1 + 3 * i] == expected["max_abs_mm"], c
        assert row[2 + 3 * i] == expected["float32_differs"], c
        assert row[3 + 3 * i] == expected["rows_over_tolerance"] == 0, c


def test_the_view_adds_the_derived_and_frame_columns_after_the_stored_ones():
    parts = sorted(V2_DIR.glob("part-*.parquet"))
    con = _con()
    stored = [r[0] for r in con.execute(
        f"DESCRIBE SELECT * FROM {archive.relation_sql(parts)}").fetchall()]
    assert stored == [n for n, _ in ddl.HIT_COLUMNS_V2]
    table = frames.p0_table_name("columns")
    frames.build_p0_table(con, archive.relation_sql(parts), table)
    view = archive.relation_sql(parts, derived=tuple(ddl.DERIVED_ON_READ.items()),
                                frames=frames.frame_columns(table))
    described = con.execute(f"DESCRIBE SELECT * FROM {view}").fetchall()
    names = [r[0] for r in described]
    assert names == stored + list(ddl.DERIVED_ON_READ) + list(ddl.FRAME_REBUILT)
    types = {r[0]: r[1] for r in described}
    assert types["incoming_momentum_bin_A"] == "UTINYINT"
    assert all(types[c] == "FLOAT" for c in ddl.FRAME_REBUILT)
    # Without either, the relation is the bare read_parquet every caller had.
    assert archive.relation_sql(parts).startswith("read_parquet([")
    with pytest.raises(ValueError):
        archive.relation_sql([])


def test_a_malformed_rebuild_check_costs_a_sentence_not_the_ingest():
    """Review W5 #11: a third-party manifest's rebuild_check is quoted, never trusted to parse."""
    from calosrv.ingest import verify as verify_mod

    for block, phrase in (
        ({"columns": ["x_local"]}, "could not be read"),
        ({"columns": {"x_local": {"max_abs_mm": "abc"}}, "tolerance_mm": None}, "x_local not reported"),
        ({"columns": {"x_local": {"max_abs_mm": 0.0009}}, "tolerance_mm": "1e-3"}, "x_local 0.9 µm"),
        ("not a block", "No packer check"),
    ):
        result = verify_mod.VerificationResult()
        verify_mod.report_frame_rebuild(result, block)
        text = " ".join(str(n) for n in result.notices)
        assert phrase in text, (block, text)
