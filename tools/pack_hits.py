#!/usr/bin/env python3
"""pack_hits.py: package two-shower calorimeter hit CSVs (the 99-column `hits_all_models` layout) as sorted,
typed, compressed Parquet shards, ready for calosrv's ingest folder and for Hugging Face.

    python pack_hits.py convert --input 'run_*.csv' --out OUT_ROOT --dataset pion_hits_10x --work WORK_DIR \\
                                [--memory-gb 16] [--threads 8] [--bucket-events 4000] [--open-files 100] \\
                                [--shard-gb 10] [--event-offset-per-file N] [--all-columns]
    python pack_hits.py verify OUT_ROOT/pion_hits_10x [--full-order]

convert reads the data three times:
  0. Scan. DuckDB reads only `event_number` from every CSV file: rows and event range per file, and a refusal when an
     event number occurs in more than one file (distinct events would be merged; --event-offset-per-file N renumbers
     file k's events by k * N to keep them apart).
  1. Staging. DuckDB streams the CSV files with pinned column types, casts every float column except `energy` to
     float32 after normalising -0.0 to +0.0 (`x + 0.0`), turns NaN into NULL in the columns where an undefined value is
     legitimate, computes the derivability checks of the columns it will drop, and writes the rows into event-range
     buckets (Parquet, ZSTD 1) under WORK_DIR. One sweep over the CSVs writes at most --open-files buckets: beyond its
     open-file limit DuckDB 1.5.5 splits every bucket into many small files, so more buckets take more sweeps.
  2. Packing. pyarrow reads one bucket at a time in event order, verifies the checks, rebuilds the six per-shower frame
     columns (x/y/z_trans, x/y/z_local) from x, y, z, energy and the shower's angles in a DuckDB query and compares them
     with the stored columns (refusing above 0.01 mm), drops the six derivable columns, the six frame columns and the
     18 energy-weighted attention maps (unless --all-columns: then no frame check and all 99 columns are kept), sorts
     by (event_number, particle_origin, z, cellID), and appends to the current shard with the per-column encodings below at ZSTD level 9 and 1,048,576-row
     groups. A new shard starts once the current one exceeds --shard-gb (0 = one file); shards hold whole events.
  Each bucket is deleted once packed. The row counts of the three passes must agree. Then it writes
  OUT_ROOT/DATASET/_manifest.json (schema, sort key, rules, rows, events, event range and SHA-256 of every part, rows
  and events of every input) and deletes WORK_DIR.

verify re-reads a packaged dataset and checks schema, counts, event ranges, sort order, signed zeros, non-finite
values and checksums. It exits non-zero on any failure.

Tested with Python 3.11, duckdb 1.5.5, pyarrow 23.0.1, numpy 2.4.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

TOOL_VERSION = "1.3"
ROW_GROUP_ROWS = 1 << 20
STAGING_ROW_GROUP_ROWS = 1 << 14     # small staging row groups keep DuckDB's open bucket writers small in memory
SORT_KEY = ("event_number", "particle_origin", "z", "cellID")
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1
FRAME_TOLERANCE_MM = 0.01            # the tolerance of calosrv's own frame checks

# ------------------------------------------------------------------ schema --
MODELS, FRAMES = ("angle", "energy", "segmentation"), ("absolute", "local", "trans")
FIELDS = ("pred", "true", "gradcam", "gradcam_energy", "shapcam", "shapcam_energy")


def input_columns() -> list[str]:
    """The 99 input columns, in the CSV's order."""
    cols = ["event_number", "overlap", "cellID"]
    for suffix in ("", "_local", "_trans"):
        cols += [f"{a}{suffix}" for a in "xyz"]
    cols += ["energy", "particle_origin", "earliest_contribution_time_A", "earliest_contribution_time_B",
             "incoming_momentum_A", "incoming_momentum_B", "incoming_momentum_bin_A", "incoming_momentum_bin_B",
             "incoming_theta_A", "incoming_theta_B", "incoming_phi_A", "incoming_phi_B"]
    for suffix in ("", "_trans", "_local"):
        for shower in "AB":
            cols += [f"centroid_{shower}_{a}{suffix}" for a in "xyz"]
        cols.append(f"centroid_AB_distance{suffix}")
    for m in MODELS:
        for f in FRAMES:
            cols += [f"{m}_{f}_{k}" for k in FIELDS]
    return cols


INPUT = input_columns()
assert len(INPUT) == 99
INTEGER_IN = {"event_number": "BIGINT", "overlap": "INTEGER", "cellID": "BIGINT",
              "incoming_momentum_bin_A": "INTEGER", "incoming_momentum_bin_B": "INTEGER"}
TEXT_IN = {"particle_origin"}
FLOATS = [c for c in INPUT if c not in INTEGER_IN and c not in TEXT_IN]   # 93, energy included
#: Undefined (NULL) is legitimate only here: no shower-A centroid in events where shower A deposited nothing.
NULLABLE = {c for c in INPUT if c.startswith("centroid_A_") or c.startswith("centroid_AB_distance")}
#: Exactly derivable, so dropped: the local/trans truths repeat the absolute ones; the bins are floor(momentum).
DERIVED = {
    "angle_local_true": "angle_absolute_true", "angle_trans_true": "angle_absolute_true",
    "energy_local_true": "energy_absolute_true", "energy_trans_true": "energy_absolute_true",
    "incoming_momentum_bin_A": "floor(incoming_momentum_A)", "incoming_momentum_bin_B": "floor(incoming_momentum_B)",
}
#: Not carried, by the project's decision (2026-11-28): the networks' attention maps times their own voxel energy,
#: normalised to a peak of 1 per shower or event. The dashboard never reads them (it computes its energy-weighted channels
#: from the raw maps and the hit energy), and they cannot be rebuilt from the kept columns (voxel membership is not stored).
NOT_CARRIED = [c for c in INPUT if c.endswith("_gradcam_energy") or c.endswith("_shapcam_energy")]
assert len(NOT_CARRIED) == 18
NOT_CARRIED_REASON = ("project decision 2026-11-28: not read by the dashboard, which computes its energy-weighted "
                      "channels from the raw maps and the hit energy; not rebuildable from the kept columns")

#: Rebuilt by calosrv at ingest, so dropped (decision of the project lead, 2026-11-28): the per-shower translated and
#: local coordinates. pass 2 checks the rebuild against the stored columns, bucket by bucket (rebuild_sql below).
FRAME_COLUMNS = ("x_trans", "y_trans", "z_trans", "x_local", "y_local", "z_local")
REBUILD_RULE = ("P0 = energy-weighted (x, y) centroid of the shower's first populated layer, at that layer's z; 'A+B' rows "
                "count for both showers and sit at the origin; trans = (x, y, z) - P0 of the row's shower; "
                "local = R(theta, phi) applied to trans, calosrv's verify.py convention")


def rebuild_sql(relation: str, key: str = "rn") -> str:
    """SELECT key, x_trans ... z_local (REAL) for every row of ``relation``, which must expose ``key``, event_number,
    particle_origin, x, y, z, energy, incoming_theta_A/B and incoming_phi_A/B.

    P0 of a shower: the energy-weighted (x, y) centroid of its first populated layer (z0 = min z over its rows), at z0.
    Rows defining shower A: particle_origin <> 'B'; shower B: <> 'A' ('A+B' rows count for both), with a finite position
    and energy > 0. The centroid is taken as xr + sum(E (x - xr)) / sum(E) with xr = min x of that layer, so a layer whose
    hits share one x gives P0x = xr exactly. trans = (x - P0x, y - P0y, z - z0) for an 'A' row with P0 of A, a 'B' row with
    P0 of B; an 'A+B' row is the origin. local = R(theta, phi) trans with the row's own shower angles:
      xl = xt cos(th) cos(ph) + yt cos(th) sin(ph) - zt sin(th);  yl = -xt sin(ph) + yt cos(ph)
      zl = xt sin(th) cos(ph) + yt sin(th) sin(ph) + zt cos(th)
    Inputs are taken at the stored precision (positions, angles REAL; energy DOUBLE); arithmetic is DOUBLE; each result
    is normalised (+ 0.0) and stored as REAL.
    """
    real = lambda c: f"CAST(CAST({c} AS REAL) AS DOUBLE)"
    usable = "isfinite(x) AND isfinite(y) AND isfinite(z) AND energy IS NOT NULL AND isfinite(energy) AND energy > 0"
    return f"""
    WITH h AS (
        SELECT {key} AS k, event_number AS ev, particle_origin AS o, {real('x')} AS x, {real('y')} AS y, {real('z')} AS z,
               CAST(energy AS DOUBLE) AS e,
               {real('incoming_theta_A')} AS tha, {real('incoming_theta_B')} AS thb,
               {real('incoming_phi_A')} AS pha, {real('incoming_phi_B')} AS phb
        FROM {relation}
    ),
    s AS (
        SELECT ev, 'a' AS sh, x, y, z, e FROM h WHERE o <> 'B' AND {usable.replace('energy', 'e')}
        UNION ALL
        SELECT ev, 'b' AS sh, x, y, z, e FROM h WHERE o <> 'A' AND {usable.replace('energy', 'e')}
    ),
    lay AS (SELECT ev, sh, min(z) AS z0 FROM s GROUP BY ev, sh),
    ref AS (SELECT s.ev, s.sh, lay.z0, min(s.x) AS xr, min(s.y) AS yr
            FROM s JOIN lay USING (ev, sh) WHERE s.z = lay.z0 GROUP BY s.ev, s.sh, lay.z0),
    p0 AS (SELECT s.ev, s.sh, ref.z0 AS pz,
                  ref.xr + sum((s.x - ref.xr) * s.e) / sum(s.e) AS px,
                  ref.yr + sum((s.y - ref.yr) * s.e) / sum(s.e) AS py
           FROM s JOIN ref USING (ev, sh) WHERE s.z = ref.z0 GROUP BY s.ev, s.sh, ref.z0, ref.xr, ref.yr),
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


def frame_check_sql() -> str:
    """Per frame column: max |difference| (DOUBLE), rows whose float32 value differs, rows over the tolerance (a NULL on
    one side only counts as over). Reads the registered table `chk` (stored columns + key rn) against its rebuild."""
    aggs = []
    for c in FRAME_COLUMNS:
        d = f"(CAST(r.{c} AS DOUBLE) - CAST(c.{c} AS DOUBLE))"
        aggs += [f"max(abs({d}))", f"count(*) FILTER (WHERE r.{c} IS DISTINCT FROM c.{c})",
                 f"count(*) FILTER (WHERE (r.{c} IS NULL) <> (c.{c} IS NULL) OR "
                 f"coalesce(abs({d}) > {FRAME_TOLERANCE_MM}, false))"]
    return f"SELECT {', '.join(aggs)} FROM chk c JOIN ({rebuild_sql('chk', 'rn')}) r ON c.rn = r.rn"


ARROW_TYPE = {"event_number": pa.int32(), "overlap": pa.int16(), "cellID": pa.int64(),
              "incoming_momentum_bin_A": pa.uint8(), "incoming_momentum_bin_B": pa.uint8(),
              "particle_origin": pa.string(), "energy": pa.float64()}


def output_columns(all_columns: bool) -> list[str]:
    """69 columns by default; all 99 (schema v1, the layout today's dashboard reads) with --all-columns."""
    return [c for c in INPUT if all_columns or (c not in DERIVED and c not in NOT_CARRIED and c not in FRAME_COLUMNS)]


def output_schema(all_columns: bool) -> pa.Schema:
    return pa.schema([pa.field(c, ARROW_TYPE.get(c, pa.float32()), nullable=True) for c in output_columns(all_columns)])


#: Best Parquet encoding per column, measured on the sorted pion reference at ZSTD 9 (float32 columns, energy float64).
#: "dict" = dictionary, "plain" = PLAIN, "bss" = BYTE_STREAM_SPLIT (float columns only: DuckDB 1.5.5 cannot read it on
#: integer columns). Columns not listed get a dictionary.
ENCODING = {
    "x": "dict", "y": "plain", "z": "dict", "x_local": "bss", "y_local": "plain", "z_local": "bss",
    "x_trans": "plain", "y_trans": "plain", "z_trans": "dict", "energy": "bss",
    "earliest_contribution_time_A": "bss", "earliest_contribution_time_B": "bss",
    "event_number": "plain", "cellID": "plain", "overlap": "dict",
    "angle_local_gradcam": "dict", "angle_local_gradcam_energy": "dict", "angle_local_shapcam_energy": "dict",
    "angle_trans_gradcam_energy": "dict", "angle_trans_shapcam_energy": "dict",
    "energy_local_gradcam_energy": "dict", "energy_local_shapcam": "dict", "energy_local_shapcam_energy": "dict",
    "energy_trans_gradcam_energy": "dict", "energy_trans_shapcam": "dict", "energy_trans_shapcam_energy": "dict",
    "segmentation_local_gradcam": "dict", "segmentation_local_gradcam_energy": "dict",
    "segmentation_local_shapcam": "dict", "segmentation_local_shapcam_energy": "dict",
    "segmentation_trans_gradcam": "dict", "segmentation_trans_shapcam": "dict",
}
DEFAULT_PLAIN = {c for c in FLOATS if c not in ENCODING}   # every other float column: PLAIN
PARQUET_NAME = {"plain": "PLAIN", "bss": "BYTE_STREAM_SPLIT"}


def encoding_of(col: str) -> str:
    return ENCODING.get(col, "plain" if col in DEFAULT_PLAIN else "dict")


def writer_options(schema: pa.Schema) -> dict:
    dict_cols, colenc = [], {}
    for f in schema:
        enc = encoding_of(f.name)
        if enc == "dict":
            dict_cols.append(f.name)
        else:
            if enc == "bss" and not pa.types.is_floating(f.type):
                raise SystemExit(f"BYTE_STREAM_SPLIT on non-float column {f.name}: DuckDB cannot read it")
            colenc[f.name] = PARQUET_NAME[enc]
    return dict(compression="zstd", compression_level=9, use_dictionary=dict_cols, column_encoding=colenc,
                write_statistics=True, version="2.6")


# ----------------------------------------------------------------- helpers --
def q(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check_headers(files: list[Path]) -> None:
    for path in files:
        with path.open(newline="", encoding="utf-8", errors="replace") as handle:
            header = [h.strip() for h in next(csv.reader(handle), [])]
        if header != INPUT:
            missing = [c for c in INPUT if c not in header]
            extra = [c for c in header if c not in INPUT]
            raise SystemExit(f"{path}: header is not the 99-column hits_all_models layout in order "
                             f"(missing {missing[:5]}, unexpected {extra[:5]}, {len(header)} columns)")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(16 << 20):
            h.update(chunk)
    return h.hexdigest()


def csv_source(files: list[Path], with_filename: bool) -> str:
    """read_csv over every input with the 99 pinned column types (never the type sniffer)."""
    types = ", ".join(f"{q(c)}: {q(INTEGER_IN.get(c, 'VARCHAR' if c in TEXT_IN else 'DOUBLE'))}" for c in INPUT)
    paths = "[" + ", ".join(q(f) for f in files) + "]"
    return (f"read_csv({paths}, header = true, auto_detect = false, delim = ',', quote = '\"', nullstr = '', "
            f"columns = {{{types}}}{', filename = true' if with_filename else ''})")


def event_expr(files: list[Path], offset_per_file: int) -> str:
    """The output event number: the input's, plus k * offset_per_file for the k-th input file (k from 0)."""
    if not offset_per_file:
        return "event_number"
    paths = "[" + ", ".join(q(f) for f in files) + "]"
    return f"(event_number + (list_position({paths}, filename) - 1) * {int(offset_per_file)})"


# ----------------------------------------------------------------- convert --
def scan_events(con: duckdb.DuckDBPyConnection, files: list[Path], offset_per_file: int, bucket_events: int) -> dict:
    """Pass 0: rows, events and event range per input file; refuse missing and shared event numbers."""
    con.execute(f"CREATE TEMP TABLE ev AS SELECT filename, {event_expr(files, offset_per_file)} AS event, "
                f"count(*) AS n FROM {csv_source(files, True)} GROUP BY ALL")
    missing = con.execute("SELECT coalesce(sum(n), 0) FROM ev WHERE event IS NULL").fetchone()[0]
    if missing:
        raise SystemExit(f"{missing:,} row(s) have an empty event_number")
    n_shared = con.execute("SELECT count(*) FROM (SELECT event FROM ev GROUP BY event HAVING count(*) > 1)").fetchone()[0]
    if n_shared:
        examples = con.execute("SELECT event, list(filename ORDER BY filename) FROM ev GROUP BY event "
                               "HAVING count(*) > 1 ORDER BY event LIMIT 3").fetchall()
        shown = "; ".join(f"event {e} in {', '.join(Path(f).name for f in fs)}" for e, fs in examples)
        raise SystemExit(f"{n_shared:,} event number(s) occur in more than one input file ({shown}). Their rows would be "
                         "merged into one event. Renumber the events so that every file has its own numbers, or pass "
                         "--event-offset-per-file N with N above the largest event number of any file.")
    lo, hi = con.execute("SELECT min(event), max(event) FROM ev").fetchone()
    if lo < INT32_MIN or hi > INT32_MAX:
        raise SystemExit(f"event numbers {lo}..{hi} do not fit in int32; use a smaller --event-offset-per-file")
    per_file = {f: dict(rows=int(n), events=int(e), event_min=int(a), event_max=int(b)) for f, n, e, a, b in con.execute(
        "SELECT filename, sum(n), count(*), min(event), max(event) FROM ev GROUP BY filename").fetchall()}
    # DuckDB's integer division truncates toward zero; pass 1 computes the bucket with the same operator.
    buckets = [b for (b,) in con.execute(f"SELECT DISTINCT event // {int(bucket_events)} AS b FROM ev ORDER BY b").fetchall()]
    rows, events = con.execute("SELECT sum(n), count(DISTINCT event) FROM ev").fetchone()
    con.execute("DROP TABLE ev")
    return dict(rows=int(rows), events=int(events), event_min=int(lo), event_max=int(hi), buckets=buckets,
                per_file=per_file)


def pass1_sql(files: list[Path], bucket_events: int, offset_per_file: int) -> str:
    event = event_expr(files, offset_per_file)
    sel = [f"CAST({event} AS INTEGER) AS event_number", "CAST(overlap AS SMALLINT) AS overlap",
           "CAST(cellID AS BIGINT) AS cellID", "particle_origin",
           "CAST(incoming_momentum_bin_A AS UTINYINT) AS incoming_momentum_bin_A",
           "CAST(incoming_momentum_bin_B AS UTINYINT) AS incoming_momentum_bin_B"]
    for c in FLOATS:
        target = "DOUBLE" if c == "energy" else "FLOAT"
        value = f"CAST({ident(c)} + 0.0 AS {target})"          # -0.0 + 0.0 = +0.0 (IEEE 754)
        if c in NULLABLE:
            value = f"CASE WHEN isnan({ident(c)}) THEN NULL ELSE {value} END"
        sel.append(f"{value} AS {ident(c)}")
    # Derivability, judged at the stored (float32) precision, so the drop is exact for what is kept.
    sel += [
        "(incoming_momentum_bin_A IS NOT DISTINCT FROM CAST(floor(CAST(incoming_momentum_A AS FLOAT)) AS INTEGER)) AS _ok_bin_a",
        "(incoming_momentum_bin_B IS NOT DISTINCT FROM CAST(floor(CAST(incoming_momentum_B AS FLOAT)) AS INTEGER)) AS _ok_bin_b",
        " AND ".join(f"(CAST({ident(c)} AS FLOAT) IS NOT DISTINCT FROM CAST({ident(src)} AS FLOAT))"
                     for c, src in DERIVED.items() if not src.startswith("floor")) + " AS _ok_truth",
        f"CAST({event} // {int(bucket_events)} AS INTEGER) AS _bucket",
    ]
    return f"SELECT {', '.join(sel)} FROM {csv_source(files, bool(offset_per_file))}"


def convert(a: argparse.Namespace) -> int:
    files = sorted({Path(p).resolve() for pattern in a.input for p in glob.glob(pattern)})
    if not files:
        raise SystemExit(f"no input files match {a.input}")
    check_headers(files)
    out = Path(a.out).resolve() / a.dataset
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} exists and is not empty")
    created = not out.exists()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work).resolve() / f"{a.dataset}.work"
    shutil.rmtree(work, ignore_errors=True)
    (work / "duckdb_tmp").mkdir(parents=True)
    try:
        return _convert(a, files, out, work)
    except BaseException:              # a refusal or an error leaves neither staging nor a partial dataset behind
        shutil.rmtree(work, ignore_errors=True)
        if created:
            shutil.rmtree(out, ignore_errors=True)
        else:                          # the folder was empty when we started: remove only what we wrote
            for child in out.iterdir():
                child.unlink()
        raise


def _convert(a: argparse.Namespace, files: list[Path], out: Path, work: Path) -> int:
    t0 = time.time()
    con = duckdb.connect()
    con.execute(f"SET memory_limit = '{int(a.memory_gb)}GB'")
    con.execute(f"SET threads = {int(a.threads)}")
    con.execute(f"SET temp_directory = {q(work / 'duckdb_tmp')}")
    con.execute("SET preserve_insertion_order = false")
    con.execute(f"SET partitioned_write_max_open_files = {int(a.open_files)}")

    log(f"pass 0: scanning event numbers in {len(files)} CSV file(s), {sum(f.stat().st_size for f in files) / 1e9:.2f} GB")
    scan = scan_events(con, files, a.event_offset_per_file, a.bucket_events)
    buckets = scan["buckets"]
    sweeps = [buckets[i:i + a.open_files] for i in range(0, len(buckets), a.open_files)]
    log(f"pass 0 done at {time.time() - t0:.0f} s: {scan['rows']:,} rows, {scan['events']:,} events "
        f"({scan['event_min']}..{scan['event_max']}), {len(buckets)} bucket(s) in {len(sweeps)} sweep(s)")

    base = pass1_sql(files, a.bucket_events, a.event_offset_per_file)
    staged = 0
    for k, group in enumerate(sweeps):
        sql = base if len(sweeps) == 1 else f"SELECT * FROM ({base}) WHERE _bucket BETWEEN {group[0]} AND {group[-1]}"
        staged += con.execute(f"COPY ({sql}) TO {q(work / f'sweep_{k:03d}')} (FORMAT parquet, PARTITION_BY (_bucket), "
                              f"COMPRESSION zstd, COMPRESSION_LEVEL 1, ROW_GROUP_SIZE {STAGING_ROW_GROUP_ROWS})").fetchone()[0]
        log(f"pass 1 sweep {k + 1}/{len(sweeps)} done at {time.time() - t0:.0f} s")
    con.close()
    if staged != scan["rows"]:
        raise SystemExit(f"pass 1 staged {staged:,} rows, pass 0 counted {scan['rows']:,}")
    bucket_dirs = sorted((int(d.name.split("=", 1)[1]), d) for s in work.glob("sweep_*") for d in s.iterdir()
                         if d.name.startswith("_bucket="))
    split = sum(1 for _, d in bucket_dirs if len(list(d.glob("*.parquet"))) > 1)
    if split:
        log(f"note: {split} bucket(s) were written as several files (DuckDB's open-file limit); correct, but slower")

    schema = output_schema(a.all_columns)
    options = writer_options(schema)
    limit = int(a.shard_gb * 1e9) if a.shard_gb > 0 else None
    parts, writer, current, rows_in_part, ev_lo, ev_hi = [], None, None, 0, None, None
    total_rows = 0
    events: set[int] = set()
    carry: pa.Table | None = None      # rows short of a full row group, written with the next bucket
    check_con = None
    check = {c: {"max_abs_mm": 0.0, "float32_differs": 0, "rows_over_tolerance": 0} for c in FRAME_COLUMNS}
    if not a.all_columns:
        check_con = duckdb.connect()
        check_con.execute("SET memory_limit = '4GB'")
        check_con.execute(f"SET threads = {int(a.threads)}")
        check_con.execute(f"SET temp_directory = {q(work / 'duckdb_tmp')}")
        check_con.execute("SET preserve_insertion_order = false")
        check_sql = frame_check_sql()
        check_inputs = ["event_number", "particle_origin", "x", "y", "z", "energy", "incoming_theta_A", "incoming_theta_B",
                        "incoming_phi_A", "incoming_phi_B", *FRAME_COLUMNS]

    def close_part() -> None:
        nonlocal writer, current, rows_in_part, ev_lo, ev_hi, carry
        if writer is None:
            return
        if carry is not None and carry.num_rows:
            writer.write_table(carry, row_group_size=ROW_GROUP_ROWS)
        carry = None
        writer.close()
        parts.append({"file": current.name, "rows": rows_in_part, "event_min": ev_lo, "event_max": ev_hi,
                      "bytes": current.stat().st_size})
        log(f"  wrote {current.name}: {rows_in_part:,} rows, events {ev_lo}-{ev_hi}, {current.stat().st_size / 1e9:.3f} GB")
        writer, current, rows_in_part, ev_lo, ev_hi = None, None, 0, None, None

    for _, bucket_dir in bucket_dirs:
        tbl = pq.read_table(bucket_dir)
        if not a.all_columns:
            bad = {k: int(pc.sum(pc.invert(tbl[k])).as_py() or 0) for k in ("_ok_bin_a", "_ok_bin_b", "_ok_truth")}
            if any(bad.values()):
                raise SystemExit(f"{bucket_dir.name}: derivable columns differ from their rule in {bad} row(s); they are "
                                 "not exactly derivable here. Re-run with --all-columns (99 columns).")
        if check_con is not None:
            chk = tbl.select(check_inputs).append_column("rn", pa.array(np.arange(tbl.num_rows, dtype=np.int64)))
            check_con.register("chk", chk)
            r = check_con.execute(check_sql).fetchone()
            check_con.unregister("chk")
            del chk
            for i, c in enumerate(FRAME_COLUMNS):
                m, differs, over = r[3 * i:3 * i + 3]
                check[c]["max_abs_mm"] = max(check[c]["max_abs_mm"], float(m or 0.0))
                check[c]["float32_differs"] += int(differs)
                check[c]["rows_over_tolerance"] += int(over)
            over_rows = {c: v["rows_over_tolerance"] for c, v in check.items() if v["rows_over_tolerance"]}
            if over_rows:
                worst = {c: check[c]["max_abs_mm"] for c in over_rows}
                raise SystemExit(f"{bucket_dir.name}: the rebuilt frame columns differ from the stored ones by more than "
                                 f"{FRAME_TOLERANCE_MM} mm in {over_rows} row(s) (max |difference| in mm so far: {worst}); "
                                 "calosrv could not rebuild them from the kept columns. Re-run with --all-columns "
                                 "(99 columns).")
        tbl = tbl.select(schema.names)
        tbl = tbl.sort_by([(c, "ascending") for c in SORT_KEY])
        tbl = tbl.cast(schema)
        if writer is None:
            current = out / f"part-{len(parts):05d}.parquet"
            writer = pq.ParquetWriter(current.as_posix(), schema, **options)
        ev = tbl["event_number"]
        # Whole row groups only; the remainder waits for the next bucket (or the part's end), so every row group but
        # the last of a part holds ROW_GROUP_ROWS rows. Buckets hold whole events, so parts always end on an event.
        block = pa.concat_tables([carry, tbl]) if carry is not None and carry.num_rows else tbl
        full = (block.num_rows // ROW_GROUP_ROWS) * ROW_GROUP_ROWS
        if full:
            writer.write_table(block.slice(0, full), row_group_size=ROW_GROUP_ROWS)
        carry = block.slice(full)
        lo, hi = pc.min(ev).as_py(), pc.max(ev).as_py()
        ev_lo = lo if ev_lo is None else min(ev_lo, lo)
        ev_hi = hi if ev_hi is None else max(ev_hi, hi)
        events.update(np.unique(ev.to_numpy()).tolist())
        rows_in_part += tbl.num_rows
        total_rows += tbl.num_rows
        del tbl, block
        shutil.rmtree(bucket_dir)      # staging shrinks as the output grows, so the peak disk use stays near staging
        if limit is not None and current.stat().st_size >= limit:
            close_part()
    close_part()
    if check_con is not None:
        check_con.close()
    shutil.rmtree(work, ignore_errors=True)
    if total_rows != scan["rows"] or len(events) != scan["events"]:
        raise SystemExit(f"pass 2 wrote {total_rows:,} rows / {len(events):,} events, "
                         f"pass 0 counted {scan['rows']:,} / {scan['events']:,}")

    log("checksums ...")
    for p in parts:
        p["sha256"] = sha256(out / p["file"])
    manifest = {
        "schema": "hits_all_models", "schema_version": 1 if a.all_columns else 2,
        "columns": [{"name": f.name, "type": str(f.type), "encoding": encoding_of(f.name)} for f in schema],
        "dropped_derivable": {} if a.all_columns else {c: f"= {src}" for c, src in DERIVED.items()},
        "rebuilt_at_ingest": [] if a.all_columns else list(FRAME_COLUMNS),
        "rebuild_rule": REBUILD_RULE,
        "rebuild_check": {} if a.all_columns else {"tolerance_mm": FRAME_TOLERANCE_MM, "columns": check},
        "not_carried": [] if a.all_columns else NOT_CARRIED,
        "not_carried_reason": "" if a.all_columns else NOT_CARRIED_REASON,
        "derivation_rules_checked_at": "float32 precision of the stored columns; 0 exceptions",
        "sort_key": list(SORT_KEY), "zero_sign": "-0.0 normalised to +0.0 in every float column",
        "nan_as_null": sorted(NULLABLE), "compression": "zstd level 9", "row_group_rows": ROW_GROUP_ROWS,
        "rows": total_rows, "events": len(events), "parts": parts,
        "rows_checked": "CSV rows (pass 0) = staged rows (pass 1) = written rows (pass 2)",
        "event_offset_per_file": int(a.event_offset_per_file),
        "inputs": [{"file": f.name, "bytes": f.stat().st_size, **scan["per_file"][str(f)],
                    "event_offset": i * int(a.event_offset_per_file)} for i, f in enumerate(files)],
        "staging": {"bucket_events": int(a.bucket_events), "buckets": len(buckets), "sweeps": len(sweeps)},
        "tool": {"name": "pack_hits.py", "version": TOOL_VERSION, "duckdb": duckdb.__version__,
                 "pyarrow": pa.__version__, "python": sys.version.split()[0]},
        "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=1))
    size = sum(p["bytes"] for p in parts)
    log(f"done in {time.time() - t0:.0f} s: {total_rows:,} rows, {len(events):,} events, {len(parts)} part(s), "
        f"{size / 1e9:.3f} GB ({size / max(total_rows, 1):.2f} B/hit)")
    return 0


# ------------------------------------------------------------------ verify --
def verify(a: argparse.Namespace) -> int:
    root = Path(a.dataset_dir).resolve()
    man = json.loads((root / "_manifest.json").read_text())
    want = output_schema(man["schema_version"] == 1)
    failures: list[str] = []

    def fail(msg: str) -> None:
        failures.append(msg)
        log(f"FAIL {msg}")

    rows, prev_hi = 0, None
    for p in man["parts"]:
        path = root / p["file"]
        meta = pq.ParquetFile(path)
        got = meta.schema_arrow
        if [(f.name, f.type) for f in got] != [(f.name, f.type) for f in want]:
            fail(f"{p['file']}: schema differs from the expected {len(want)} columns")
        if meta.metadata.num_rows != p["rows"]:
            fail(f"{p['file']}: {meta.metadata.num_rows} rows, manifest says {p['rows']}")
        rows += meta.metadata.num_rows
        ev_idx = got.get_field_index("event_number")
        for g in range(meta.metadata.num_row_groups):
            st = meta.metadata.row_group(g).column(ev_idx).statistics
            if prev_hi is not None and st.min < prev_hi:
                fail(f"{p['file']} row group {g}: event_number {st.min} < previous maximum {prev_hi}")
            prev_hi = st.max
        groups = range(meta.metadata.num_row_groups) if a.full_order else sorted({0, meta.metadata.num_row_groups - 1})
        for g in groups:
            t = meta.read_row_group(g, columns=list(SORT_KEY))
            keys = [t[c].to_numpy(zero_copy_only=False) for c in SORT_KEY]
            order = np.lexsort(keys[::-1])
            if not np.array_equal(order, np.arange(len(order))):
                fail(f"{p['file']} row group {g}: rows are not sorted by {SORT_KEY}")
        if sha256(path) != p["sha256"]:
            fail(f"{p['file']}: SHA-256 differs from the manifest")
    if rows != man["rows"]:
        fail(f"{rows} rows in the parts, manifest says {man['rows']}")
    if "inputs" in man and all("rows" in i for i in man["inputs"]) and sum(i["rows"] for i in man["inputs"]) != man["rows"]:
        fail(f"the inputs hold {sum(i['rows'] for i in man['inputs'])} rows, the parts {man['rows']}")

    con = duckdb.connect()
    rel = "read_parquet([" + ", ".join(q(root / p["file"]) for p in man["parts"]) + "])"
    floats = [f.name for f in want if pa.types.is_floating(f.type)]
    aggs = ["count(*)", "count(DISTINCT event_number)",
            "count(*) FILTER (WHERE particle_origin NOT IN ('A', 'B', 'A+B') OR particle_origin IS NULL)"]
    aggs += [f"count(*) FILTER (WHERE {ident(c)} = 0 AND signbit({ident(c)}))" for c in floats]
    aggs += [f"count(*) FILTER (WHERE NOT isfinite({ident(c)}))" for c in floats]
    aggs += [f"count(*) FILTER (WHERE {ident(c)} IS NULL)" for c in floats if c not in NULLABLE]
    r = con.execute(f"SELECT {', '.join(aggs)} FROM {rel}").fetchone()
    n, n_ev, bad_origin = r[0], r[1], r[2]
    k = len(floats)
    negzero = {c: v for c, v in zip(floats, r[3:3 + k]) if v}
    nonfinite = {c: v for c, v in zip(floats, r[3 + k:3 + 2 * k]) if v}
    nulls = {c: v for c, v in zip([c for c in floats if c not in NULLABLE], r[3 + 2 * k:]) if v}
    if n != man["rows"] or n_ev != man["events"]:
        fail(f"scan: {n} rows / {n_ev} events, manifest says {man['rows']} / {man['events']}")
    if bad_origin:
        fail(f"{bad_origin} rows with particle_origin outside A, B, A+B")
    if negzero:
        fail(f"negative zeros left: {negzero}")
    if nonfinite:
        fail(f"non-finite values: {nonfinite}")
    if nulls:
        fail(f"NULL in columns that must be defined: {nulls}")
    log(f"verified {len(man['parts'])} part(s), {n:,} rows, {n_ev:,} events: "
        f"{'OK' if not failures else str(len(failures)) + ' failure(s)'}")
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert", help="CSV -> sorted, typed Parquet shards")
    c.add_argument("--input", nargs="+", required=True, help="CSV paths or glob patterns (quote the globs)")
    c.add_argument("--out", required=True, help="output root; the dataset is written to OUT/DATASET/")
    c.add_argument("--dataset", required=True, help="dataset folder name, e.g. pion_hits_10x")
    c.add_argument("--work", required=True, help="scratch folder for the staged buckets (about 0.32 x the CSV size)")
    c.add_argument("--memory-gb", type=int, default=16, help="DuckDB memory limit for passes 0 and 1")
    c.add_argument("--threads", type=int, default=8)
    c.add_argument("--bucket-events", type=int, default=4000,
                   help="events per bucket; pass-2 memory grows with the hits per bucket")
    c.add_argument("--open-files", type=int, default=100,
                   help="buckets written per sweep over the CSVs (DuckDB's default open-file limit); "
                        "more buckets take more sweeps, each re-reading the CSVs")
    c.add_argument("--shard-gb", type=float, default=10.0, help="start a new part above this size; 0 = one file")
    c.add_argument("--event-offset-per-file", type=int, default=0,
                   help="add k * N to the event numbers of the k-th input file (sorted by path), to separate files "
                        "whose event numbers repeat; 0 = keep the numbers")
    c.add_argument("--all-columns", action="store_true",
                   help="write all 99 input columns (schema v1, the layout today's dashboard reads) instead of the "
                        "69-column layout")
    v = sub.add_parser("verify", help="check a packaged dataset")
    v.add_argument("dataset_dir")
    v.add_argument("--full-order", action="store_true", help="check the sort order in every row group")
    a = ap.parse_args()
    if a.cmd == "convert" and (a.open_files < 1 or a.bucket_events < 1 or a.event_offset_per_file < 0):
        ap.error("--open-files and --bucket-events must be positive, --event-offset-per-file not negative")
    return convert(a) if a.cmd == "convert" else verify(a)


if __name__ == "__main__":
    raise SystemExit(main())
