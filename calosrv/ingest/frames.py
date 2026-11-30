"""Rebuild the per-shower frame coordinates of a ``hits_all_models`` v2 archive.

A v2 file (``tools/pack_hits.py``) does not carry ``x/y/z_trans`` and
``x/y/z_local``: by the project lead's decision of 2026-11-28 they are rebuilt
here, at ingest, from columns the file does carry. The packer rebuilt them the
same way before it dropped them and refused any file whose rebuild differed
from the producer's own columns by more than :data:`PACKER_TOLERANCE_MM`; its
``rebuild_check`` block in the dataset manifest records by how much.

**The rule** (the one ``frame_checks.py`` checks on a v1 file):

* P0 of a shower is the energy-weighted (x, y) centroid of its first populated
  layer, at that layer's z. Shower A is defined by the rows that are not 'B',
  shower B by those that are not 'A': the 'A+B' rows count for both. Only rows
  with a finite position and a finite, positive energy define it.
* ``trans`` of a row is (x, y, z) − P0 of the row's own shower: P0 of A for an
  'A' row, P0 of B for every other row. An 'A+B' row sits at the origin of
  both frames.
* ``local`` is R(θ, φ) applied to ``trans`` with the row's own shower angles,
  the convention ``verify.py`` checks::

      xl =  xt cos θ cos φ + yt cos θ sin φ − zt sin θ
      yl = −xt sin φ + yt cos φ
      zl =  xt sin θ cos φ + yt sin θ sin φ + zt cos θ

**Bit for bit with the packer.** Inputs are taken at their stored precision
(positions and angles REAL, energy DOUBLE), the arithmetic is DOUBLE in the
packer's order, and each result is normalised (``+ 0.0``, so no −0.0 is
stored) and cast to REAL. The centroid is ``xr + Σ (x − xr)·E / Σ E`` with
``xr`` the layer's smallest x, so a layer whose hits share one x gives exactly
that x. :func:`rebuild_sql` is the packer's query restated, kept as the
documented reference and for the parity test; the archive's read view uses the
same arithmetic split in two: :func:`build_p0_table` computes the entry points
once per derive (two rows per event), and :func:`frame_columns` gives the
per-row expressions that join them.

DuckDB sums a group's DOUBLEs in whatever order its threads deliver the rows,
so P0 can differ from the packer's in its last bit when a first layer's rows
are summed in another order, and a rebuilt REAL coordinate can then land one
float32 step away: round-off, far inside the packer's tolerance. On
one thread the two agree to the bit (``tests/test_frames_parity.py``).
"""

from __future__ import annotations

from dataclasses import dataclass

import duckdb

from ..db import naming
from ..db.ddl import FRAME_REBUILT
from ..db.naming import quote

#: The packer refuses a file whose rebuilt frame columns differ from the
#: producer's by more than this (``pack_hits.py`` ``FRAME_TOLERANCE_MM``), the
#: tolerance of calosrv's own frame checks (``verify.py``).
PACKER_TOLERANCE_MM = 0.01

#: The six rebuilt columns, in the packer's order.
FRAME_COLUMNS: tuple[str, ...] = FRAME_REBUILT

#: The prefix of the per-derive P0 table.
P0_PREFIX = "_p0_"


def _real(column: str) -> str:
    """A stored value at its stored REAL precision, widened for DOUBLE arithmetic."""
    return f"CAST(CAST({column} AS REAL) AS DOUBLE)"


#: Rows that define a shower's P0: a finite position and a finite, positive energy.
_USABLE = "isfinite(x) AND isfinite(y) AND isfinite(z) AND e IS NOT NULL AND isfinite(e) AND e > 0"


#: The ``s``, ``lay``, ``ref`` and ``p0`` CTEs over a CTE ``h`` with columns
#: ``ev, o, x, y, z, e``: ``pack_hits.py``'s, so both compute one P0.
_P0_CTES = f"""
    s AS (
        SELECT ev, 'a' AS sh, x, y, z, e FROM h WHERE o <> 'B' AND {_USABLE}
        UNION ALL
        SELECT ev, 'b' AS sh, x, y, z, e FROM h WHERE o <> 'A' AND {_USABLE}
    ),
    lay AS (SELECT ev, sh, min(z) AS z0 FROM s GROUP BY ev, sh),
    ref AS (SELECT s.ev, s.sh, lay.z0, min(s.x) AS xr, min(s.y) AS yr
            FROM s JOIN lay USING (ev, sh) WHERE s.z = lay.z0 GROUP BY s.ev, s.sh, lay.z0),
    p0 AS (SELECT s.ev, s.sh, ref.z0 AS pz,
                  ref.xr + sum((s.x - ref.xr) * s.e) / sum(s.e) AS px,
                  ref.yr + sum((s.y - ref.yr) * s.e) / sum(s.e) AS py
           FROM s JOIN ref USING (ev, sh) WHERE s.z = ref.z0 GROUP BY s.ev, s.sh, ref.z0, ref.xr, ref.yr)"""


def rebuild_sql(relation: str, key: str = "rn") -> str:
    """``SELECT key, x_trans ... z_local`` (REAL) for every row of ``relation``.

    The packer's ``rebuild_sql`` (``tools/pack_hits.py``), restated: the
    relation must expose ``key``, ``event_number``, ``particle_origin``, x, y,
    z, ``energy`` and ``incoming_theta_A/B``, ``incoming_phi_A/B``.
    ``tests/test_frames_parity.py`` holds the two to the same bits.
    """
    return f"""
    WITH h AS (
        SELECT {key} AS k, event_number AS ev, particle_origin AS o,
               {_real('x')} AS x, {_real('y')} AS y, {_real('z')} AS z,
               CAST(energy AS DOUBLE) AS e,
               {_real('incoming_theta_A')} AS tha, {_real('incoming_theta_B')} AS thb,
               {_real('incoming_phi_A')} AS pha, {_real('incoming_phi_B')} AS phb
        FROM {relation}
    ),{_P0_CTES},
    t AS (
        SELECT h.k, h.o,
               CASE WHEN h.o = 'A+B' THEN 0.0 ELSE h.x - p0.px END AS xt,
               CASE WHEN h.o = 'A+B' THEN 0.0 ELSE h.y - p0.py END AS yt,
               CASE WHEN h.o = 'A+B' THEN 0.0 ELSE h.z - p0.pz END AS zt,
               CASE WHEN h.o = 'A' THEN h.tha ELSE h.thb END AS th,
               CASE WHEN h.o = 'A' THEN h.pha ELSE h.phb END AS ph
        FROM h LEFT JOIN p0 ON p0.ev = h.ev AND p0.sh = CASE WHEN h.o = 'A' THEN 'a' ELSE 'b' END
    )
    SELECT k AS {key},
           CAST(xt + 0.0 AS REAL) AS x_trans, CAST(yt + 0.0 AS REAL) AS y_trans, CAST(zt + 0.0 AS REAL) AS z_trans,
           CAST(xt * cos(th) * cos(ph) + yt * cos(th) * sin(ph) - zt * sin(th) + 0.0 AS REAL) AS x_local,
           CAST(-xt * sin(ph) + yt * cos(ph) + 0.0 AS REAL) AS y_local,
           CAST(xt * sin(th) * cos(ph) + yt * sin(th) * sin(ph) + zt * cos(th) + 0.0 AS REAL) AS z_local
    FROM t
    """


def p0_sql(relation: str) -> str:
    """One row per (event, shower) of ``relation``: ``ev, sh ('a' | 'b'), pz, px, py`` (DOUBLE)."""
    return f"""
    WITH h AS (
        SELECT event_number AS ev, particle_origin AS o,
               {_real('x')} AS x, {_real('y')} AS y, {_real('z')} AS z, CAST(energy AS DOUBLE) AS e
        FROM {relation}
    ),{_P0_CTES}
    SELECT ev, sh, pz, px, py FROM p0
    """


def p0_table_name(name: str) -> str:
    """The per-derive P0 table of experiment ``name``: ``_p0_<name>``."""
    return P0_PREFIX + naming.validate_experiment_name(name)


def build_p0_table(con: duckdb.DuckDBPyConnection, relation: str, table: str) -> int:
    """(Re)create the TEMP table ``table`` of every shower's P0 from ``relation``; returns its rows.

    ``relation`` is the archive's stored columns (no frame columns needed). A
    TEMP table belongs to the connection and, created inside a transaction,
    disappears with its ROLLBACK, so a failed rebuild leaves nothing behind;
    the caller drops it when the derive ends either way.
    """
    con.execute(f"CREATE OR REPLACE TEMP TABLE {quote(table)} AS {p0_sql(relation)}")
    return int(con.execute(f"SELECT count(*) FROM {quote(table)}").fetchone()[0])


def drop_p0_table(con: duckdb.DuckDBPyConnection, table: str) -> None:
    """Drop the P0 table; ``duckdb.Error`` propagates (an aborted transaction refuses it)."""
    con.execute(f"DROP TABLE IF EXISTS {quote(table)}")


@dataclass(frozen=True)
class FrameColumns:
    """The read view's frame columns: what ``archive.relation_sql`` needs to add them.

    ``columns`` are ``(name, expression)`` over the hit alias ``h`` and the P0
    alias ``p``; ``join`` joins the P0 table as ``p``.
    """

    p0_table: str
    columns: tuple[tuple[str, str], ...]
    join: str


def frame_columns(p0_table: str) -> FrameColumns:
    """The six frame columns of the read view, from the P0 table ``p0_table``.

    The packer's final SELECT with its ``h`` and ``t`` columns written out in
    place - the same operations in the same order, so the same bits.
    """
    origin = "h.particle_origin"
    xt = f"(CASE WHEN {origin} = 'A+B' THEN 0.0 ELSE {_real('h.x')} - p.px END)"
    yt = f"(CASE WHEN {origin} = 'A+B' THEN 0.0 ELSE {_real('h.y')} - p.py END)"
    zt = f"(CASE WHEN {origin} = 'A+B' THEN 0.0 ELSE {_real('h.z')} - p.pz END)"
    th = (f"(CASE WHEN {origin} = 'A' THEN {_real('h.incoming_theta_A')} "
          f"ELSE {_real('h.incoming_theta_B')} END)")
    ph = (f"(CASE WHEN {origin} = 'A' THEN {_real('h.incoming_phi_A')} "
          f"ELSE {_real('h.incoming_phi_B')} END)")
    columns = (
        ("x_trans", f"CAST({xt} + 0.0 AS REAL)"),
        ("y_trans", f"CAST({yt} + 0.0 AS REAL)"),
        ("z_trans", f"CAST({zt} + 0.0 AS REAL)"),
        ("x_local", f"CAST({xt} * cos({th}) * cos({ph}) + {yt} * cos({th}) * sin({ph}) "
                    f"- {zt} * sin({th}) + 0.0 AS REAL)"),
        ("y_local", f"CAST(-{xt} * sin({ph}) + {yt} * cos({ph}) + 0.0 AS REAL)"),
        ("z_local", f"CAST({xt} * sin({th}) * cos({ph}) + {yt} * sin({th}) * sin({ph}) "
                    f"+ {zt} * cos({th}) + 0.0 AS REAL)"),
    )
    assert tuple(name for name, _ in columns) == FRAME_COLUMNS
    join = (f"LEFT JOIN {quote(p0_table)} p ON p.ev = h.event_number "
            f"AND p.sh = CASE WHEN {origin} = 'A' THEN 'a' ELSE 'b' END")
    return FrameColumns(p0_table=p0_table, columns=columns, join=join)
