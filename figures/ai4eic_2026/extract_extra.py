# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pyarrow", "duckdb>=1.1"]
# ///
"""The second pass on the data server (2026-12-12): what F8's Local-frame maps and F7's classical angle need.

    python figures/ai4eic_2026/extract_extra.py --root <dir of the v3 tables> --events <dir> --out <dir> \
        [--species proton pion electron] [--threads 14] [--memory-limit 64GB] [--temp-dir DIR]

``--events <dir>/<species>/f8_events.parquet`` lists the F8 events (``ai4eic/f8_select.py``: event_number, origin
0 = A, 1 = B or −1 = both, kind ``single`` or ``pair``). The tables are only read, by DuckDB, the readouts joined on
(event_number, particle_origin, cellID). Written to ``--out/<species>/``:

- ``f8_singles.parquet``: every hit row of the F8 single showers (their own rows): x, y, z, energy, the shower's p, θ,
  φ, and the energy and angle networks' Grad-CAM and Shap-CAM of every readout (``<model>_<field>__<readout>``);
- ``f8_pairs.parquet``: every hit row of the F8 pairs (both showers): the same geometry and truth, the true A share,
  and the segmentation network's Grad-CAM, Shap-CAM and A share of every readout;
- ``theta_lw.parquet``: one row per shower (event, origin) of the whole table: its deposit, first populated layer and
  hits, the polar angle of its plain energy-weighted centroid, and of its log-weighted centroid for every (w0, N) of
  :data:`W0_GRID` × :data:`N_GRID`: weights max(0, w0 + ln(E_i / E_shower)) over the hits less than N layers behind the
  shower's first populated layer, θ̂ = atan2(√(Σwx)² + (Σwy)²), Σwz) (null where no hit carries weight);
- ``face_cells.parquet``: the distinct (x, y) of every hit, rounded to 0.1 mm (``containment``);
- ``extra_provenance.json`` and ``extract_extra.log``.

Exit code 0 when every species was written; 1 when a check fails (nothing of that species is kept).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import platform
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ai4eic import schema, source  # noqa: E402

LOG = logging.getLogger("extract_extra")

W0_GRID = (3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5)
N_GRID = (10, 15, 20, 30, 60)
ROUND_MM = 0.1

#: (model, field) of the network columns each kind of row carries.
NETWORK_COLUMNS = {
    "single": (("energy", "gradcam"), ("energy", "shapcam"), ("angle", "gradcam"), ("angle", "shapcam")),
    "pair": (("segmentation", "gradcam"), ("segmentation", "shapcam"), ("segmentation", "pred")),
}
OUTPUT = {"single": "f8_singles.parquet", "pair": "f8_pairs.parquet"}


class CheckError(RuntimeError):
    pass


def theta_column(w0: float, n: int) -> str:
    """``theta_w45_n20`` for w0 = 4.5, N = 20."""
    return f"theta_w{int(round(w0 * 10)):02d}_n{n:02d}"


def _q(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _scan(table: source.Table) -> str:
    return "read_parquet([" + ", ".join(_q(p.path) for p in table.parts) + "])"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _copy(con, query: str, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    con.execute(f"COPY ({query}) TO {_q(tmp)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 1000000)")
    tmp.replace(path)


def extract_rows(con, tables: dict[str, source.Table], kind: str, path: Path) -> dict:
    """The F8 rows of one kind, every readout's network columns side by side; checks that no row is lost."""
    want = f"want_{kind}"
    match = "h.event_number = w.event_number" + (
        "" if kind == "pair" else " AND (h.particle_origin = 'B')::TINYINT = w.origin")
    counts = {}
    for r, table in tables.items():
        cols = ["h.event_number", "(h.particle_origin = 'B')::TINYINT AS org", "h.cellID"]
        if r == "60":
            cols += ["h.x", "h.y", "h.z", "h.energy",
                     "CASE WHEN h.particle_origin = 'A' THEN h.incoming_momentum_A ELSE h.incoming_momentum_B END AS p",
                     "CASE WHEN h.particle_origin = 'A' THEN h.incoming_theta_A ELSE h.incoming_theta_B END AS theta",
                     "CASE WHEN h.particle_origin = 'A' THEN h.incoming_phi_A ELSE h.incoming_phi_B END AS phi"]
            if kind == "pair":
                cols.append("h.segmentation_absolute_true AS seg_true")
        cols += [f"h.{m}_absolute_{f} AS {m}_{f}__{r}" for m, f in NETWORK_COLUMNS[kind]]
        con.execute(f"CREATE OR REPLACE TEMP TABLE r_{r} AS SELECT {', '.join(cols)} FROM {_scan(table)} h "
                    f"JOIN {want} w ON {match}")
        counts[r] = con.execute(f"SELECT count(*) FROM r_{r}").fetchone()[0]
    first = next(iter(tables))
    found = con.execute(f"SELECT count(*) FROM (SELECT DISTINCT event_number, "
                        f"{'NULL' if kind == 'pair' else 'org'} FROM r_{first})").fetchone()[0]
    wanted = con.execute(f"SELECT count(*) FROM {want}").fetchone()[0]
    if len(set(counts.values())) != 1:
        raise CheckError(f"{kind}: the readouts hold different row counts {counts}")
    if found != wanted:
        raise CheckError(f"{kind}: {wanted} wanted, {found} found")
    others = [r for r in tables if r != "60"]
    sel = ["r_60.*"] + [f"r_{r}.{m}_{f}__{r}" for r in others for m, f in NETWORK_COLUMNS[kind]]
    joins = " ".join(f"JOIN r_{r} USING (event_number, org, cellID)" for r in others)
    joined = con.execute(f"SELECT count(*) FROM r_60 {joins}").fetchone()[0]
    if joined != counts["60"]:
        raise CheckError(f"{kind}: {counts['60']} rows, {joined} after the readout join")
    _copy(con, f"SELECT {', '.join(sel)} FROM r_60 {joins} ORDER BY event_number, org, z, cellID", path)
    for r in tables:
        con.execute(f"DROP TABLE r_{r}")
    return {"rows": int(counts["60"]), "wanted": int(wanted), "found": int(found)}


def extract_theta(con, table60: source.Table, path: Path) -> dict:
    """``theta_lw.parquet``: every shower's log-weighted centroid angles over the (w0, N) grid."""
    scan = _scan(table60)
    lay = f"round((z - {schema.Z_FIRST_MM}) / {schema.LAYER_PITCH_MM})::INTEGER"
    con.execute(f"""CREATE OR REPLACE TEMP TABLE shw AS
        SELECT event_number, (particle_origin = 'B')::TINYINT AS org, sum(energy) AS esh,
               min({lay}) AS k0, count(*)::INTEGER AS n_hits
        FROM {scan} WHERE energy > 0 GROUP BY ALL""")
    aggs = ["sum(e * x) AS ex", "sum(e * y) AS ey", "sum(e * z) AS ez"]
    outs = ["atan2(sqrt(ex * ex + ey * ey), ez)::FLOAT AS theta_plain"]
    for w0 in W0_GRID:
        for n in N_GRID:
            c = theta_column(w0, n)
            w = f"(CASE WHEN rel < {n} THEN greatest(0.0, {w0} + le) ELSE 0.0 END)"
            aggs += [f"sum({w}) AS sw_{c}", f"sum({w} * x) AS sx_{c}", f"sum({w} * y) AS sy_{c}",
                     f"sum({w} * z) AS sz_{c}"]
            outs.append(f"(CASE WHEN sw_{c} > 0 THEN atan2(sqrt(sx_{c} * sx_{c} + sy_{c} * sy_{c}), sz_{c}) END)"
                        f"::FLOAT AS {c}")
    query = f"""
        WITH h AS (SELECT event_number, (particle_origin = 'B')::TINYINT AS org, x::DOUBLE AS x, y::DOUBLE AS y,
                          z::DOUBLE AS z, energy AS e, {lay} AS lay FROM {scan} WHERE energy > 0),
             j AS (SELECT h.event_number, h.org, h.x, h.y, h.z, h.e, ln(h.e / s.esh) AS le, h.lay - s.k0 AS rel
                   FROM h JOIN shw s USING (event_number, org)),
             g AS (SELECT event_number, org, {', '.join(aggs)} FROM j GROUP BY event_number, org)
        SELECT g.event_number, g.org, s.esh, s.k0::TINYINT AS k0, s.n_hits, {', '.join(outs)}
        FROM g JOIN shw s USING (event_number, org) ORDER BY g.event_number, g.org"""
    _copy(con, query, path)
    n = con.execute(f"SELECT count(*), count(theta_w45_n20) FROM read_parquet({_q(path)})").fetchone()
    n_shw = con.execute("SELECT count(*) FROM shw").fetchone()[0]
    con.execute("DROP TABLE shw")
    if n[0] != n_shw:
        raise CheckError(f"theta: {n_shw} showers, {n[0]} rows written")
    return {"showers": int(n[0]), "theta_w45_n20_defined": int(n[1]), "w0_grid": list(W0_GRID),
            "n_grid": list(N_GRID)}


def extract_face(con, table60: source.Table, path: Path) -> dict:
    _copy(con, f"SELECT DISTINCT round(x / {ROUND_MM}) * {ROUND_MM} AS x, round(y / {ROUND_MM}) * {ROUND_MM} AS y "
               f"FROM {_scan(table60)} ORDER BY x, y", path)
    n = con.execute(f"SELECT count(*) FROM read_parquet({_q(path)})").fetchone()[0]
    return {"cells": int(n)}


def run_species(con, root: Path, events: Path, out: Path, species: str) -> dict:
    tables = {r: source.read_table(root, species, r) for r in schema.READOUTS}
    ev_path = events / species / "f8_events.parquet"
    d = out / species
    d.mkdir(parents=True, exist_ok=True)
    rec = {"events_file": ev_path.name, "events_sha256": _sha256(ev_path), "tables": {
        r: {"parts": [p.file for p in t.parts], "rows": t.rows} for r, t in tables.items()}}
    for kind in ("single", "pair"):
        con.execute(f"CREATE OR REPLACE TEMP TABLE want_{kind} AS SELECT DISTINCT event_number, origin "
                    f"FROM read_parquet({_q(ev_path)}) WHERE kind = {_q(kind)}")
    t = time.time()
    rec["face"] = extract_face(con, tables["60"], d / "face_cells.parquet")
    LOG.info("%s: %d face cells (%.0f s)", species, rec["face"]["cells"], time.time() - t)
    for kind in ("single", "pair"):
        t = time.time()
        rec[kind] = extract_rows(con, tables, kind, d / OUTPUT[kind])
        LOG.info("%s: %s rows %s (%.0f s)", species, kind, rec[kind], time.time() - t)
    t = time.time()
    rec["theta"] = extract_theta(con, tables["60"], d / "theta_lw.parquet")
    LOG.info("%s: theta %s (%.0f s)", species, rec["theta"], time.time() - t)
    rec["outputs"] = {f.name: {"bytes": f.stat().st_size, "sha256": _sha256(f)} for f in sorted(d.glob("*.parquet"))
                      if f.name != ev_path.name}
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--events", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--species", nargs="+", default=list(schema.SPECIES), choices=schema.SPECIES)
    ap.add_argument("--threads", type=source.positive_int, default=None)
    ap.add_argument("--memory-limit", default=None)
    ap.add_argument("--temp-dir", default=None)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(a.out / "extract_extra.log")])
    import duckdb

    if a.threads:
        source.cap_threads(a.threads)
    con = duckdb.connect(config={"threads": int(a.threads)} if a.threads else {})
    if a.memory_limit:
        con.execute("SET memory_limit = ?", [str(a.memory_limit)])
    if a.temp_dir:
        con.execute("SET temp_directory = ?", [str(a.temp_dir)])
    prov = {"script": Path(__file__).name, "script_sha256": _sha256(Path(__file__)),
            "git_commit": os.environ.get("AI4EIC_GIT_COMMIT"), "python": platform.python_version(),
            "duckdb": duckdb.__version__, "threads": a.threads, "memory_limit": a.memory_limit, "species": {}}
    status = 0
    for s in a.species:
        t = time.time()
        try:
            prov["species"][s] = run_species(con, a.root, a.events, a.out, s)
            prov["species"][s]["seconds"] = round(time.time() - t, 1)
        except (CheckError, source.SourceError) as exc:
            LOG.error("%s: %s", s, exc)
            prov["species"][s] = {"error": str(exc)}
            for f in (a.out / s).glob("*.parquet"):
                if f.name in (*OUTPUT.values(), "theta_lw.parquet", "face_cells.parquet"):
                    f.unlink()
            status = 1
    (a.out / "extra_provenance.json").write_text(json.dumps(prov, indent=1))
    LOG.info("done, exit %d", status)
    return status


if __name__ == "__main__":
    sys.exit(main())
