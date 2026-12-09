"""The hit-direction rule of two-shower Group-1 (derived version 3), and what it leaves alone.

A hit within ``group1.DIRECTION_FLOOR_MM`` (1 µm) of its frame's z axis has no
azimuth, and one within it of the frame's origin no polar angle. The rebuilt
per-shower frames put a shower's on-axis hits exactly there, where the stored
coordinates had 10⁻¹³ mm of noise and an arbitrary direction; the rule makes
both give the same statistics. φ is also read of ``y + 0.0`` so a −0.0 never
turns +π into −π. Single-shower experiments keep core.py's own expressions:
their features are pinned to the producer's aggregate.
"""

from __future__ import annotations

import math
import re

import duckdb
import pytest

from calosrv.db import ddl, group1
from calosrv.ingest import derive_events, derive_events_single

#: (event, origin, x, y, z, x_trans, y_trans, z_trans, x_local, y_local, z_local, energy)
HITS = [
    # Event 1, shower A. The first hit is at its entry point (the per-shower
    # frames' origin); the second sits on the local axis; the third 1.0001 µm
    # off it; the fourth has −0.0 for y_local and x_local < 0; the fifth is
    # 0.9 µm off the axis but far from the origin, so it keeps its θ only.
    (1, "A", 100.0, 50.0, 3662.4, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.4),
    (1, "A", 100.0, 50.0, 3682.9, 0.0, 0.0, 20.5, 0.0, 0.0, 20.5, 0.3),
    (1, "A", 148.3, 50.0, 3703.4, 48.3, 0.0, 41.0, 1.0001e-3, 0.0, 41.0, 0.2),
    (1, "A", 52.0, 50.0, 3723.9, -48.0, 0.0, 61.5, -5.0, -0.0, 61.5, 0.1),
    (1, "A", 100.0, 98.6, 3744.4, 0.0, 48.6, 82.0, 0.0, 0.9e-3, 82.0, 0.05),
    # Event 1, shower B: ordinary hits, none near an axis.
    (1, "B", -300.0, 20.0, 3662.4, 0.0, 10.0, 0.0, 3.0, 10.0, 0.0, 0.5),
    (1, "B", -251.7, 20.0, 3682.9, 48.3, 10.0, 20.5, 40.0, 12.0, 25.0, 0.5),
]


@pytest.fixture()
def con() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("""CREATE TABLE hits (event_number INTEGER, particle_origin VARCHAR,
                   x REAL, y REAL, z REAL, x_trans REAL, y_trans REAL, z_trans REAL,
                   x_local REAL, y_local REAL, z_local REAL, energy DOUBLE)""")
    con.executemany("INSERT INTO hits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", HITS)
    assert con.execute("SELECT count(*) FROM hits WHERE y_local = 0 AND signbit(y_local)").fetchone()[0] == 1
    return con


def _rule_scan(con, **keywords) -> dict:
    sql = group1.scan_sql("hits", "TRUE", derive_events.GROUP1_MEMBERS, **keywords)
    cursor = con.execute(sql)
    names = [d[0] for d in cursor.description]
    return dict(zip(names, cursor.fetchone()))


def _hit_angles(con, **keywords) -> list[tuple]:
    sql = group1.hit_sql("hits", "TRUE", derive_events.GROUP1_MEMBERS, **keywords)
    return con.execute(f"SELECT ph_loc, th_loc, ph_trn, th_trn FROM ({sql}) "
                       "WHERE m_a ORDER BY lz").fetchall()


def test_a_hit_at_the_origin_has_no_direction_and_one_just_off_the_axis_keeps_its_azimuth(con):
    rows = _hit_angles(con, direction_floor_mm=group1.DIRECTION_FLOOR_MM, normalise_zero=True)
    origin, on_axis, off_axis, negative_zero, near_axis = rows
    assert origin == (None, None, None, None)
    assert on_axis[0] is None and on_axis[1] == pytest.approx(0.0)            # θ along the axis
    assert off_axis[0] == 0.0                                                 # 1.0001 µm: kept
    assert negative_zero[0] == math.pi                                        # atan2(+0, x < 0)
    assert near_axis[0] is None and near_axis[1] is not None                  # 0.9 µm: θ only


def test_the_counts_the_means_and_the_resultant_use_only_hits_with_a_direction(con):
    sums = _rule_scan(con, direction_floor_mm=group1.DIRECTION_FLOOR_MM, normalise_zero=True,
                      direction_counts=True)
    assert sums["n_hits_a"] == 5
    assert (sums["n_phi_a_loc"], sums["n_theta_a_loc"]) == (2, 4)
    assert (sums["n_phi_a_trn"], sums["n_theta_a_trn"]) == (3, 4)
    assert (sums["n_phi_a_abs"], sums["n_theta_a_abs"]) == (5, 5)
    assert sums["sum_phi_a_loc"] == pytest.approx(math.pi)                    # 0 + π
    assert (sums["n_phi_b_loc"], sums["n_theta_b_loc"]) == (2, 2)            # B: nothing near

    names = ", ".join(f"{v!r} AS {k}" for k, v in sums.items() if k != "event_number")
    con.execute(f"CREATE TABLE g AS SELECT {names}")
    avg_phi, avg_theta, resultant = con.execute(
        f"SELECT {group1.feature_sql('avg_phi', 'loc', 'a', counts=True)}, "
        f"{group1.feature_sql('avg_theta', 'loc', 'a', counts=True)}, "
        f"{group1.resultant_sql('loc', 'a', counts=True)} FROM g").fetchone()
    assert avg_phi == pytest.approx(math.pi / 2)                              # (0 + π) / 2, not / 5
    assert avg_theta == pytest.approx(sums["sum_theta_a_loc"] / 4)
    assert resultant == pytest.approx(0.0, abs=1e-12)                         # φ = 0 and π cancel
    # Every hit without a direction: the means are NULL, never a division by zero.
    con.execute("UPDATE g SET n_phi_a_loc = 0, n_theta_a_loc = 0, sum_phi_a_loc = NULL, "
                "sum_theta_a_loc = NULL, sum_cos_phi_a_loc = NULL, sum_sin_phi_a_loc = NULL")
    assert con.execute(
        f"SELECT {group1.feature_sql('avg_phi', 'loc', 'a', counts=True)}, "
        f"{group1.resultant_sql('loc', 'a', counts=True)} FROM g").fetchone() == (None, None)


def test_the_defaults_are_core_pys_expressions_for_single_shower_experiments(con):
    """No floor and no normalisation: a hit at the origin keeps θ = π/2 and φ = 0, as core.py
    gives them, and the −0.0 hit keeps −π. The single-shower derive asks for nothing else."""
    origin, on_axis, _, negative_zero, near_axis = _hit_angles(con)
    assert origin == (0.0, pytest.approx(math.pi / 2), 0.0, pytest.approx(math.pi / 2))
    assert on_axis[0] == 0.0 and near_axis[0] is not None
    assert negative_zero[0] == -math.pi
    default = group1.scan_sql("hits", "TRUE", {"a": None})
    assert not re.search(r"\bn_(phi|theta)_", default)
    assert "+ 0.0" not in default and "THEN NULL" not in default
    assert group1.scan_sql("hits", "TRUE", {"a": None}) == group1.scan_sql(
        "hits", "TRUE", {"a": None}, direction_floor_mm=None, normalise_zero=False,
        direction_counts=False)
    for feature in group1.FEATURES:
        sql = group1.feature_sql(feature, "loc")
        assert not re.search(r"\bn_(phi|theta)_", sql) and "nullif" not in sql
    source = derive_events_single.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "direction_floor_mm" not in text and "normalise_zero" not in text


def test_the_two_shower_event_table_names_every_count_it_fills():
    names = [n for n, _ in ddl.EVENT_COLUMNS_V3]
    counts = [n for n, _ in ddl.group1_direction_columns(("a", "b"))]
    assert names[-len(counts):] == counts
    aggregates = {**group1.aggregates("a", True, direction_counts=True),
                  **group1.aggregates("b", True, direction_counts=True)}
    assert set(counts) <= set(aggregates)
