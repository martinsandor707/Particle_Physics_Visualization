# /// script
# dependencies = ["duckdb==1.5.5", "numpy", "pyarrow"]
# ///
"""Slide 11's dashboard sample: a seeded subset of the v3 pairs per separation class, in calosrv's v2 hit layout.

Runs on the data server, beside the v3 tables, streaming, so a table of ~800 M rows is never held in memory. The rows
are read by DuckDB and numpy only; pyarrow reads nothing but a single file's footer (below).

    python figures/ai4eic_2026/ai4eic/sample.py --table …/v3_proton_60 --out proton_sample.parquet \\
        [--n-per-class 2000] [--seed 42] [--class far:900:1100 --class close:0:80]

**Input.** One v3 dataset folder (the 60-layer table). Its parts are exactly the manifest's ``parts[].file``, in
manifest order; the folder is never globbed. Or the table's single Parquet file, ``v3_<species>_<readout>.parquet``
(the parts joined, no manifest), whose footer stands in for the manifest (``source.read_single_file``). The
manifest's ``schema`` and ``columns`` must be the v3 layout (``schema.COLUMNS``, with ``schema.arrow_type`` types),
and so must the parts' own Parquet types.

**Classes.** Half-open bins [lo, hi) of D = ``centroid_AB_distance`` (mm, the absolute-frame 3-D centroid distance,
the dashboard's D), which is constant within an event. Pass 1 reads only ``event_number`` and
``centroid_AB_distance`` and groups by event in DuckDB; an event whose D varies, or is missing on some of its rows
only, is a violation, and any violation refuses the table. An event with no D on any row (no shower A) belongs to no
class. The classes must not overlap, so a D range on the dashboard selects exactly one class of the sample.

**Selection rule** (deterministic). For each class on its own: its eligible event numbers sorted ascending,
``numpy.random.default_rng(seed).choice(n_available, size=min(n_per_class, n_available), replace=False)`` picks
positions in that list (a fresh generator per class, so a class's pick does not depend on the other classes), and
the picked events are sorted ascending.

**Output.** One Parquet file (ZSTD) holding every row of the picked events, in the table's sort order, written by
DuckDB ``COPY`` in calosrv's ``hits_all_models`` v2 layout: exactly ``calosrv.db.ddl.HIT_COLUMNS_V2``'s 69 columns in its order and types
(INTEGER event_number, SMALLINT overlap, BIGINT cellID, DOUBLE energy, VARCHAR particle_origin, FLOAT the rest).
v3 dropped the two ``earliest_contribution_time_A/B`` columns; they are written as 0.0, since only calosrv's input
schema names them and no query reads them. It is written to ``<out>.partial`` first, read back and checked, and
renamed to ``<out>`` only if every check passes; otherwise the partial file is deleted and :class:`SampleRefused`
names every failed check with its count.

**Pre-flight checks** mirror what calosrv's ingest refuses (``ingest/parquet_spec.py``, ``ingest/verify.py``,
``ingest/derive_events.py``, ``ingest/lattice_fit.py``, ``db/ddl.py`` ``DERIVED_ON_READ``). Where calosrv judges a
contract only on the rows its sanitiser keeps (finite x, y, z; finite energy > 0; origin A, B or 'A+B'), so do
these, and the number of rows it would drop is reported:

- the file's columns, order and types are calosrv's v2 layout (an exact name-set match is how calosrv detects it);
- the source's integer columns are integers (a float event number would be rounded silently by a cast);
- ``incoming_momentum_A/B`` in [0, 256) GeV and never NaN or NULL, on every row (calosrv casts ⌊p⌋ to UTINYINT);
- ``particle_origin`` is 'A' or 'B' on every row (v3 has no 'A+B' rows; calosrv would accept them);
- ``centroid_AB_distance`` and the A and B absolute centroids finite on every row, and every event has kept rows of
  both showers (calosrv fails an event whose D is set while it has no shower-A row, or has no B centroid);
- the angle and energy network outputs (pred and true, every frame held) constant within each shower;
- every network column finite on the kept rows;
- ``incoming_theta/phi_A/B`` finite (calosrv rebuilds the per-shower frames from them);
- z on the layer grid z = Z_FIRST + k · pitch, k in [0, 60), within calosrv's ``LAYER_TOLERANCE_MM``; at most
  ``MAX_AXIS_CELLS`` distinct x, y and z values; a positive total energy;
- ``energy_absolute_true`` = the own shower's p within ``MOMENTUM_TOLERANCE_GEV`` and ``angle_absolute_true`` = its θ
  within ``THETA_TOLERANCE_RAD`` (calosrv's ``truth_consistency``, the read view's local/trans truths equal these).

calosrv's warnings that do not refuse an ingest (Grad-CAM, Shap-CAM and voxel fractions outside their range; more
than 5% of rows sanitised away) are reported as warnings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import duckdb
import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai4eic import schema, source  # noqa: E402  (also puts the repository root, and calosrv, on sys.path)
from calosrv.db.ddl import HIT_COLUMNS_V2  # noqa: E402
from calosrv.ingest.lattice_fit import MAX_AXIS_CELLS  # noqa: E402
from calosrv.ingest.verify import (  # noqa: E402
    LAYER_TOLERANCE_MM,
    MOMENTUM_TOLERANCE_GEV,
    THETA_TOLERANCE_RAD,
)

#: The selection rule, as the summary records it.
SELECTION_RULE = ("per class: its eligible event numbers sorted ascending; numpy.random.default_rng(seed).choice("
                  "n_available, size=min(n_per_class, n_available), replace=False) picks positions in that list "
                  "(a fresh generator per class); the picked events sorted ascending")

#: Half-open [lo, hi) bins of D = centroid_AB_distance in mm.
DEFAULT_CLASSES: dict[str, tuple[float, float]] = {"far": (900.0, 1100.0), "close": (0.0, 80.0)}

D_COLUMN = "centroid_AB_distance"

#: calosrv's v2 SQL types as DuckDB's DESCRIBE prints them.
_DESCRIBED = {"INTEGER": "INTEGER", "SMALLINT": "SMALLINT", "BIGINT": "BIGINT", "REAL": "FLOAT",
              "DOUBLE": "DOUBLE", "VARCHAR": "VARCHAR"}
#: The v3 Arrow type names (``schema.arrow_type``) as DuckDB's DESCRIBE prints them.
_ARROW_DESCRIBED = {"int32": "INTEGER", "int16": "SMALLINT", "int64": "BIGINT", "string": "VARCHAR",
                    "double": "DOUBLE", "float": "FLOAT"}

#: The rows calosrv's sanitiser keeps (``derive_proj.keep_predicate``; the per-shower frame coordinates it also
#: requires are rebuilt from x, y, z, the energy and the shower's angles, which the checks require finite).
KEEP = ("isfinite(x) AND isfinite(y) AND isfinite(z) AND energy IS NOT NULL AND isfinite(energy) "
        "AND energy > 0 AND particle_origin IN ('A', 'B', 'A+B')")

#: The network columns calosrv requires constant within a shower (``derive_events`` ``chk_pt_spread``) that the v2
#: layout holds (the local and trans truths are derived on read from the absolute ones).
PER_SHOWER = tuple(f"{m}_{f}_{k}" for m in ("angle", "energy") for f in schema.FRAMES for k in ("pred", "true")
                   if f"{m}_{f}_{k}" in dict(HIT_COLUMNS_V2))


class SampleRefused(RuntimeError):
    """A pre-flight check failed; nothing was written. ``summary`` holds every check with its count."""

    def __init__(self, summary: dict):
        self.summary = summary
        failed = [f"{k} ({v['count']:,}): {v['detail']}" for k, v in summary["checks"].items() if not v["ok"]]
        super().__init__("sample refused, nothing written: " + "; ".join(failed))


def q(name: str) -> str:
    """A quoted SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def _lit(path: Path | str) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def _scan(paths) -> str:
    return f"read_parquet([{', '.join(_lit(p) for p in paths)}], hive_partitioning = false)"


# ------------------------------------------------------------------------------------------------ manifest --

def read_manifest(table_dir: Path) -> tuple[dict, list[Path]]:
    """The manifest and its parts' paths, in manifest order. Raises ``ValueError`` on a layout that is not v3.

    ``table_dir`` may also be a table's single Parquet file, ``v3_<species>_<readout>.parquet`` (the parts joined, no
    manifest): its footer stands in for the manifest (``source.read_single_file``).
    """
    table_dir = Path(table_dir)
    if table_dir.is_file():
        return _single_file_manifest(table_dir)
    man_path = table_dir / schema.MANIFEST_NAME
    if not man_path.is_file():
        raise ValueError(f"{table_dir} has no {schema.MANIFEST_NAME}")
    man = json.loads(man_path.read_text())
    if man.get("schema") != schema.SCHEMA_NAME:
        raise ValueError(f"{man_path}: schema is {man.get('schema')!r}, expected {schema.SCHEMA_NAME!r}")
    cols = man.get("columns") or []
    names = [c.get("name") if isinstance(c, dict) else c for c in cols]
    if tuple(names) != schema.COLUMNS:
        missing = sorted(set(schema.COLUMNS) - set(names))
        extra = sorted(set(names) - set(schema.COLUMNS))
        raise ValueError(f"{man_path}: columns are not the v3 layout (missing {missing}, extra {extra}, "
                         f"or another order)")
    wrong = [f"{c['name']} {c.get('type')}" for c in cols
             if isinstance(c, dict) and c.get("type") is not None and c["type"] != schema.arrow_type(c["name"])]
    if wrong:
        raise ValueError(f"{man_path}: column types differ from the v3 layout: {', '.join(wrong)}")
    parts = man.get("parts") or []
    if not parts:
        raise ValueError(f"{man_path} lists no parts")
    paths = []
    for p in parts:
        name = str(p.get("file", ""))
        if not name or Path(name).name != name or name.startswith("."):
            raise ValueError(f"{man_path}: part file name {name!r} is not a plain file name")
        path = table_dir / name
        if not path.is_file():
            raise ValueError(f"{man_path} lists {name}, which is not in {table_dir}")
        paths.append(path)
    return man, paths


def _single_file_manifest(path: Path) -> tuple[dict, list[Path]]:
    from ai4eic import source

    stem = path.name[: -len(".parquet")] if path.name.endswith(".parquet") else path.stem
    words = stem.split("_")
    if len(words) != 3 or words[0] != "v3" or words[1] not in schema.SPECIES or words[2] not in schema.READOUTS:
        raise ValueError(f"{path.name}: not a v3 table's file name (v3_<species>_<readout>.parquet)")
    try:
        t = source.read_single_file(path, words[1], words[2])
    except source.SourceError as exc:
        raise ValueError(str(exc)) from None
    man = dict(t.manifest)
    man["parts"] = [{"file": p.file, "rows": p.rows, "event_min": p.event_min, "event_max": p.event_max}
                    for p in t.parts]
    return man, [path]


def _check_classes(classes: dict[str, tuple[float, float]]) -> dict[str, tuple[float, float]]:
    out = {}
    for name, (lo, hi) in classes.items():
        lo, hi = float(lo), float(hi)
        if not (np.isfinite(lo) and np.isfinite(hi) and 0 <= lo < hi):
            raise ValueError(f"class {name!r}: need 0 <= lo < hi, got [{lo}, {hi})")
        out[name] = (lo, hi)
    spans = sorted(out.values())
    for (lo1, hi1), (lo2, hi2) in zip(spans, spans[1:]):
        if lo2 < hi1:
            raise ValueError(f"classes overlap: [{lo1}, {hi1}) and [{lo2}, {hi2})")
    return out


def select_events(candidates: np.ndarray, n_per_class: int, seed: int) -> np.ndarray:
    """The selection rule: sorted candidates, a seeded uniform subset of min(n, available), sorted (int64)."""
    ids = np.sort(np.asarray(candidates, dtype=np.int64))
    k = min(int(n_per_class), ids.size)
    if k == 0:
        return ids[:0]
    pos = np.random.default_rng(seed).choice(ids.size, size=k, replace=False)
    return np.sort(ids[pos])


# ------------------------------------------------------------------------------------------------- checks --

def _check(checks: dict, key: str, count, detail: str) -> None:
    count = int(count or 0)
    checks[key] = {"ok": count == 0, "count": count, "detail": detail}


def _source_types(con, paths) -> list[str]:
    """Columns of the parts whose Parquet type is not the v3 layout's."""
    found = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM {_scan(paths)}").fetchall()}
    return [f"{c} is {found.get(c, 'absent')}, expected {_ARROW_DESCRIBED[schema.arrow_type(c)]}"
            for c in schema.COLUMNS if found.get(c) != _ARROW_DESCRIBED[schema.arrow_type(c)]]


def _layout(con, path: Path) -> list[str]:
    """Differences between the written file's columns and calosrv's v2 layout (names, order, types)."""
    found = con.execute(f"DESCRIBE SELECT * FROM read_parquet({_lit(path)})").fetchall()
    want = [(n, _DESCRIBED[t]) for n, t in HIT_COLUMNS_V2]
    got = [(r[0], r[1]) for r in found]
    if got == want:
        return []
    diffs = [f"{g} != {w}" for g, w in zip(got, want) if g != w]
    if len(got) != len(want):
        diffs.append(f"{len(got)} columns, expected {len(want)}")
    return diffs


def preflight(con, path: Path, n_layers: int = schema.N_LAYERS) -> tuple[dict, list[str], dict]:
    """Every check on the written (partial) file: ``(checks, warnings, values)``."""
    src = f"read_parquet({_lit(path)})"
    checks: dict = {}
    warnings: list[str] = []

    diffs = _layout(con, path)
    _check(checks, "v2_layout", len(diffs), "columns, order and types are calosrv's HIT_COLUMNS_V2"
           + (": " + "; ".join(diffs[:8]) if diffs else ""))

    own_p = "CASE WHEN particle_origin = 'A' THEN incoming_momentum_A ELSE incoming_momentum_B END"
    own_t = "CASE WHEN particle_origin = 'A' THEN incoming_theta_A ELSE incoming_theta_B END"
    finite_net = [c for c, _ in HIT_COLUMNS_V2
                  if any(c.startswith(f"{m}_") for m in schema.MODELS)]
    pitch, z0 = schema.LAYER_PITCH_MM, schema.Z_FIRST_MM
    agg = {
        "rows": "count(*)",
        "kept": f"count(*) FILTER (WHERE {KEEP})",
        "energy_kept": f"sum(energy) FILTER (WHERE {KEEP})",
        **{f"p_{s}": f"count(*) FILTER (WHERE NOT coalesce(incoming_momentum_{s} >= 0 "
                      f"AND incoming_momentum_{s} < 256, false))" for s in "AB"},
        "origin": "count(*) FILTER (WHERE particle_origin IS NULL OR particle_origin NOT IN ('A', 'B'))",
        "centroids": "count(*) FILTER (WHERE NOT (" + " AND ".join(
            f"coalesce(isfinite({q(c)}), false)" for c in
            [D_COLUMN] + [f"centroid_{s}_{a}" for s in "AB" for a in "xyz"]) + "))",
        "angles": "count(*) FILTER (WHERE NOT (" + " AND ".join(
            f"coalesce(isfinite(incoming_{k}_{s}), false)" for k in ("theta", "phi") for s in "AB") + "))",
        "z_grid": (f"count(*) FILTER (WHERE isfinite(z) AND NOT ("
                   f"abs(z - ({z0!r} + round((z - {z0!r}) / {pitch!r}) * {pitch!r})) <= {LAYER_TOLERANCE_MM!r} "
                   f"AND round((z - {z0!r}) / {pitch!r}) BETWEEN 0 AND {n_layers - 1}))"),
        "nx": "count(DISTINCT x)", "ny": "count(DISTINCT y)", "nz": "count(DISTINCT z)",
        "net_nonfinite": f"count(*) FILTER (WHERE {KEEP} AND NOT (" + " AND ".join(
            f"coalesce(isfinite({q(c)}), false)" for c in finite_net) + "))",
        "truth_p": (f"count(*) FILTER (WHERE {KEEP} AND particle_origin <> 'A+B' AND NOT "
                    f"(abs(energy_absolute_true - {own_p}) <= {MOMENTUM_TOLERANCE_GEV!r}))"),
        "truth_t": (f"count(*) FILTER (WHERE {KEEP} AND particle_origin <> 'A+B' AND NOT "
                    f"(abs(angle_absolute_true - {own_t}) <= {THETA_TOLERANCE_RAD!r}))"),
        "max_truth_p": f"max(abs(energy_absolute_true - {own_p})) FILTER (WHERE {KEEP})",
        "max_truth_t": f"max(abs(angle_absolute_true - {own_t})) FILTER (WHERE {KEEP})",
        "gradcam_outside": " + ".join(
            f"count(*) FILTER (WHERE {q(f'{m}_{f}_gradcam')} < 0 OR {q(f'{m}_{f}_gradcam')} > 1)"
            for m in schema.MODELS for f in schema.FRAMES),
        "shapcam_outside": " + ".join(
            f"count(*) FILTER (WHERE abs({q(f'{m}_{f}_shapcam')}) > 1)" for m in schema.MODELS for f in schema.FRAMES),
        "seg_outside": " + ".join(
            f"count(*) FILTER (WHERE {q(f'segmentation_{f}_{k}')} < 0 OR {q(f'segmentation_{f}_{k}')} > 1)"
            for f in schema.FRAMES for k in ("pred", "true")),
    }
    row = con.execute("SELECT " + ", ".join(f"{s} AS {q(k)}" for k, s in agg.items()) + f" FROM {src}").fetchone()
    v = dict(zip(agg, row))

    spread = " OR ".join(f"coalesce(max({q(c)}) - min({q(c)}), 0) > 0" for c in PER_SHOWER)
    ev = con.execute(f"""
        WITH s AS (SELECT event_number, particle_origin, ({spread}) AS varies
                   FROM {src} WHERE {KEEP} GROUP BY event_number, particle_origin),
             e AS (SELECT event_number, count(*) FILTER (WHERE particle_origin = 'A') AS n_a,
                          count(*) FILTER (WHERE particle_origin = 'B') AS n_b
                   FROM {src} WHERE {KEEP} GROUP BY event_number),
             a AS (SELECT DISTINCT event_number FROM {src})
        SELECT (SELECT count(*) FROM s WHERE varies),
               (SELECT count(*) FROM a LEFT JOIN e USING (event_number)
                WHERE coalesce(e.n_a, 0) = 0 OR coalesce(e.n_b, 0) = 0),
               (SELECT count(*) FROM a)
    """).fetchone()
    n_varies, n_one_shower, n_events = (int(x or 0) for x in ev)

    _check(checks, "momentum_A_range", v["p_A"], "incoming_momentum_A in [0, 256) GeV, never NaN or NULL (rows)")
    _check(checks, "momentum_B_range", v["p_B"], "incoming_momentum_B in [0, 256) GeV, never NaN or NULL (rows)")
    _check(checks, "particle_origin", v["origin"], "particle_origin is 'A' or 'B' (rows)")
    _check(checks, "centroids_defined", v["centroids"],
           "centroid_AB_distance and the A and B absolute centroids finite (rows)")
    _check(checks, "both_showers", n_one_shower,
           "every event has kept rows of shower A and of shower B (events)")
    _check(checks, "per_shower_constancy", n_varies,
           f"{', '.join(PER_SHOWER)} constant within each (event, origin) shower (showers)")
    _check(checks, "finite_model_columns", v["net_nonfinite"],
           "every network column finite on the rows calosrv keeps (rows)")
    _check(checks, "angles_finite", v["angles"], "incoming_theta/phi_A/B finite (rows)")
    _check(checks, "z_layer_grid", v["z_grid"],
           f"z = {z0} + k * {pitch} mm, k in [0, {n_layers}), within {LAYER_TOLERANCE_MM} mm (rows)")
    _check(checks, "lattice_axes", sum(int(v[k] > MAX_AXIS_CELLS) for k in ("nx", "ny", "nz")),
           f"at most {MAX_AXIS_CELLS} distinct x, y and z values (axes over; x {v['nx']}, y {v['ny']}, z {v['nz']})")
    _check(checks, "energy_positive", 0 if (v["energy_kept"] or 0) > 0 else 1,
           "the kept rows' total energy is positive")
    _check(checks, "truth_momentum", v["truth_p"],
           f"|energy_absolute_true - own p| <= {MOMENTUM_TOLERANCE_GEV} GeV on kept rows "
           f"(rows; largest {v['max_truth_p']})")
    _check(checks, "truth_theta", v["truth_t"],
           f"|angle_absolute_true - own theta| <= {THETA_TOLERANCE_RAD} rad on kept rows "
           f"(rows; largest {v['max_truth_t']})")
    _check(checks, "non_empty", 0 if v["rows"] else 1, "the sample holds rows")

    dropped = int(v["rows"]) - int(v["kept"])
    if v["rows"] and dropped / v["rows"] > 0.05:
        warnings.append(f"calosrv's sanitiser would drop {dropped:,} of {v['rows']:,} rows (over 5%)")
    outside = int(v["gradcam_outside"] or 0) + int(v["shapcam_outside"] or 0) + int(v["seg_outside"] or 0)
    if outside:
        warnings.append(f"{outside:,} model value(s) outside their documented range (Grad-CAM and voxel fractions "
                        "in [0, 1], Shap-CAM in [-1, 1]); calosrv warns, it does not refuse")
    values = {"rows": int(v["rows"]), "rows_sanitised_by_calosrv": dropped, "events": n_events,
              "lattice": {"x": int(v["nx"]), "y": int(v["ny"]), "z": int(v["nz"])}}
    return checks, warnings, values


# ------------------------------------------------------------------------------------------------- sample --

def _select_sql(paths) -> str:
    """Every column of calosrv's v2 layout, in its order and types; the two contribution times as 0.0."""
    cols = []
    for name, sql_type in HIT_COLUMNS_V2:
        expr = "0.0" if name in schema.CONTRIBUTION_TIMES else q(name)
        cols.append(f"CAST({expr} AS {sql_type}) AS {q(name)}")
    return f"SELECT {', '.join(cols)} FROM {_scan(paths)}"


def write_sample(table_dir, out_path, *, classes=DEFAULT_CLASSES, n_per_class=2000, seed=42, threads=None,
                 memory_limit=None, temp_dir=None, events=None) -> dict:
    """Write the sample; return its summary. Raises :class:`SampleRefused` (nothing written) if a check fails.

    ``events``: draw only from these event numbers (``extract.py --limit-pairs`` passes the events it streamed), so
    a limited run neither scans the whole table nor samples beyond its pairs.
    """
    t0 = time.monotonic()
    table_dir, out_path = Path(table_dir), Path(out_path)
    classes = _check_classes(dict(classes))
    man, paths = read_manifest(table_dir)
    # The cap is given when the database opens, so it never starts one worker per core first.
    con = duckdb.connect(config={"threads": int(threads)} if threads else {})
    try:
        if memory_limit:
            con.execute(f"SET memory_limit = {_lit(memory_limit)}")
        if temp_dir:
            con.execute(f"SET temp_directory = {_lit(temp_dir)}")
        con.execute("SET preserve_insertion_order = true")
        summary = {"table": str(table_dir), "readout": (man.get("readout") or {}).get("name"),
                   "manifest_rows": man.get("rows"), "parts": len(paths), "seed": int(seed),
                   "n_per_class": int(n_per_class), "selection_rule": SELECTION_RULE,
                   "classes": {}, "checks": {}, "warnings": [], "out": None}
        if summary["readout"] not in (None, "60"):
            summary["warnings"].append(f"the manifest's readout is {summary['readout']!r}, not the 60-layer table")

        bad_types = _source_types(con, paths)
        _check(summary["checks"], "source_types", len(bad_types),
               "the parts' Parquet types are the v3 layout's" + (": " + "; ".join(bad_types) if bad_types else ""))
        if bad_types:
            raise SampleRefused(summary)

        # Pass 1: one D per event, streamed (only the given events: the range lets DuckDB skip row groups by their
        # statistics, the semi-join keeps exactly the list).
        d = f"CASE WHEN isnan({q(D_COLUMN)}) THEN NULL ELSE CAST({q(D_COLUMN)} AS DOUBLE) END"
        only = ""
        if events is not None:
            ev_list = np.unique(np.asarray(events, dtype=np.int64))
            summary["limited_to_events"] = int(ev_list.size)
            if ev_list.size == 0:
                raise ValueError("the sample was limited to no events")
            con.execute("CREATE TEMP TABLE lim AS SELECT unnest(?::BIGINT[]) AS event_number", [ev_list.tolist()])
            only = (f" WHERE event_number BETWEEN {int(ev_list[0])} AND {int(ev_list[-1])} "
                    "AND event_number IN (SELECT event_number FROM lim)")
        con.execute(f"""CREATE TEMP TABLE ev AS
            SELECT event_number, min({d}) AS dmin, max({d}) AS dmax, count(*) AS n,
                   count(*) FILTER (WHERE {d} IS NULL) AS n_null
            FROM (SELECT event_number, {q(D_COLUMN)} FROM {_scan(paths)}{only}) GROUP BY event_number""")
        n_ev, n_no_d, n_viol = con.execute(
            "SELECT count(*), count(*) FILTER (WHERE n_null = n), "
            "count(*) FILTER (WHERE (n_null > 0 AND n_null < n) OR dmin <> dmax) FROM ev").fetchone()
        summary.update(events_total=int(n_ev), events_no_d=int(n_no_d))
        _check(summary["checks"], "d_constant_per_event", n_viol,
               "centroid_AB_distance is one value on every row of an event, or missing on all of them (events)")
        if n_viol:
            raise SampleRefused(summary)

        picked = {}
        for name, (lo, hi) in classes.items():
            cand = con.execute(f"SELECT event_number FROM ev WHERE n_null = 0 AND dmin >= {lo!r} AND dmin < {hi!r} "
                               "ORDER BY event_number").fetchnumpy()["event_number"]
            sel = select_events(cand, n_per_class, seed)
            picked[name] = sel
            summary["classes"][name] = {"lo": lo, "hi": hi, "available": int(cand.size), "selected": int(sel.size)}
        empty = [n for n, s in picked.items() if s.size == 0]
        _check(summary["checks"], "classes_populated", len(empty),
               "every class has at least one event" + (f" (empty: {', '.join(empty)})" if empty else ""))
        if empty:
            raise SampleRefused(summary)

        events = np.sort(np.concatenate(list(picked.values())))
        con.execute("CREATE TEMP TABLE sel AS SELECT unnest(?::BIGINT[]) AS event_number", [events.tolist()])
        for name, (lo, hi) in classes.items():
            dmin, dmax = con.execute(
                f"SELECT min(dmin), max(dmin) FROM ev JOIN sel USING (event_number) "
                f"WHERE dmin >= {lo!r} AND dmin < {hi!r}").fetchone()
            summary["classes"][name].update(d_min=dmin, d_max=dmax)

        # Pass 2: only the parts whose manifest event range holds a picked event; within them the filter on the
        # sorted event_number lets DuckDB skip row groups by their statistics where it can.
        ranges = [(p.get("event_min"), p.get("event_max")) for p in man["parts"]]
        use = [path for path, (lo, hi) in zip(paths, ranges)
               if lo is None or hi is None
               or np.any((events >= int(lo)) & (events <= int(hi)))]
        summary["parts_read_pass2"] = len(use)
        listed = ", ".join(str(int(e)) for e in events)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        partial = out_path.with_name(out_path.name + ".partial")
        partial.unlink(missing_ok=True)
        try:
            # The ORDER BY is needed: DuckDB 1.5.5 does not keep the parts' row order through this filter
            # (measured: 23 order breaks in a 91-event sample), so the table's sort key is restored explicitly.
            con.execute(f"COPY ({_select_sql(use)} WHERE event_number IN ({listed}) "
                        f"ORDER BY {', '.join(q(c) for c in schema.SORT_KEY)}) "
                        f"TO {_lit(partial)} (FORMAT parquet, COMPRESSION zstd)")
            checks, warnings, values = preflight(con, partial)
            summary["checks"].update(checks)
            summary["warnings"] += warnings
            summary.update(values)
            got = {int(r[0]) for r in con.execute(
                f"SELECT DISTINCT event_number FROM read_parquet({_lit(partial)})").fetchall()}
            _check(summary["checks"], "events_written", len(set(events.tolist()) ^ got),
                   "the file holds exactly the picked events (symmetric difference)")
            if not all(c["ok"] for c in summary["checks"].values()):
                raise SampleRefused(summary)
            os.replace(partial, out_path)
        finally:
            partial.unlink(missing_ok=True)
    finally:
        con.close()
    data = out_path.read_bytes()
    summary.update(out=str(out_path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                   seconds=round(time.monotonic() - t0, 2))
    return summary


# ---------------------------------------------------------------------------------------------------- CLI --

def _parse_class(text: str) -> tuple[str, tuple[float, float]]:
    try:
        name, lo, hi = text.split(":")
        return name, (float(lo), float(hi))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"--class takes name:lo:hi, got {text!r}") from exc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--table", required=True, help="the v3 dataset folder (60-layer table), e.g. …/v3_proton_60")
    ap.add_argument("--out", required=True, help="the sample's Parquet file")
    ap.add_argument("--n-per-class", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--class", dest="classes", type=_parse_class, action="append",
                    help="name:lo:hi, a half-open D bin in mm (repeatable; default far:900:1100 close:0:80)")
    ap.add_argument("--threads", type=source.positive_int, default=None,
                    help="DuckDB and Arrow threads, at least 1 (default: all cores)")
    ap.add_argument("--memory-limit", default=None, help="DuckDB memory_limit, e.g. 16GB")
    ap.add_argument("--temp-dir", default=None, help="DuckDB spill directory")
    a = ap.parse_args(argv)
    classes = dict(a.classes) if a.classes else DEFAULT_CLASSES
    if a.threads:
        source.cap_threads(a.threads)               # the default connection too, as extract.py does
    try:
        summary = write_sample(a.table, a.out, classes=classes, n_per_class=a.n_per_class, seed=a.seed,
                               threads=a.threads, memory_limit=a.memory_limit, temp_dir=a.temp_dir)
    except SampleRefused as exc:
        print(json.dumps(exc.summary, indent=1, default=str))
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
