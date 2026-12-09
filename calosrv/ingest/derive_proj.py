"""Build the projection table that every interactive query reads.

Three things happen here: laboratory coordinates become ordinal lattice
indices, the per-shower frames' coordinates are carried alongside them, and
unphysical rows are removed.

**Ordinal indexing.** Each laboratory coordinate is replaced by its rank among
the distinct values present in that column, resolved by an equi-join against a
dictionary built from the column itself. Float equality is safe because both
sides originate from the same stored values - no arithmetic is performed on
them. This is what makes the native laboratory view comb-free: an index exists
only if a cell exists.

**Per-shower frames.** ``x_trans``/``y_trans`` and the three local coordinates
are continuous - every shower is shifted by its own energy-weighted entry
point, and the local frame is rotated as well - so they are stored as REAL
millimetres, never as lattice ordinals. ``z_trans`` is always a whole number of
sampling layers counted from the shower's own first layer, so it is stored as
that layer index, ``kt``.

**Sanitisation.** CLAUDE.md section 3 requires unphysical values to be detected
and removed rather than propagated. A negative or non-finite deposited energy is
not a measurement, and a single one would poison a summed-energy cell and the
logarithmic colour scale derived from it. Every rejection is counted by rule and
reported, so a dataset that loses a suspicious number of rows is visible rather
than silently smaller.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, asdict
from typing import Any

import duckdb

from ..db import naming
from ..db.ddl import (
    COORD_SYSTEMS, KIND_TWO_SHOWER, NETWORK_FRAME, PROJ_COLUMN_NAMES, PROJ_SINGLE_COLUMN_NAMES,
    PROJ_SINGLE_COLUMNS, create_proj_table, csv_model_column, drop_table, raw_cam_columns,
    seg_column,
)
from ..db.naming import quote

log = logging.getLogger(__name__)

#: The per-shower frame coordinates a projected row must carry.
FRAME_COORDINATES = ("x_trans", "y_trans", "z_trans", "x_local", "y_local", "z_local")


@dataclass
class SanitationReport:
    """What was removed on the way from the archive to the projection table."""

    total_rows: int = 0
    kept_rows: int = 0
    null_coordinate: int = 0
    null_frame_coordinate: int = 0
    null_energy: int = 0
    non_finite_energy: int = 0
    negative_energy: int = 0
    zero_energy: int = 0
    bad_origin: int = 0
    #: Single-shower rows with no attributed particle: kept, and counted.
    unknown_species: int = 0

    @property
    def removed(self) -> int:
        return self.total_rows - self.kept_rows

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["removed"] = self.removed
        return data

    def log(self) -> None:
        if self.removed == 0:
            log.info("Sanitisation: all %s rows retained", f"{self.total_rows:,}")
            return
        log.warning(
            "Sanitisation removed %s of %s rows (%.4f%%): null coordinate %s, "
            "null or non-finite frame coordinate %s, null energy %s, non-finite "
            "energy %s, negative energy %s, zero energy %s, unknown origin %s",
            f"{self.removed:,}", f"{self.total_rows:,}",
            100.0 * self.removed / max(1, self.total_rows),
            f"{self.null_coordinate:,}", f"{self.null_frame_coordinate:,}",
            f"{self.null_energy:,}", f"{self.non_finite_energy:,}",
            f"{self.negative_energy:,}", f"{self.zero_energy:,}", f"{self.bad_origin:,}",
        )


def _frame_ok(p: str) -> str:
    return " AND ".join(
        f"{p}{c} IS NOT NULL AND isfinite({p}{c})" for c in FRAME_COORDINATES
    )


def keep_predicate(alias: str = "", origin: bool = True) -> str:
    """The rows worth projecting, optionally qualified by a table alias.

    Zero-energy hits are dropped alongside negative ones: they contribute
    nothing to any sum, but they do occupy a lattice cell, and an occupancy
    statistic that counts them overstates how much of the detector actually saw
    the shower. A row without finite per-shower coordinates, or with an origin
    other than A, B or 'A+B', cannot be placed in every frame and is dropped
    from all of them, so the frames always describe the same hits. A
    single-shower file has no origin column (``origin=False``): every row is
    the one shower's.
    """
    p = f"{alias}." if alias else ""
    keep = (
        f"isfinite({p}x) AND isfinite({p}y) AND isfinite({p}z) "
        f"AND {p}energy IS NOT NULL AND isfinite({p}energy) AND {p}energy > 0 "
        f"AND {_frame_ok(p)}"
    )
    if origin:
        keep += f" AND {p}particle_origin IN ('A', 'B', 'A+B')"
    return keep


def audit(con: duckdb.DuckDBPyConnection, source: str,
          kind: str = KIND_TWO_SHOWER) -> SanitationReport:
    """Count each rejection rule separately, before anything is removed."""
    frame_bad = " OR ".join(f"{c} IS NULL OR NOT isfinite({c})" for c in FRAME_COORDINATES)
    if kind != KIND_TWO_SHOWER:
        return _audit_single(con, source, frame_bad)
    row = con.execute(
        f"""
        SELECT count(*),
               count(*) FILTER (WHERE x IS NULL OR y IS NULL OR z IS NULL
                                  OR NOT isfinite(x) OR NOT isfinite(y) OR NOT isfinite(z)),
               count(*) FILTER (WHERE {frame_bad}),
               count(*) FILTER (WHERE energy IS NULL),
               count(*) FILTER (WHERE energy IS NOT NULL AND NOT isfinite(energy)),
               count(*) FILTER (WHERE energy IS NOT NULL AND isfinite(energy)
                                  AND energy < 0),
               count(*) FILTER (WHERE energy IS NOT NULL AND isfinite(energy)
                                  AND energy = 0),
               count(*) FILTER (WHERE particle_origin IS NULL
                                  OR particle_origin NOT IN ('A', 'B', 'A+B')),
               count(*) FILTER (WHERE {keep_predicate()})
        FROM {source}
        """
    ).fetchone()
    return SanitationReport(
        total_rows=int(row[0]),
        null_coordinate=int(row[1]),
        null_frame_coordinate=int(row[2]),
        null_energy=int(row[3]),
        non_finite_energy=int(row[4]),
        negative_energy=int(row[5]),
        zero_energy=int(row[6]),
        bad_origin=int(row[7]),
        kept_rows=int(row[8]),
    )


def _audit_single(con: duckdb.DuckDBPyConnection, source: str, frame_bad: str) -> SanitationReport:
    row = con.execute(
        f"""
        SELECT count(*),
               count(*) FILTER (WHERE x IS NULL OR y IS NULL OR z IS NULL
                                  OR NOT isfinite(x) OR NOT isfinite(y) OR NOT isfinite(z)),
               count(*) FILTER (WHERE {frame_bad}),
               count(*) FILTER (WHERE energy IS NULL),
               count(*) FILTER (WHERE energy IS NOT NULL AND NOT isfinite(energy)),
               count(*) FILTER (WHERE energy IS NOT NULL AND isfinite(energy)
                                  AND energy < 0),
               count(*) FILTER (WHERE energy IS NOT NULL AND isfinite(energy)
                                  AND energy = 0),
               count(*) FILTER (WHERE particle_type IS NULL AND {keep_predicate(origin=False)}),
               count(*) FILTER (WHERE {keep_predicate(origin=False)})
        FROM {source}
        """
    ).fetchone()
    return SanitationReport(
        total_rows=int(row[0]), null_coordinate=int(row[1]), null_frame_coordinate=int(row[2]),
        null_energy=int(row[3]), non_finite_energy=int(row[4]), negative_energy=int(row[5]),
        zero_energy=int(row[6]), unknown_species=int(row[7]), kept_rows=int(row[8]),
    )


def _build_dictionaries(con: duckdb.DuckDBPyConnection, source: str) -> None:
    """Temporary coordinate dictionaries: distinct value to dense ordinal."""
    for column in ("x", "y", "z"):
        con.execute(f"DROP TABLE IF EXISTS lat_{column};")
        con.execute(
            f"""
            CREATE TEMP TABLE lat_{column} AS
            SELECT v, CAST(row_number() OVER (ORDER BY v) - 1 AS INTEGER) AS i
            FROM (
                SELECT DISTINCT {quote(column)} AS v
                FROM {source}
                WHERE isfinite({quote(column)})
            )
            """
        )


def projection_select(layer_pitch_mm: float) -> list[str]:
    """``expression AS column`` for every projection column, in table order."""
    expressions: dict[str, str] = {
        "event_number": "h.event_number",
        "ix": "CAST(lx.i AS USMALLINT)",
        "iy": "CAST(ly.i AS USMALLINT)",
        "iz": "CAST(lz.i AS UTINYINT)",
        "org": ("CAST(CASE h.particle_origin WHEN 'A' THEN 0 WHEN 'B' THEN 1 "
                "ELSE 2 END AS UTINYINT)"),
        "xt": "h.x_trans",
        "yt": "h.y_trans",
        "kt": f"CAST(round(h.z_trans / {float(layer_pitch_mm)!r}) AS UTINYINT)",
        "xl": "h.x_local",
        "yl": "h.y_local",
        "zl": "h.z_local",
        "energy": "h.energy",
        "e1": "h.incoming_momentum_A",
        "e2": "h.incoming_momentum_B",
        "d": "h.centroid_AB_distance",
    }
    for column, csv_name, *_ in raw_cam_columns():
        expressions[column] = f"h.{quote(csv_name)}"
    for kind in ("pred", "true"):
        for coord in COORD_SYSTEMS:
            csv_name = csv_model_column("segmentation", NETWORK_FRAME[coord], kind)
            expressions[seg_column(kind, coord)] = f"h.{quote(csv_name)}"
    missing = [c for c in PROJ_COLUMN_NAMES if c not in expressions]
    assert not missing, f"no source for projection columns {missing}"
    return [f"{expressions[c]} AS {c}" for c in PROJ_COLUMN_NAMES]


def projection_select_single(layer_pitch_mm: float) -> list[str]:
    """``expression AS column`` for every single-shower projection column, in table order."""
    expressions: dict[str, str] = {
        "event_number": "h.event_number",
        "ix": "CAST(lx.i AS USMALLINT)",
        "iy": "CAST(ly.i AS USMALLINT)",
        "iz": "CAST(lz.i AS UTINYINT)",
        "org": "CAST(0 AS UTINYINT)",
        "xt": "h.x_trans",
        "yt": "h.y_trans",
        "kt": f"CAST(round(h.z_trans / {float(layer_pitch_mm)!r}) AS UTINYINT)",
        "xl": "h.x_local",
        "yl": "h.y_local",
        "zl": "h.z_local",
        "energy": "h.energy",
        "e1": "h.incoming_momentum",
        "particle_type": "h.particle_type",
        "is_secondary": "h.is_secondary",
        "parent_type": "h.parent_type",
        "daughter_type": "h.daughter_type",
    }
    missing = [c for c in PROJ_SINGLE_COLUMN_NAMES if c not in expressions]
    assert not missing, f"no source for projection columns {missing}"
    return [f"{expressions[c]} AS {c}" for c in PROJ_SINGLE_COLUMN_NAMES]


def build(
    con: duckdb.DuckDBPyConnection,
    name: str,
    source: str,
    layer_pitch_mm: float,
    kind: str = KIND_TWO_SHOWER,
) -> SanitationReport:
    """Create ``proj_<name>`` from the archive relation ``source``.

    A single-shower projection is written in (event, layer, row, column)
    order: a total order, since each cell appears once per event, so the
    table is deterministic and a one-event read touches one row group. The
    two-shower table keeps the archive's order, which the golden lab snapshot
    was taken against.
    """
    proj_physical = naming.proj_table(name)
    two = kind == KIND_TWO_SHOWER

    report = audit(con, source, kind)
    report.log()

    con.execute(drop_table(proj_physical))
    con.execute(create_proj_table(proj_physical) if two
                else create_proj_table(proj_physical, PROJ_SINGLE_COLUMNS))
    _build_dictionaries(con, source)

    log.info("Building %s (lattice ordinals + per-shower frames)", proj_physical)
    names = PROJ_COLUMN_NAMES if two else PROJ_SINGLE_COLUMN_NAMES
    columns = ", ".join(names)
    select = ",\n               ".join(
        projection_select(layer_pitch_mm) if two else projection_select_single(layer_pitch_mm))
    order = "" if two else "\n        ORDER BY h.event_number, lz.i, ly.i, lx.i"
    con.execute(
        f"""
        INSERT INTO {quote(proj_physical)} ({columns})
        SELECT {select}
        FROM {source} h
        JOIN lat_x lx ON h.x = lx.v
        JOIN lat_y ly ON h.y = ly.v
        JOIN lat_z lz ON h.z = lz.v
        WHERE {keep_predicate("h", origin=two)}{order}
        """
    )

    for column in ("x", "y", "z"):
        con.execute(f"DROP TABLE IF EXISTS lat_{column};")

    inserted = int(
        con.execute(f"SELECT count(*) FROM {quote(proj_physical)}").fetchone()[0]
    )
    log.info("%s holds %s rows", proj_physical, f"{inserted:,}")

    if inserted != report.kept_rows:
        # The joins are inner, so a coordinate absent from its own dictionary
        # would silently drop a row. That cannot happen by construction, which
        # is exactly why a mismatch here must be loud.
        log.error(
            "Projection row count %s does not match the %s rows that passed "
            "sanitisation; a lattice join dropped rows unexpectedly.",
            f"{inserted:,}", f"{report.kept_rows:,}",
        )
    report.kept_rows = inserted
    return report


def measure_color_anchors(
    con: duckdb.DuckDBPyConnection, name: str, slab_iz: int
) -> tuple[float, float]:
    """Global colour-scale anchors: the brightest cell over the whole dataset.

    Computed once at ingest so the interactive colour ramp can be *locked* to
    the full dataset rather than rescaled to whatever the sliders currently
    select. Without a lock, a selection carrying a tenth of the energy renders
    identically to the full dataset, and a reader will reasonably conclude that
    nothing changed.

    The maximum is taken across all three panel binnings, since they are
    displayed together and a shared anchor keeps them comparable. The 99.9th
    percentile is stored alongside it as a less outlier-sensitive alternative.
    """
    proj = quote(naming.proj_table(name))
    row = con.execute(
        f"""
        WITH cells AS (
            SELECT sum(energy) AS s FROM {proj}
            WHERE iz <= {int(slab_iz)} GROUP BY ix, iy
            UNION ALL
            SELECT sum(energy) AS s FROM {proj} GROUP BY iy, iz
            UNION ALL
            SELECT sum(energy) AS s FROM {proj} GROUP BY ix, iz
        )
        SELECT max(s), quantile_cont(s, 0.999) FROM cells WHERE s > 0
        """
    ).fetchone()
    cell_max = float(row[0]) if row and row[0] is not None else 0.0
    cell_p999 = float(row[1]) if row and row[1] is not None else cell_max
    log.info(
        "Colour anchors: brightest cell %.6e GeV, p99.9 %.6e GeV",
        cell_max, cell_p999,
    )
    return cell_max, cell_p999


# ------------------------------------------------------ the preview sample --

#: The largest share of a projection the drag preview keeps. Up to
#: ``cap / PREVIEW_MAX_FRACTION`` hits (100 M at the default cap) the sample is
#: today's 10%; above that it holds about ``cap`` rows, so a drag costs the same
#: at any dataset size.
PREVIEW_MAX_FRACTION = 0.10

#: The hash's seed, mixed into the first word. Fixed, so two ingests of the same
#: data keep the same hits.
PREVIEW_HASH_SEED = 42

_TWO_32 = 1 << 32
_MASK_32 = _TWO_32 - 1
_MASK_16 = 0xFFFF
_FMIX_C1 = 0x85EBCA6B
_FMIX_C2 = 0xC2B2AE35

#: The column the staged hash is carried in while the sample is filtered; it is
#: excluded again, so the sample keeps the projection's columns in their order.
_HASH_COLUMN = "_preview_h"


def preview_fraction(n_hits: int, cap: int) -> float:
    """The share of ``n_hits`` projected hits the preview sample keeps.

    ``min(0.10, cap / n_hits)``: every table up to ``cap / 0.10`` hits keeps
    the historical 10%, and a larger one keeps about ``cap`` rows. An empty
    table keeps the 10% nominally, so its record never carries a fraction that
    divides by zero.
    """
    if n_hits <= 0:
        return PREVIEW_MAX_FRACTION
    return min(PREVIEW_MAX_FRACTION, max(1, int(cap)) / float(n_hits))


def preview_threshold(fraction: float) -> int:
    """The 32-bit cut a hash must fall below: ``floor(fraction * 2**32)``.

    The realised inclusion probability is ``threshold / 2**32``, which differs
    from ``fraction`` by less than 2**-32. The registry stores the nominal
    fraction, so a 10% sample still reads exactly 10%; the difference is nine
    orders of magnitude below any figure the preview quotes.
    """
    return int(math.floor(min(max(fraction, 0.0), 1.0) * _TWO_32))


def _fmix32(h: int) -> int:
    h ^= h >> 16
    h = (h * _FMIX_C1) % _TWO_32
    h ^= h >> 13
    h = (h * _FMIX_C2) % _TWO_32
    h ^= h >> 16
    return h


def _words(event_number: int, ix: int, iy: int, iz: int, org: int) -> tuple[int, int, int]:
    w0 = (int(event_number) + (1 << 31)) % _TWO_32
    w1 = (int(ix) & _MASK_16) | ((int(iy) & _MASK_16) << 16)
    w2 = (int(iz) & _MASK_16) | ((int(org) & _MASK_16) << 16)
    return w0, w1, w2


def preview_hash(event_number: int, ix: int, iy: int, iz: int, org: int) -> int:
    """The pure-Python twin of :func:`preview_hash_sql`, for known-answer tests."""
    w0, w1, w2 = _words(event_number, ix, iy, iz, org)
    h = _fmix32(w0 ^ PREVIEW_HASH_SEED)
    h = _fmix32(h ^ w1)
    return _fmix32(h ^ w2)


def _word_sql(alias: str) -> tuple[str, str, str]:
    """The three 32-bit key words as UBIGINT SQL, read from a projection row."""
    a = f"{alias}." if alias else ""
    w0 = (f"CAST((CAST({a}event_number AS BIGINT) + {1 << 31}) % {_TWO_32} AS UBIGINT)")
    w1 = (f"((CAST({a}ix AS UBIGINT) & {_MASK_16}) | "
          f"((CAST({a}iy AS UBIGINT) & {_MASK_16}) << 16))")
    w2 = (f"((CAST({a}iz AS UBIGINT) & {_MASK_16}) | "
          f"((CAST({a}org AS UBIGINT) & {_MASK_16}) << 16))")
    return w0, w1, w2


#: fmix32 as five steps, each a function of the previous value ``{h}``.
_FMIX_STEPS = (
    "xor({h}, {h} >> 16)",
    f"(({{h}}) * {_FMIX_C1}) % {_TWO_32}",
    "xor({h}, {h} >> 13)",
    f"(({{h}}) * {_FMIX_C2}) % {_TWO_32}",
    "xor({h}, {h} >> 16)",
)


def _hash_steps(alias: str = "") -> list[str]:
    """Every step of the hash in order, each a function of the previous ``{h}``.

    The first step reads the key; the others read only ``{h}``. Both SQL forms
    below are built from this one list, so they cannot drift apart.
    """
    w0, w1, w2 = _word_sql(alias)
    steps = [f"xor({w0}, CAST({PREVIEW_HASH_SEED} AS UBIGINT))", *_FMIX_STEPS,
             f"xor({{h}}, {w1})", *_FMIX_STEPS,
             f"xor({{h}}, {w2})", *_FMIX_STEPS]
    return steps


def preview_hash_sql(alias: str = "") -> str:
    """The preview hash as one UBIGINT SQL expression over ``event_number, ix, iy, iz, org``.

    It is order-independent by construction: a row's fate depends on its own
    key alone, never on its position in a scan, so two ingests of the same data
    (in any row order, under ``preserve_insertion_order = false``) keep the
    same hits, which ``USING SAMPLE ... (bernoulli, 42)`` did not. The key is
    the hit's event and lattice cell and its shower, which identify it and are
    identical across re-ingests; ``proj_`` carries no ``cellID``.

    The arithmetic is murmur3's ``fmix32`` chained over three 32-bit words,
    written for DuckDB's checked ``UBIGINT``: an overflow there is an error,
    not a wrap. So each word is masked to 32 bits (the 16-bit fields with
    ``& 0xFFFF``, the event number shifted by 2**31 out of INT32's sign), and
    every product is reduced ``% 2**32``, which keeps the value entering the
    next multiply below 2**32 and every product below 2**64. No signed
    arithmetic and no DuckDB ``hash()``, whose values may change between
    versions.

    The expression repeats its argument at every xor-shift (512 copies of the
    first word): DuckDB evaluates a repeated subexpression once in a SELECT
    list, but **not in a WHERE clause**, where the same expression measured
    80× slower (25 s against 0.3 s for 20 M rows). Filter through
    :func:`preview_hash_relation`, which stages the steps.
    """
    expr = ""
    for index, step in enumerate(_hash_steps(alias)):
        expr = step if index == 0 else step.format(h=f"({expr})")
    return expr


def preview_hash_relation(source: str) -> str:
    """``source``'s rows with their preview hash in :data:`_HASH_COLUMN`, one subquery per step.

    Each step reads the previous step's column, so no expression repeats and a
    filter on the result is pushed down by at most one step (0.21 s for 20 M
    rows, as fast as the hash in a SELECT list).
    """
    h = _HASH_COLUMN
    steps = _hash_steps()
    relation = f"(SELECT *, {steps[0]} AS {h} FROM {source})"
    for step in steps[1:]:
        relation = f"(SELECT * EXCLUDE ({h}), {step.format(h=h)} AS {h} FROM {relation})"
    return relation


def build_sample(
    con: duckdb.DuckDBPyConnection, name: str, cap_rows: int, n_hits: int
) -> tuple[int, float]:
    """Build the drag preview's companion table, ``proj_<name>_s10``; return (rows, fraction).

    Every aggregate the projection endpoint computes is a sum, and a sample in
    which each hit is kept independently with probability ``p`` estimates a
    sum without bias once scaled by ``1/p``, so the preview is a genuine
    statistical estimate rather than a crop. The relative error on a cell
    holding ``k`` hits is about ``1/sqrt(p * k)``.

    A hit is kept when its :func:`preview_hash_sql` falls below
    ``floor(p * 2**32)``, with ``p = preview_fraction(n_hits, cap_rows)``. The
    hash makes the sample a fixed function of the data, identical across
    ingests and row orders, and the cap bounds its size: about ``cap_rows``
    rows above ``cap_rows / 0.10`` hits, today's 10% below. ``p`` is at most
    0.10, so every hit experiment still gets a sample, under its historical
    name ``_s10``. Hits sharing one key (none is expected: one cell per
    lattice position per shower) are kept or dropped together, which leaves
    each hit's inclusion probability, and so the scaled sums, unbiased.

    ``fraction`` is returned for the registry, from which the readers take
    their ``1/p``.
    """
    source = naming.proj_table(name)
    target = naming.proj_table(name, sampled=True)
    fraction = preview_fraction(n_hits, cap_rows)
    threshold = preview_threshold(fraction)
    con.execute(drop_table(target))
    con.execute(
        f"CREATE TABLE {quote(target)} AS SELECT * EXCLUDE ({_HASH_COLUMN}) "
        f"FROM {preview_hash_relation(quote(source))} WHERE {_HASH_COLUMN} < {threshold}"
    )
    rows = int(con.execute(f"SELECT count(*) FROM {quote(target)}").fetchone()[0])
    log.info("%s holds %s rows (hash sample, p = %.6g of %s hits, cap %s)",
             target, f"{rows:,}", fraction, f"{n_hits:,}", f"{cap_rows:,}")
    return rows, fraction
