"""Post-ingest assertions.

An ingest that quietly loses rows is worse than one that fails, because nothing
downstream can tell. These checks run after the derived tables are built and
either pass or attach a warning to the experiment record, so a dataset that
behaved unexpectedly is visible in the interface rather than only in a log.

Besides row accounting, they check the *contracts* the per-shower frames and
the network columns are used under, each measured on the production file
before it was relied on: that a shower's entry point P0 is one point *and* is
the energy-weighted centroid of the shower's first populated layer
(``frame_checks.py``), that the local coordinates are the translated ones
rotated by that shower's own R(theta, phi), that ``z_trans`` sits on whole
layers, that ``*_true`` is the shower's own incident momentum or polar angle,
and that per-shower network outputs are constant within a shower. The
distance between the D-frame's two anchor definitions is measured here too
and reported, never judged.

A ``hits_all_models`` v2 file carries no frame columns: calosrv rebuilds them
(``frames.py``), so the P0, rotation and layer checks then compare calosrv with
itself and are kept as self-checks. The comparison with the producer's own
columns was made by the packer before it dropped them; its ``rebuild_check``
from the dataset manifest is reported beside them, never judged here.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from ..db import naming
from ..db.ddl import CSV_FRAMES, FRAME_REBUILT, MODEL_FIELDS, MODELS, csv_model_column
from ..db.naming import quote
from ..db.schemas import InputSchema
from ..grid import frame as frame_mod
from ..grid.lattice import Lattice
from ..text import typographic
from . import formats, frame_checks
from .derive_proj import FRAME_COORDINATES, keep_predicate

log = logging.getLogger(__name__)

#: Tolerances, set well above the CSV's six-decimal rounding and REAL storage.
P0_TOLERANCE_MM = 0.01
ROTATION_TOLERANCE_MM = 0.01
LAYER_TOLERANCE_MM = 1e-3
MOMENTUM_TOLERANCE_GEV = 1e-5
THETA_TOLERANCE_RAD = 2e-6


@dataclass
class VerificationResult:
    ok: bool = True
    warnings: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    checks: dict[str, str] = field(default_factory=dict)
    values: dict[str, float | int | None] = field(default_factory=dict)

    def fail(self, key: str, message: str) -> None:
        self.ok = False
        self.checks[key] = "FAIL"
        self.warnings.append(message)
        log.error("Verification failed - %s: %s", key, message)

    def warn(self, key: str, message: str) -> None:
        self.checks[key] = "WARN"
        self.warnings.append(message)
        log.warning("Verification warning - %s: %s", key, message)

    def notice(self, key: str, message: str) -> None:
        self.checks.setdefault(key, "PASS")
        self.notices.append(message)
        log.info("Verification notice - %s: %s", key, message)

    def passed(self, key: str) -> None:
        self.checks.setdefault(key, "PASS")

    def as_dict(self) -> dict:
        return {"ok": self.ok, "checks": self.checks, "values": self.values,
                "warnings": self.warnings, "notices": self.notices}


def _own(column_a: str, column_b: str) -> str:
    return f"CASE WHEN particle_origin = 'A' THEN {column_a} ELSE {column_b} END"


def _exceeds(value, tolerance: float) -> bool:
    """``value > tolerance`` that also fails a NaN, which no comparison does."""
    return value is not None and not (float(value) <= tolerance)


def model_columns(schema: InputSchema | None = None) -> list[str]:
    """The network columns the archive's read view holds, in the v1 file order.

    All 54 for v1 (and when no schema is given). A v2 file carries 32 of them
    and its read view derives four truths, so 36 are checked: the 18
    energy-weighted maps are simply absent.
    """
    every = [csv_model_column(m, f, k) for m in MODELS for f in CSV_FRAMES for k in MODEL_FIELDS]
    if schema is None:
        return every
    held = set(schema.names) | {name for name, _ in schema.derived_on_read}
    return [c for c in every if c in held]


def _archive_checks(con: duckdb.DuckDBPyConnection, source: str, pitch: float,
                    schema: InputSchema | None = None) -> dict:
    """One ungrouped scan of the archive computing every row-level contract.

    Only rows the sanitiser keeps are examined: a row it drops - a missing or
    non-finite energy or coordinate, a bad origin - is already removed and
    counted there, and failing the whole ingest on it would make those counters
    unreachable on a ready experiment. The model columns come from the model
    schema itself, so the hit ``energy`` is never mistaken for a network output,
    and only those the relation holds are read.
    """
    model_columns_held = model_columns(schema)
    finite = {
        c: f"count(*) FILTER (WHERE {quote(c)} IS NULL OR NOT isfinite({quote(c)}))"
        for c in model_columns_held
    }
    theta = _own("incoming_theta_A", "incoming_theta_B")
    phi = _own("incoming_phi_A", "incoming_phi_B")
    # R(theta, phi) of the notebook that produced the local frame: first the
    # laboratory azimuth, then the tilt. Applied to the translated vector.
    xl = (f"(x_trans * cos({theta}) * cos({phi}) + y_trans * cos({theta}) * sin({phi}) "
          f"- z_trans * sin({theta}))")
    yl = f"(-x_trans * sin({phi}) + y_trans * cos({phi}))"
    zl = (f"(x_trans * sin({theta}) * cos({phi}) + y_trans * sin({theta}) * sin({phi}) "
          f"+ z_trans * cos({theta}))")
    momentum = _own("incoming_momentum_A", "incoming_momentum_B")
    aggregates = {
        **{f"nonfinite__{c}": sql for c, sql in finite.items()},
        "max_rotation_residual": (
            f"max(greatest(abs(x_local - {xl}), abs(y_local - {yl}), abs(z_local - {zl})))"
        ),
        "max_layer_residual": (
            f"max(abs(z_trans - round(z_trans / {pitch!r}) * {pitch!r}))"
        ),
        "gradcam_outside": " + ".join(
            f"count(*) FILTER (WHERE {quote(csv_model_column(m, f, 'gradcam'))} < 0 "
            f"OR {quote(csv_model_column(m, f, 'gradcam'))} > 1)"
            for m in MODELS for f in ("absolute", "trans", "local")
        ),
        "shapcam_outside": " + ".join(
            f"count(*) FILTER (WHERE abs({quote(csv_model_column(m, f, 'shapcam'))}) > 1)"
            for m in MODELS for f in ("absolute", "trans", "local")
        ),
        "segmentation_outside": " + ".join(
            f"count(*) FILTER (WHERE {quote(csv_model_column('segmentation', f, k))} < 0 "
            f"OR {quote(csv_model_column('segmentation', f, k))} > 1)"
            for f in ("absolute", "trans", "local") for k in ("pred", "true")
        ),
        "ab_rows": "count(*) FILTER (WHERE particle_origin = 'A+B')",
        "ab_off_origin": (
            "count(*) FILTER (WHERE particle_origin = 'A+B' AND ("
            + " OR ".join(f"{c} <> 0" for c in FRAME_COORDINATES) + "))"
        ),
        "bad_origin": ("count(*) FILTER (WHERE particle_origin IS NULL "
                       "OR particle_origin NOT IN ('A', 'B', 'A+B'))"),
    }
    for frame in ("absolute", "trans", "local"):
        energy_true = quote(csv_model_column("energy", frame, "true"))
        angle_true = quote(csv_model_column("angle", frame, "true"))
        aggregates[f"max_momentum_residual__{frame}"] = (
            f"max(abs({energy_true} - {momentum})) FILTER (WHERE particle_origin <> 'A+B')"
        )
        aggregates[f"max_theta_residual__{frame}"] = (
            f"max(abs({angle_true} - {theta})) FILTER (WHERE particle_origin <> 'A+B')"
        )
    names = list(aggregates)
    row = con.execute(
        f"SELECT {', '.join(f'{sql} AS {quote(k)}' for k, sql in aggregates.items())} "
        f"FROM {source} WHERE {keep_predicate()}"
    ).fetchone()
    return dict(zip(names, row))


# ------------------------------------------------- checks shared by every kind --

def check_rows(
    result: VerificationResult, con: duckdb.DuckDBPyConnection, source: Path | None,
    archive_source: str, archive_rows: int, part_rows: int | None, source_format: str,
) -> int:
    """Every data row of the source reached the archive; returns the archive's rows.

    The parts just written hold the source's rows, and the manifest agrees
    with the parts actually on disk (an append adds one part to several). A
    dataset folder's rows are its listed parts' footers summed, which the
    check before the load matched to its manifest, part by part.
    """
    n_parquet = int(con.execute(f"SELECT count(*) FROM {archive_source}").fetchone()[0])
    result.values["archive_rows"] = n_parquet
    folder = source_format == formats.DATASET
    readable = source is not None and (source.is_dir() if folder else source.is_file())
    expected = formats.count_rows(con, source, source_format) if readable else None
    if n_parquet != archive_rows:
        result.fail("archive_row_count",
                    f"The archive manifest lists {archive_rows:,} rows but its parts hold {n_parquet:,}.")
    elif expected is not None and part_rows is not None and expected != part_rows:
        result.fail("archive_row_count",
                    f"The dataset folder's parts hold {expected:,} data rows but their archive "
                    f"parts hold {part_rows:,}." if folder else
                    f"The source file holds {expected:,} data rows but its archive part holds "
                    f"{part_rows:,}.")
    else:
        result.passed("archive_row_count")
    if n_parquet == 0:
        result.fail("non_empty", "The archive is empty after ingestion.")
    return n_parquet


def check_projection(
    result: VerificationResult, con: duckdb.DuckDBPyConnection, name: str, n_parquet: int
) -> int:
    """The projection is never larger than the archive, and both tables count the same events."""
    proj_physical, event_physical = naming.proj_table(name), naming.event_table(name)
    proj, event = quote(proj_physical), quote(event_physical)
    n_proj = int(con.execute(f"SELECT count(*) FROM {proj}").fetchone()[0])
    n_events = int(con.execute(f"SELECT count(*) FROM {event}").fetchone()[0])
    result.values.update(proj_rows=n_proj, events=n_events)

    # The projection may be smaller (sanitisation) but never larger.
    if n_proj > n_parquet:
        result.fail("projection_size",
                    f"{proj_physical} has more rows ({n_proj:,}) than the archive ({n_parquet:,}).")
    else:
        dropped = n_parquet - n_proj
        if dropped and dropped / n_parquet > 0.05:
            result.warn("projection_size",
                        f"Sanitisation removed {dropped:,} of {n_parquet:,} rows "
                        f"({100.0 * dropped / n_parquet:.2f}%) as unphysical.")
        else:
            result.passed("projection_size")

    # Event counts must agree between the derived tables.
    n_proj_events = int(
        con.execute(f"SELECT count(DISTINCT event_number) FROM {proj}").fetchone()[0]
    )
    if n_proj_events == n_events:
        result.passed("event_count")
    else:
        result.warn("event_count",
                    f"{event_physical} summarises {n_events:,} events but {proj_physical} "
                    f"contains {n_proj_events:,}.")
    return n_events


def check_lattice_bounds(
    result: VerificationResult, con: duckdb.DuckDBPyConnection, name: str,
    lattice_n: tuple[int, int, int] | None, depth_mm: float | None, layer_pitch_mm: float,
) -> None:
    """Lattice and layer indices stay inside what was measured.

    The own-shower layer kt counts whole layer pitches from the shower's
    first layer, so it is bounded by the detector's depth in pitches - not by
    the number of *populated* laboratory layers, which a small file can leave
    below the full count (the demonstration file populates 56 of 60).
    """
    proj = quote(naming.proj_table(name))
    idx = con.execute(f"SELECT max(ix), max(iy), max(iz), max(kt) FROM {proj}").fetchone()
    if lattice_n and all(v is not None for v in idx):
        nx, ny, nz = lattice_n
        n_pitches = int(round(depth_mm / layer_pitch_mm)) + 1 if depth_mm is not None else nz
        if idx[0] < nx and idx[1] < ny and idx[2] < nz and idx[3] < n_pitches:
            result.passed("lattice_bounds")
        else:
            result.fail("lattice_bounds",
                        f"Projection indices ({idx[0]}, {idx[1]}, {idx[2]}, kt {idx[3]}) exceed "
                        f"the measured lattice ({nx}, {ny}, {nz}; {n_pitches} layer pitches).")


def check_energy(result: VerificationResult, con: duckdb.DuckDBPyConnection, name: str) -> None:
    """Deposited energy positive and finite in aggregate."""
    event = quote(naming.event_table(name))
    e_dep = con.execute(
        f"SELECT sum(e_dep), count(*) FILTER (WHERE NOT isfinite(e_dep)) FROM {event}"
    ).fetchone()
    if e_dep[0] is None or not (e_dep[0] > 0) or e_dep[1]:
        result.fail("energy_sanity",
                    f"Total deposited energy is not a usable positive finite value "
                    f"(sum={e_dep[0]}, non-finite events={e_dep[1]}).")
    else:
        result.passed("energy_sanity")


# ------------------------------------------------- Group-1, layers, profiles --

#: Relative tolerance of a per-shower sum against the same energy summed another way.
SUM_TOLERANCE = 1e-9


def check_derived(
    result: VerificationResult, con: duckdb.DuckDBPyConnection, name: str,
    showers: tuple[str, ...], profiles: dict | None = None,
) -> None:
    """Group-1, the layer table and the profile table against each other.

    * Group-1 partitions the event: the showers' hit counts add up to the
      event's exactly and their energies to within rounding.
    * Each shower's cells appear once (``n_cells_s = n_hits_s``).
    * The layers of a shower add up to its cells and energy.
    * Every shower's profile on each axis holds its whole energy - the w bins
      keep every sub-deposit and the ρ axis has an overflow bin - and the
      negative-depth part matches Group-1's.
    * The pooled profiles show no lattice comb.
    """
    event = quote(naming.event_table(name))
    layers = quote(naming.layers_table(name))
    profiles_table = quote(naming.profiles_table(name))
    hits = " + ".join(f"n_hits_{s}" for s in showers)
    energy = " + ".join(f"e_dep_{s}" for s in showers)
    row = con.execute(
        f"""SELECT count(*) FILTER (WHERE {hits} <> n_hits),
                   max(abs(({energy}) - e_dep) / nullif(e_dep, 0)),
                   {' + '.join(f"count(*) FILTER (WHERE n_cells_{s} <> n_hits_{s})" for s in showers)}
            FROM {event}"""
    ).fetchone()
    bad_hits, worst_energy, cell_mismatch = int(row[0] or 0), row[1], int(row[2] or 0)
    result.values.update(group1_energy_residual=worst_energy)
    if bad_hits or _exceeds(worst_energy, 1e-12):
        result.fail("group1_partition",
                    f"The showers' Group-1 sums do not partition the event: {bad_hits:,} event(s) "
                    f"with hit counts that do not add up, energy residual up to {worst_energy}.")
    else:
        result.passed("group1_partition")
    if cell_mismatch:
        result.warn("group1_cells",
                    f"{cell_mismatch:,} shower(s) have more rows than distinct cells; a cell "
                    "appears twice within one shower.")
    else:
        result.passed("group1_cells")

    union = " UNION ALL ".join(
        f"SELECT event_number, {i} AS shower, n_cells_{s} AS cells, e_dep_{s} AS e, "
        f"w_neg_energy_{s} AS e_neg FROM {event} WHERE n_hits_{s} > 0"
        for i, s in enumerate(showers))
    row = con.execute(
        f"""
        WITH s AS ({union}),
        l AS (SELECT event_number, shower, sum(n_cells) AS cells, sum(e_dep) AS e
              FROM {layers} GROUP BY ALL),
        p AS (SELECT event_number, shower, axis, sum(e) AS e, sum(e_wneg) AS e_neg
              FROM {profiles_table} GROUP BY ALL)
        SELECT (SELECT count(*) FROM s LEFT JOIN l USING (event_number, shower)
                WHERE l.cells IS DISTINCT FROM s.cells),
               (SELECT max(abs(l.e - s.e) / s.e) FROM s JOIN l USING (event_number, shower)),
               (SELECT count(*) FROM s JOIN (SELECT DISTINCT event_number, shower, axis FROM p) a
                       USING (event_number, shower)),
               (SELECT count(*) FROM s),
               (SELECT max(abs(p.e - s.e) / s.e) FROM s JOIN p USING (event_number, shower)),
               (SELECT max(abs(p.e_neg - s.e_neg) / s.e) FROM s JOIN p USING (event_number, shower))
        """
    ).fetchone()
    bad_cells, layer_e, n_axis_rows, n_showers, prof_e, prof_neg = row
    result.values.update(layers_energy_residual=layer_e, profiles_energy_residual=prof_e,
                         profiles_negative_residual=prof_neg)
    if int(bad_cells or 0) or _exceeds(layer_e, SUM_TOLERANCE):
        result.fail("layers_consistency",
                    f"The per-layer table disagrees with the event table: {int(bad_cells or 0):,} "
                    f"shower(s) with a different cell count, energy residual up to {layer_e}.")
    else:
        result.passed("layers_consistency")
    if (int(n_axis_rows or 0) != 2 * int(n_showers or 0) or _exceeds(prof_e, SUM_TOLERANCE)
            or _exceeds(prof_neg, SUM_TOLERANCE)):
        result.fail("profiles_conservation",
                    f"The profiles do not hold each shower's energy on both axes "
                    f"({int(n_axis_rows or 0):,} shower-axes for {int(n_showers or 0):,} showers; "
                    f"energy residual up to {prof_e}, negative-depth residual up to {prof_neg}).")
    else:
        result.passed("profiles_conservation")

    comb = (profiles or {}).get("comb") or {}
    threshold = comb.get("threshold", -0.10)
    combed = [axis for axis in ("w", "r")
              if comb.get(axis) is not None and comb[axis] < threshold]
    measured = ", ".join(f"{axis} {comb[axis]:+.2f}" for axis in ("w", "r")
                         if comb.get(axis) is not None)
    if combed:
        result.warn("profiles_comb", typographic(
            f"The pooled profiles alternate bin to bin (lag-1 {measured}, threshold "
            f"{threshold:+.2f}) on {', '.join(combed)}: the sub-deposit splat did not fill "
            "every bin."))
    elif measured:
        result.notice("profiles_comb", typographic(
            f"No comb in the pooled profiles (lag-1 {measured}; a comb is below {threshold:+.2f})."))


def _micrometres(value) -> str | None:
    """A packer figure in mm as a µm phrase, or None when it is missing or not a finite number."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return f"{number * 1000.0:.3g} µm" if math.isfinite(number) else None


def report_frame_rebuild(result: VerificationResult, rebuild_check: dict | None) -> None:
    """Say that the frame columns are calosrv's rebuild, and what the packer measured.

    ``rebuild_check`` is the packer's block: ``{"tolerance_mm": ..., "columns":
    {column: {"max_abs_mm", "float32_differs", "rows_over_tolerance"}}}``. It
    is stored as it came and quoted per column in µm; the packer refuses a file
    above its tolerance, so it is reported, never judged again here.
    """
    result.values["frames_rebuilt"] = True
    result.values["rebuild_check"] = rebuild_check
    rule = ("The per-shower frame columns (x/y/z_trans, x/y/z_local) are not in the file: "
            "calosrv rebuilt them from x, y, z, the energy and each shower's (θ, φ), with P₀ the "
            "energy-weighted centroid of the shower's first populated layer, so the P₀, rotation "
            "and layer checks compare calosrv with itself.")
    columns = rebuild_check.get("columns") if isinstance(rebuild_check, dict) else None
    if not columns:
        result.notice("frame_rebuild",
                      f"{rule} No packer check of the rebuild against the producer's columns "
                      "came with the file.")
        return
    if not isinstance(columns, dict):
        # A manifest from another packer: the block is quoted as it came, never trusted to
        # parse, so a malformed one costs a sentence, not the ingest after its whole derive.
        result.notice("frame_rebuild",
                      f"{rule} The file's packer check of the rebuild could not be read "
                      "(its columns are not a table), so it is not quoted.")
        return
    # The frame columns' own order, whatever order the manifest's JSON keeps them in.
    order = [c for c in FRAME_REBUILT if c in columns] + sorted(str(c) for c in columns
                                                                if c not in FRAME_REBUILT)
    parts = []
    for column in order:
        entry = columns[column]
        worst = _micrometres(entry.get("max_abs_mm") if isinstance(entry, dict) else None)
        parts.append(f"{column} {worst}" if worst is not None else f"{column} not reported")
    tolerance_text = (_micrometres(rebuild_check.get("tolerance_mm"))
                      or "a tolerance it does not state")
    result.notice("frame_rebuild", typographic(
        f"{rule} The packer compared the same rebuild with the producer's columns before it "
        f"dropped them: largest difference {', '.join(parts)}, against its tolerance of "
        f"{tolerance_text}."))


def verify(
    con: duckdb.DuckDBPyConnection,
    name: str,
    source: Path | None,
    archive_source: str,
    archive_rows: int,
    layer_pitch_mm: float,
    part_rows: int | None = None,
    lattice_n: tuple[int, int, int] | None = None,
    depth_mm: float | None = None,
    source_format: str = "csv",
    lattice: Lattice | None = None,
    removed_rows: int = 0,
    *,
    schema: InputSchema | None = None,
    rebuild_check: dict | None = None,
) -> VerificationResult:
    """Check the archive and the derived tables against the source and each other.

    ``lattice`` (the measured detector lattice) enables the two frame checks
    of ``frame_checks.py``, which need the front face and a cell footprint;
    ``removed_rows`` is what the sanitiser dropped, which decides whether a
    P0 that is not the first-layer centroid fails the ingest or only warns.
    ``schema`` is the archive's layout: it decides which network columns the
    finiteness check reads and whether the frame columns were rebuilt here,
    in which case ``rebuild_check`` - the packer's comparison with the
    producer's columns, from the dataset manifest - is reported beside the
    self-checks.
    """
    result = VerificationResult()
    proj_physical = naming.proj_table(name)
    event_physical = naming.event_table(name)
    proj, event = quote(proj_physical), quote(event_physical)

    n_parquet = check_rows(result, con, source, archive_source, archive_rows, part_rows,
                           source_format)
    if n_parquet == 0:
        return result
    n_events = check_projection(result, con, name, n_parquet)

    # 4. Undefined separation: exactly the events with no shower-A row.
    row = con.execute(
        f"""SELECT count(*) FILTER (WHERE d IS NULL),
                   count(*) FILTER (WHERE (d IS NULL) <> (n_a_rows = 0)),
                   count(*) FILTER (WHERE cbx IS NULL)
            FROM {event}"""
    ).fetchone()
    n_no_d, mismatched, no_b = (int(v or 0) for v in row)
    result.values.update(events_no_d=n_no_d)
    if mismatched or no_b:
        result.fail("null_centroid_events",
                    f"{mismatched:,} event(s) have an undefined separation that does not match "
                    f"an absent shower A, and {no_b:,} lack a shower-B centroid.")
    elif n_no_d:
        result.warn("undefined_separation",
                    f"{n_no_d:,} of {n_events:,} events have no hit attributed to shower A, so no "
                    "A centroid and no A-B separation; they are excluded from D-filtered views.")
    else:
        result.passed("undefined_separation")

    check_lattice_bounds(result, con, name, lattice_n, depth_mm, layer_pitch_mm)
    check_energy(result, con, name)

    # 7. Per-shower constancy (event table).
    spreads = con.execute(
        f"""SELECT max(chk_p0_spread), max(chk_pt_spread), coalesce(sum(chk_bad_split), 0),
                   coalesce(sum(n_split_cells), 0), coalesce(sum(n_cells), 0),
                   coalesce(sum(n_ab_rows), 0),
                   count(*) FILTER (WHERE cam_zero_mask <> 0)
            FROM {event}"""
    ).fetchone()
    p0_spread, pt_spread, bad_split, n_split, n_cells, n_ab, n_cam_zero = spreads
    result.values.update(p0_spread_mm=p0_spread, pt_spread=pt_spread,
                         split_cells=int(n_split), cells=int(n_cells), ab_rows=int(n_ab),
                         cam_zero_events=int(n_cam_zero))
    if _exceeds(p0_spread, P0_TOLERANCE_MM):
        result.fail("p0_constancy",
                    f"A shower's entry point P0 (x - x_trans) varies by up to {p0_spread:.4g} mm "
                    "within the shower; the translated frame would not be a rigid shift.")
    else:
        result.passed("p0_constancy")
    if _exceeds(pt_spread, 0.0):
        result.fail("per_shower_constancy",
                    f"Angle or energy network outputs vary within a shower (spread {pt_spread:.4g}).")
    else:
        result.passed("per_shower_constancy")
    if bad_split:
        result.warn("split_cells",
                    f"{int(bad_split):,} cell(s) appear more than once without being one A row "
                    "plus one B row.")
    else:
        result.passed("split_cells")
    if n_cam_zero:
        result.notice("cam_zero",
                      f"{int(n_cam_zero):,} event(s) have at least one network's CAM map "
                      "identically zero; those maps have no peak to normalise.")

    # 8. Row-level contracts, one scan of the archive.
    checks = _archive_checks(con, archive_source, layer_pitch_mm, schema)
    bad_columns = {k.split("__", 1)[1]: int(v) for k, v in checks.items()
                   if k.startswith("nonfinite__") and v}
    if bad_columns:
        result.fail("finite_model_columns",
                    "Non-finite or missing values in: "
                    + ", ".join(f"{c} ({n:,})" for c, n in sorted(bad_columns.items()))
                    + " on rows that are otherwise kept. They are rejected rather than "
                    "replaced, because a filled-in model output would be a fabricated one.")
    else:
        result.passed("finite_model_columns")
    outside = int(checks["gradcam_outside"] or 0) + int(checks["shapcam_outside"] or 0) \
        + int(checks["segmentation_outside"] or 0)
    result.values["cam_values_outside_range"] = outside
    if outside:
        result.warn("cam_ranges",
                    f"{outside:,} model value(s) lie outside their documented range "
                    "(Grad-CAM and voxel fractions in [0, 1], Shap-CAM in [-1, 1]).")
    else:
        result.passed("cam_ranges")
    rotation = checks["max_rotation_residual"]
    result.values["rotation_residual_mm"] = rotation
    if _exceeds(rotation, ROTATION_TOLERANCE_MM):
        result.fail("local_rotation",
                    f"x/y/z_local differ from R(theta, phi) of the own shower applied to the "
                    f"translated coordinates by up to {rotation:.4g} mm.")
    else:
        result.passed("local_rotation")
    layer = checks["max_layer_residual"]
    result.values["layer_residual_mm"] = layer
    if _exceeds(layer, LAYER_TOLERANCE_MM):
        result.fail("trans_layers",
                    f"z_trans is off the {layer_pitch_mm} mm layer grid by up to {layer:.4g} mm.")
    else:
        result.passed("trans_layers")
    def worst(prefix: str) -> float:
        values = [float(checks[f"{prefix}__{f}"] or 0.0) for f in ("absolute", "trans", "local")]
        # Python's max is order-dependent with a NaN; a NaN residual must fail.
        return float("nan") if any(v != v for v in values) else max(values)

    worst_p = worst("max_momentum_residual")
    worst_t = worst("max_theta_residual")
    result.values.update(momentum_residual_gev=worst_p, theta_residual_rad=worst_t)
    if _exceeds(worst_p, MOMENTUM_TOLERANCE_GEV) or _exceeds(worst_t, THETA_TOLERANCE_RAD):
        result.fail("truth_consistency",
                    f"energy_*_true / angle_*_true differ from the own shower's incident "
                    f"momentum / polar angle by up to {worst_p:.3g} GeV / {worst_t:.3g} rad.")
    else:
        result.passed("truth_consistency")
    if checks["bad_origin"]:
        result.fail("ab_rows", f"{int(checks['bad_origin']):,} row(s) have an unknown particle_origin.")
    elif checks["ab_off_origin"]:
        result.fail("ab_rows",
                    f"{int(checks['ab_off_origin']):,} 'A+B' row(s) are not at the origin of "
                    "the per-shower frames.")
    else:
        if checks["ab_rows"]:
            result.notice("ab_rows",
                          f"{int(checks['ab_rows']):,} 'A+B' row(s): at the origin of both "
                          "per-shower frames and counted with shower B.")
        result.passed("ab_rows")

    # 9. What P0 is, and how far the two D-frame anchors sit apart.
    p0_rule = frame_checks.p0_definition_residual(con, archive_source, event_physical)
    result.values["p0_definition_residual_mm"] = p0_rule["max_mm"]
    result.values["p0_definition_showers"] = p0_rule["n_showers"]
    if p0_rule["n_showers"] == 0:
        result.warn("p0_definition", "No shower had an entry point P0 to check against its first layer.")
    elif _exceeds(p0_rule["max_mm"], frame_checks.P0_DEFINITION_TOLERANCE_MM):
        # A per-axis component can be tiny beside the total and write an
        # exponent; its sign takes the typographic minus.
        message = typographic(
            f"A shower's entry point P0 (x - x_trans) differs from the energy-weighted "
            f"centroid of its first populated layer by up to {p0_rule['max_mm']:.4g} mm "
            f"(x {p0_rule['x']:.4g}, y {p0_rule['y']:.4g}, z {p0_rule['z']:.4g})"
        )
        if removed_rows > 0:
            # A trimmed file: the producer's P0 may have used a row whose
            # position or energy is now missing, so the rule cannot be
            # confirmed here - and cannot be called broken either.
            result.warn("p0_definition",
                        f"{message}; {removed_rows:,} row(s) were removed by the sanitiser, "
                        "among them possibly rows the producer's P0 was computed from, so the "
                        "first-layer rule cannot be confirmed on this file.")
        else:
            result.fail("p0_definition",
                        f"{message}; the per-shower frames are not anchored where the "
                        "documentation says.")
    else:
        result.passed("p0_definition")
    if lattice is not None:
        footprint = max(frame_mod.footprint_from_lattice(lattice))
        anchors = frame_checks.anchor_residual(con, event_physical, float(lattice.z.lo), footprint)
        result.values["anchor_residual"] = anchors
        if anchors["n_events"]:
            a, b = anchors["a"], anchors["b"]
            result.notice("anchor_residual", (
                f"The D-frame's two anchor definitions - the back-projected 3-D centroid and the "
                f"back-projected first-layer entry point P0 - sit a median {a['median_mm']:.0f} mm "
                f"(A) / {b['median_mm']:.0f} mm (B) apart at the front face over {anchors['n_events']:,} "
                f"events; {a['over_footprint']:,} / {b['over_footprint']:,} showers differ by more "
                f"than one {footprint:.1f} mm cell footprint."
            ))

    if schema is not None and schema.frames_rebuilt:
        report_frame_rebuild(result, rebuild_check)

    log.info(
        "Verification for %r: %s (%s)",
        name, "PASSED" if result.ok else "FAILED",
        ", ".join(f"{k}={v}" for k, v in sorted(result.checks.items())),
    )
    return result
