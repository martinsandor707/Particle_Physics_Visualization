# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pyarrow", "duckdb>=1.1"]
# ///
"""Stream the v3 dashboard tables into the small aggregates plot.py draws from. Runs on the data server.

    uv run figures/ai4eic_2026/extract.py --root …/dashboard_v3 --out aggregates/ \
        [--species proton pion electron] [--readouts 60 hw1 epic7] [--threads 16] [--memory-limit 32GB] \
        [--temp-dir DIR] [--batch-rows 2000000] [--limit-pairs N] [--sample-pairs 2000] [--verify-sha256]

The tables are only read. Per species, the readouts' tables are streamed together, row for row, in whole pairs
(``ai4eic/source.py``), and three accumulators collect what the figures need (``accum_showers``, ``accum_oracle``,
``accum_attention``). Written to ``--out``:

- ``<species>/showers.npz``: one entry per shower slot (pair, A or B), in event order;
- ``<species>/pairs.npz``: one entry per pair;
- ``<species>/oracle.npz``: the overlap oracle's W sums per separation class;
- ``<species>/attention.npz``: F8's bands, profiles and attention shares per shower group, and example showers;
- ``<species>/meta.json``: the lattice, the readouts' channel depths, the stream's counts;
- ``<species>/dashboard_sample.parquet``: slide 11's sample for the dashboard (``ai4eic/sample.py``);
- ``provenance.json``: the manifests, the script's commit and versions, run times and every check's result;
- ``extract.log``.

Exit code 0 when every species was written; 1 when a table cannot be read as the v3 layout describes it.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ai4eic import accum_attention, accum_oracle, accum_showers, chunk, lattice, schema, source  # noqa: E402

LOG = logging.getLogger("extract")

#: (check path, tolerance): a soft check is reported as failed above its tolerance; the run goes on.
TOLERANCES = {
    "showers.max_abs_energy_true_minus_p_gev": 1e-5,       # calosrv ingest/verify.py MOMENTUM_TOLERANCE_GEV
    "showers.max_abs_angle_true_minus_theta_rad": 2e-6,    # calosrv ingest/verify.py THETA_TOLERANCE_RAD
    "showers.max_abs_centroid_recomputed_minus_stored_mm": 0.05,
    "showers.max_rel_true_share_deposit_minus_visible": 1e-5,
    "oracle.max_rel_o60_direct_minus_w": 1e-9,
    "oracle.max_rel_o1_direct_minus_w": 1e-9,
}
#: Counts that must be 0.
ZERO_COUNTS = ("showers.pairs_not_constant", "showers.showers_not_constant", "showers.showers_truth_not_constant",
               "oracle.cells_with_more_than_two_rows", "oracle.cells_with_two_rows_of_one_origin",
               "oracle.touch_group_pairs_mismatch")
FLOAT32_SLOT_KEYS = ("c_split_x", "c_split_y", "c_split_z")


# ---------------------------------------------------------------------------------------------------- run --

def _cap_threads(threads: int) -> None:
    """Hold the process to ``threads``: Arrow's CPU pool and DuckDB's default connection.

    ``import duckdb`` opens DuckDB's default connection with one worker per core: 223 idle threads on a 224-core
    server. Nothing here queries it, but capping it keeps the process's thread count to what ``--threads`` says.
    """
    import duckdb
    import pyarrow

    pyarrow.set_cpu_count(int(threads))
    default = duckdb.default_connection
    (default() if callable(default) else default).execute(f"SET threads = {int(threads)}")


def _connect(threads, memory_limit, temp_dir):
    import duckdb

    # The cap is given when the database opens, so it never starts one worker per core first.
    con = duckdb.connect(config={"threads": int(threads)} if threads else {})
    if memory_limit:
        con.execute("SET memory_limit = ?", [str(memory_limit)])
    if temp_dir:
        con.execute("SET temp_directory = ?", [str(temp_dir)])
    return con


def _flatten(prefix: str, d: dict, out: dict) -> dict:
    for k, v in d.items():
        key = f"{prefix}.{k}"
        if isinstance(v, dict):
            _flatten(key, v, out)
        else:
            out[key] = v
    return out


def judge(checks: dict) -> dict:
    """Every check's value with its verdict: ``{"value", "tolerance" | "must_be": 0, "ok"}``."""
    flat = _flatten("showers", checks["showers"], {})
    _flatten("oracle", checks["oracle"], flat)
    _flatten("attention", checks["attention"], flat)
    out = {}
    for key, value in flat.items():
        entry = {"value": value}
        if key in TOLERANCES:
            entry["tolerance"] = TOLERANCES[key]
            entry["ok"] = bool(value <= TOLERANCES[key])
        elif any(key.startswith(p + ".") or key == p for p in ZERO_COUNTS):
            entry["must_be"] = 0
            entry["ok"] = value == 0
        elif key.startswith("attention.max_token_spread."):
            entry["tolerance"] = 0.0
            entry["ok"] = bool(value == 0.0)
        out[key] = entry
    return out


def _savez(path: Path, arrays: dict) -> None:
    tmp = path.with_name(path.name + ".tmp.npz")
    np.savez_compressed(tmp, **arrays)
    tmp.replace(path)


def run_species(root: Path, out: Path, species: str, readouts: tuple[str, ...], *, batch_rows: int,
                limit_pairs: int | None, threads: int | None, memory_limit: str | None, temp_dir: str | None,
                verify: bool, n_examples: int, seed: int, oracle_block: int, sample_pairs: int) -> dict:
    t0 = time.monotonic()
    tables = {r: source.read_table(root, species, r) for r in readouts}
    for t in tables.values():
        source.check_files(t)
        if verify:
            LOG.info("%s: verifying sha256 of %d parts", t.path.name, len(t.parts))
            source.verify_sha256(t)
    source.check_species(tables)
    ref = tables[chunk.REFERENCE]
    LOG.info("%s: %d rows, %s pairs, readouts %s%s", species, ref.rows,
             "?" if ref.events is None else f"{ref.events:d}", ", ".join(readouts),
             " (single Parquet files, no manifests: widths from the readout names)" if ref.single_file else "")

    con = _connect(threads, memory_limit, temp_dir)
    try:
        lat = lattice.from_parts([p.path for p in ref.parts], {r: t.widths for r, t in tables.items()}, con=con)
    finally:
        con.close()
    LOG.info("%s: lattice %d layers (%d populated), %d towers, max z offset %.2g mm", species, lat.n_layers,
             int(lat.layer_seen.sum()), lat.n_towers, lat.z_max_offset_mm)

    showers = accum_showers.ShowerAccumulator(readouts)
    oracle = accum_oracle.OracleAccumulator(lat.n_layers, block=oracle_block)
    attention = accum_attention.AttentionAccumulator(readouts, lat, n_examples=n_examples, seed=seed)
    stats = source.StreamStats()
    t_stream, t_last = time.monotonic(), time.monotonic()
    for data in source.lockstep(tables, chunk.columns_by_readout(readouts), batch_rows=batch_rows,
                                limit_pairs=limit_pairs, stats=stats):
        ch = chunk.make_chunk(data, lat)
        showers.update(ch)
        oracle.update(ch)
        attention.update(ch)
        if time.monotonic() - t_last > 30:
            t_last = time.monotonic()
            rate = stats.rows / max(t_last - t_stream, 1e-9)
            LOG.info("%s: %d rows (%.1f%%), %d pairs, %.2g rows/s", species, stats.rows,
                     100.0 * stats.rows / max(ref.rows, 1), stats.pairs, rate)
    t_done = time.monotonic()

    slots, pairs, ck_s = showers.finish()
    o_arrays, o_pairs, ck_o = oracle.finish()
    a_arrays, ck_a = attention.finish()
    for k, v in o_pairs.items():
        if len(v) != len(pairs["event"]):
            raise RuntimeError(f"oracle per-pair array {k} has {len(v)} entries, the pairs {len(pairs['event'])}")
        pairs[k] = v
    for k in list(slots):
        if k.split("__")[0] in FLOAT32_SLOT_KEYS:
            slots[k] = slots[k].astype(np.float32)

    dest = out / species
    dest.mkdir(parents=True, exist_ok=True)
    _savez(dest / "showers.npz", slots)
    _savez(dest / "pairs.npz", pairs)
    _savez(dest / "oracle.npz", o_arrays)
    _savez(dest / "attention.npz", a_arrays)
    checks = {"showers": ck_s, "oracle": ck_o, "attention": ck_a}
    judged = judge(checks)
    failed = [k for k, v in judged.items() if v.get("ok") is False]
    for k in failed:
        LOG.warning("%s: check %s failed: %r", species, k, judged[k])

    sample_info = None
    if sample_pairs > 0:
        # A limited run samples only the events it streamed, so its sample and its run time are the limit's own.
        events = np.unique(np.asarray(pairs["event"], dtype=np.int64)) if stats.limited else None
        sample_info = _write_sample(ref, dest / "dashboard_sample.parquet", sample_pairs, seed, threads,
                                    memory_limit, temp_dir, events=events)
        if "refused" in sample_info:
            failed.append("sample")

    meta = {"species": species, "readouts": list(readouts), "lattice": lat.as_dict(),
            "rows": stats.rows, "pairs": stats.pairs, "slots": 2 * stats.pairs, "limited": stats.limited,
            "limit_pairs": limit_pairs, "chunks": stats.chunks, "batch_rows": batch_rows,
            "d_edges_mm": [v if np.isfinite(v) else None for v in schema.D_EDGES_MM],
            "depth_quantiles": list(accum_showers.DEPTH_QUANTILES),
            "oracle": {"n_groups": accum_oracle.N_GROUPS,
                       "group_rule": "splitmix64(event_number ^ 0x41493445) mod n_groups (jackknife groups)"},
            "attention": {"networks": list(accum_attention.NETWORKS), "measures": list(accum_attention.MEASURES),
                          "bands": list(accum_attention.BANDS), "band_edges": list(accum_attention.BAND_EDGES),
                          "depth_quantiles": list(accum_attention.DEPTH_QUANTILES),
                          "p_bin_gev": accum_attention.P_BIN_GEV, "n_groups": accum_attention.N_GROUPS,
                          "n_examples": n_examples, "seed": seed, "rules": accum_attention.RULES},
            "layout": "single_file" if ref.single_file else "folder"}
    (dest / "meta.json").write_text(json.dumps(meta, indent=1))
    LOG.info("%s: %d pairs in %.1f s (stream %.1f s); %d checks failed", species, stats.pairs,
             time.monotonic() - t0, t_done - t_stream, len(failed))
    return {"tables": {r: t.provenance() for r, t in tables.items()}, "rows": stats.rows, "pairs": stats.pairs,
            "limited": stats.limited, "chunks": stats.chunks, "seconds": round(time.monotonic() - t0, 2),
            "stream_seconds": round(t_done - t_stream, 2), "checks": judged, "checks_failed": failed,
            "sample": sample_info}


def _write_sample(ref: source.Table, path: Path, n_per_class: int, seed: int, threads, memory_limit, temp_dir,
                  events=None):
    """Slide 11's sample (``ai4eic/sample.py``), from ``events`` only when given (a ``--limit-pairs`` run).

    A refusal or a DuckDB error is logged and recorded; the aggregates stand and the other species still run.
    """
    import duckdb

    from ai4eic import sample

    try:
        info = sample.write_sample(ref.path, path, n_per_class=n_per_class, seed=seed, threads=threads,
                                   memory_limit=memory_limit, temp_dir=temp_dir, events=events)
    except sample.SampleRefused as exc:
        LOG.error("dashboard sample refused, nothing written: %s", exc)
        return {"refused": str(exc), "summary": exc.summary}
    except (ValueError, duckdb.Error) as exc:
        LOG.error("dashboard sample not written: %s: %s", type(exc).__name__, exc)
        return {"refused": f"{type(exc).__name__}: {exc}"}
    LOG.info("dashboard sample: %s (%s rows, %s bytes; %s)", path, info.get("rows"), info.get("bytes"),
             ", ".join(f"{k} {v['selected']}/{v['available']}" for k, v in info.get("classes", {}).items()))
    return info


#: Set by a run from a ``git archive`` of the repository (no ``.git`` to ask): the commit it was made from. It wins over
#: git, which would otherwise search the folders above the archive for some other repository.
ARCHIVE_COMMIT_ENV = "AI4EIC_GIT_COMMIT"


def _git(*args) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def provenance_base(argv) -> dict:
    import duckdb
    import pyarrow

    archived = os.environ.get(ARCHIVE_COMMIT_ENV)
    if archived:        # the code is a git archive of that commit, with no repository: clean by construction
        commit, dirty, origin = archived, False, f"{ARCHIVE_COMMIT_ENV} (the code is a git archive of this commit)"
    else:
        status = _git("status", "--porcelain", "--", ".")
        commit, dirty, origin = (_git("rev-parse", "HEAD"), bool(status) if status is not None else None,
                                 "git rev-parse HEAD")
    return {"script": "figures/ai4eic_2026/extract.py", "argv": list(argv), "git_commit": commit,
            "git_dirty": dirty, "git_commit_from": origin,
            "versions": {"python": platform.python_version(), "numpy": np.__version__,
                         "pyarrow": pyarrow.__version__, "duckdb": duckdb.__version__},
            "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


# ---------------------------------------------------------------------------------------------------- cli --

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, type=Path,
                    help="folder holding the v3_<species>_<readout> dataset folders or single .parquet files")
    ap.add_argument("--out", required=True, type=Path, help="folder the aggregates are written to")
    ap.add_argument("--species", nargs="+", default=list(schema.SPECIES), choices=schema.SPECIES)
    ap.add_argument("--readouts", nargs="+", default=list(schema.READOUTS), choices=list(schema.READOUTS))
    ap.add_argument("--threads", type=int, default=None, help="DuckDB and Arrow threads (default: all cores)")
    ap.add_argument("--memory-limit", default=None, help="DuckDB memory limit, e.g. 32GB")
    ap.add_argument("--temp-dir", default=None, help="DuckDB spill folder")
    ap.add_argument("--batch-rows", type=int, default=2_000_000, help="rows per chunk (about 1 GB of memory)")
    ap.add_argument("--limit-pairs", type=int, default=None, help="stop after the first N pairs of each species")
    ap.add_argument("--sample-pairs", type=int, default=2000,
                    help="pairs per separation class in slide 11's dashboard sample (0: none)")
    ap.add_argument("--examples", type=int, default=8, help="example showers per 10-GeV/c bin (F8)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--oracle-block", type=int, default=2000, help="shared towers per oracle block")
    ap.add_argument("--verify-sha256", action="store_true",
                    help="check every part's SHA-256 (reads every byte); a single file's is recorded")
    ap.add_argument("--resume", action="store_true",
                    help="keep the species an earlier run into --out completed (same commit, clean, same settings) "
                         "and run the rest")
    return ap


#: The arguments that change the aggregates; a resumed run must share them with the run it continues.
#: (``--batch-rows`` does not change them: the tests hold the results to it, bit for bit.)
def _settings(a, readouts) -> dict:
    return {"root": str(Path(a.root).resolve()), "readouts": list(readouts), "limit_pairs": a.limit_pairs,
            "sample_pairs": a.sample_pairs, "examples": a.examples, "seed": a.seed, "oracle_block": a.oracle_block}


SPECIES_FILES = ("meta.json", "showers.npz", "pairs.npz", "oracle.npz", "attention.npz")


def _write_provenance(out: Path, prov: dict) -> None:
    tmp = out / "provenance.json.partial"
    tmp.write_text(json.dumps(prov, indent=1, default=_json_default))
    tmp.replace(out / "provenance.json")


def _resumable(out: Path, prov: dict) -> dict:
    """The species an earlier run into ``out`` completed, if it ran the same commit, clean, with the same settings.

    The provenance is written after every species, so it lists exactly the species whose files are complete; one
    that was running when the run stopped is not listed and runs again. Anything else that differs refuses.
    """
    path = out / "provenance.json"
    if not path.is_file():
        LOG.info("--resume: no provenance.json in %s; every species runs", out)
        return {}
    try:
        old = json.loads(path.read_text())
        old["species"].items()
    except (ValueError, OSError, KeyError, AttributeError, TypeError) as exc:
        raise source.SourceError(f"--resume refused: {path} cannot be read as this script writes it ({exc!r})") from None
    why = []
    if not prov["git_commit"] or old.get("git_commit") != prov["git_commit"]:
        why.append(f"commit {old.get('git_commit')} against {prov['git_commit']}")
    if prov["git_dirty"] is not False or old.get("git_dirty") is not False:
        why.append("uncommitted changes, or a tree whose state is unknown")
    if old.get("settings") != prov["settings"]:
        why.append(f"settings {old.get('settings')} against {prov['settings']}")
    if why:
        raise source.SourceError(f"--resume refused: the earlier run in {out} differs ({'; '.join(why)}); use another "
                                 "--out, or run without --resume")
    kept = {}
    for sp, info in old["species"].items():
        files = list(SPECIES_FILES)
        if isinstance(info.get("sample"), dict) and "refused" not in info["sample"]:
            files.append("dashboard_sample.parquet")        # written by the earlier run, so it must still be there
        missing = [f for f in files if not (out / sp / f).is_file()]
        if missing:
            LOG.warning("--resume: %s runs again, its %s are missing", sp, ", ".join(missing))
            continue
        kept[sp] = {**info, "resumed_from": info.get("resumed_from", old.get("started"))}
    return kept


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    a = build_parser().parse_args(argv)
    readouts = tuple(dict.fromkeys(a.readouts))
    if chunk.REFERENCE not in readouts:
        print(f"extract.py: --readouts must include {chunk.REFERENCE!r}", file=sys.stderr)
        return 2
    readouts = (chunk.REFERENCE,) + tuple(r for r in readouts if r != chunk.REFERENCE)
    a.out.mkdir(parents=True, exist_ok=True)
    handlers = [logging.StreamHandler(sys.stderr), logging.FileHandler(a.out / "extract.log")]
    for h in handlers:
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOG.addHandler(h)
    LOG.setLevel(logging.INFO)
    try:
        if a.threads:
            _cap_threads(a.threads)
        prov = provenance_base(argv)
        prov["settings"] = _settings(a, readouts)
        prov["finished"] = None
        kept = _resumable(a.out, prov) if a.resume else {}
        prov["species"] = dict(kept)            # every species the earlier run completed stays described
        for sp in a.species:
            if sp in kept:
                LOG.info("%s: kept from the run of %s (--resume)", sp, kept[sp]["resumed_from"])
                continue
            prov["species"][sp] = run_species(
                a.root, a.out, sp, readouts, batch_rows=a.batch_rows, limit_pairs=a.limit_pairs,
                threads=a.threads, memory_limit=a.memory_limit, temp_dir=a.temp_dir, verify=a.verify_sha256,
                n_examples=a.examples, seed=a.seed, oracle_block=a.oracle_block, sample_pairs=a.sample_pairs)
            _write_provenance(a.out, prov)      # after every species: a stop loses only the species in hand
        prov["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        _write_provenance(a.out, prov)
        for sp, info in prov["species"].items():
            failed = info["checks_failed"]
            LOG.info("%s: %s", sp, "every check passed" if not failed else
                     f"FAILED checks (see provenance.json): {', '.join(failed)}")
    except source.SourceError as exc:
        LOG.error("%s", exc)
        return 1
    finally:
        for h in handlers:
            LOG.removeHandler(h)
            h.close()
    return 0


def _json_default(v):
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, Path):
        return str(v)
    raise TypeError(type(v).__name__)


if __name__ == "__main__":
    sys.exit(main())
