# /// script
# dependencies = ["numpy", "pyarrow"]
# ///
"""Synthetic v3 dashboard tables for the AI4EIC 2026 figure scripts.

Writes, per species, three dataset folders ``v3_<species>_<readout>/`` (readouts "60", "hw1", "epic7") that reproduce
the real tables' layout and invariants (see ``ai4eic/schema.py``): the same 67 columns and Arrow types, whole pairs
per part, rows sorted by (event_number, particle_origin, z, cellID), a manifest per folder, identical rows in the
three readouts of a species (only the network columns differ). All numbers are synthetic and not physical: the
``overlap`` class in particular is defined here as 10*min(4, floor(10 f)), f = sum over shared cells of
min(E_A, E_B) / the smaller shower's visible energy.

    python figures/ai4eic_2026/synth.py --out DIR [--species proton pion electron] [--pairs 300]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai4eic import schema  # noqa: E402

TOOL_NAME = "figures/ai4eic_2026/synth.py"
TOOL_VERSION = "1.0"
CREATED = "1970-01-01T00:00:00+00:00"

NX, NY = 106, 104
PITCH_X = 48.27


def _lattice():
    x = (np.arange(NX) - (NX - 1) / 2) * PITCH_X
    gaps = np.where(np.arange(NY - 1) % 2 == 0, 48.60, 52.40)
    y = np.concatenate([[0.0], np.cumsum(gaps)])
    y -= (y[0] + y[-1]) / 2
    z = schema.Z_FIRST_MM + schema.LAYER_PITCH_MM * np.arange(schema.N_LAYERS)
    return x.astype(np.float32), y.astype(np.float32), z.astype(np.float32)


XL, YL, ZL = _lattice()
Y_MID = (YL[:-1].astype(np.float64) + YL[1:]) / 2

#: (energy network sigma, angle sigma, segmentation noise factor) per readout.
READOUT_PARAMS = {"60": (0.080, 0.0010, 1.0), "hw1": (0.087, 0.0012, 1.2), "epic7": (0.090, 0.0013, 1.4)}
READOUT_NAMES = tuple(schema.READOUTS)


def _channel_of_layer(widths):
    return np.repeat(np.arange(len(widths)), widths)


CHANNELS = {r: _channel_of_layer(w) for r, w in schema.READOUTS.items()}


# ---------------------------------------------------------------------------------------------- showers --

def gen_shower(sid: int, kind: str, p: float, x0: float, y0: float, seed: int) -> dict:
    """One synthetic shower entering at (x0, y0, first layer); hits on the lattice, energies float32 -> float64."""
    rng = np.random.default_rng([seed, 7, sid])
    phi = math.atan2(y0, x0) + rng.normal(0, 0.01)
    theta = math.atan(math.hypot(x0, y0) / schema.Z_FIRST_MM) + rng.normal(0, 0.002)
    phi, theta = float(np.float32(phi)), float(np.float32(theta))
    target = int(np.clip(40 + 4.5 * p, 40, 400))
    nq = 6 * target
    if kind == "electron":
        shape, scale, sig0, sf, noise = 4.5, 1.2, 25.0, 0.03, 0.07
    else:
        shape, scale, sig0, sf, noise = 4.0, 4.5, 70.0, 0.02, 0.30
    kk = np.floor(rng.gamma(shape, scale, nq)).astype(np.int64)
    kk = kk[kk < schema.N_LAYERS]
    if kk.size == 0:
        kk = np.array([int(shape)], dtype=np.int64)
    n = kk.size
    sig = sig0 * (1 + kk / 30.0)
    dz = kk * schema.LAYER_PITCH_MM
    xq = x0 + math.tan(theta) * math.cos(phi) * dz + rng.normal(0, 1, n) * sig
    yq = y0 + math.tan(theta) * math.sin(phi) * dz + rng.normal(0, 1, n) * sig
    ix = np.clip(np.rint(xq / PITCH_X + (NX - 1) / 2), 0, NX - 1).astype(np.int64)
    iy = np.clip(np.searchsorted(Y_MID, yq), 0, NY - 1).astype(np.int64)
    w = rng.exponential(1.0, n)
    cid = (kk * 1000 + ix) * 1000 + iy
    uniq, inv = np.unique(cid, return_inverse=True)
    esum = np.bincount(inv, weights=w)
    total = sf * p * max(0.2, 1 + noise / math.sqrt(max(p, 0.1)) * rng.normal())
    e = (esum / esum.sum() * total).astype(np.float32).astype(np.float64)
    e = np.maximum(e, np.float64(np.float32(1e-9)))
    return {"sid": sid, "p": float(np.float32(p)), "theta": theta, "phi": phi, "cid": uniq,
            "k": uniq // 1_000_000, "ix": (uniq // 1000) % 1000, "iy": uniq % 1000, "E": e}


def _maps(rng, etot):
    """gradcam in [0,1] (max 1) and shapcam in [-1,1] (max |.| 1, ~20% negative) over tokens of energy etot."""
    n = etot.size
    g = np.sqrt(etot) * np.maximum(0.05, 1 + 0.25 * rng.normal(size=n))
    g = g / g.max()
    s = etot / etot.max() * np.maximum(0.05, 1 + 0.3 * rng.normal(size=n))
    s = np.where(rng.random(n) < 0.2, -s, s)
    s = s / np.abs(s).max()
    return np.round(g, 6), np.round(s, 6)


def _token_keys(sh_ix, sh_iy, sh_k, readout):
    return (sh_ix * 1000 + sh_iy) * 100 + CHANNELS[readout][sh_k]


def shower_net(sh: dict, seed: int, ridx: int, readout: str) -> dict:
    """Per-shower network values (energy/angle predictions and the four per-cell maps) for one readout."""
    rng = np.random.default_rng([seed, 11, sh["sid"], ridx])
    se, sa, _ = READOUT_PARAMS[readout]
    out = {"e_pred": sh["p"] * math.exp(rng.normal(0, se)), "a_pred": sh["theta"] + rng.normal(0, sa)}
    key = _token_keys(sh["ix"], sh["iy"], sh["k"], readout)
    _, inv = np.unique(key, return_inverse=True)
    etok = np.bincount(inv, weights=sh["E"])
    for name in ("e", "a"):
        g, s = _maps(rng, etok)
        out[name + "_gc"], out[name + "_sc"] = g[inv], s[inv]
    return out


# ------------------------------------------------------------------------------------------------ pairs --

def _f32(a):
    return (np.asarray(a, dtype=np.float64).astype(np.float32) + np.float32(0.0)).astype(np.float32)


def build_pair(event: int, pid: int, A: dict, B: dict, seed: int, net_cache: dict) -> dict:
    """All columns of one pair: ``common`` (readout independent) and ``net[readout]`` arrays, sorted by the key."""
    nA, nB = A["E"].size, B["E"].size
    cat = lambda f: np.concatenate([A[f], B[f]])  # noqa: E731
    cid, ix, iy, k, E = cat("cid"), cat("ix"), cat("iy"), cat("k"), cat("E")
    orig = np.r_[np.zeros(nA, np.int64), np.ones(nB, np.int64)]
    order = np.lexsort((cid, orig))
    cid, ix, iy, k, E, orig = cid[order], ix[order], iy[order], k[order], E[order], orig[order]
    isA = orig == 0
    x = XL[ix]
    y = YL[iy]
    z = ZL[k]
    # overlap class
    uc, inv = np.unique(cid, return_inverse=True)
    ea = np.bincount(inv, weights=np.where(isA, E, 0.0))
    eb = np.bincount(inv, weights=np.where(isA, 0.0, E))
    shared = (ea > 0) & (eb > 0)
    f = np.minimum(ea, eb)[shared].sum() / min(A["E"].sum(), B["E"].sum())
    overlap = 10 * min(4, int(math.floor(10 * f)))
    seg_true = (ea / (ea + eb))[inv]
    common = {"event_number": np.full(E.size, event, np.int32), "overlap": np.full(E.size, overlap, np.int16),
              "cellID": cid, "x": x, "y": y, "z": z, "energy": E,
              "particle_origin": np.where(isA, "A", "B")}
    for sh, s in ((A, "A"), (B, "B")):
        common[f"incoming_momentum_{s}"] = np.full(E.size, sh["p"], np.float32)
        common[f"incoming_theta_{s}"] = np.full(E.size, sh["theta"], np.float32)
        common[f"incoming_phi_{s}"] = np.full(E.size, sh["phi"], np.float32)
    # centroids
    cents, p0s = {}, {}
    for sh, s, m in ((A, "A", isA), (B, "B", ~isA)):
        w = E[m]
        xs, ys, zs = x[m].astype(np.float64), y[m].astype(np.float64), z[m].astype(np.float64)
        cents[s] = np.array([(xs * w).sum(), (ys * w).sum(), (zs * w).sum()]) / w.sum()
        first = zs == zs.min()
        p0s[s] = (np.average(xs[first], weights=w[first]), np.average(ys[first], weights=w[first]), zs.min())
    frames = {"": {s: cents[s] for s in "AB"}, "_trans": {}, "_local": {}}
    for sh, s in ((A, "A"), (B, "B")):
        c = cents[s]
        tr, lo = schema.rebuild_frames(c[0], c[1], c[2], p0s[s], sh["theta"], sh["phi"])
        frames["_trans"][s], frames["_local"][s] = np.array(tr), np.array(lo)
    for suf, d in frames.items():
        for s in "AB":
            for a, v in zip("xyz", d[s]):
                common[f"centroid_{s}_{a}{suf}"] = np.full(E.size, v, np.float32)
        common[f"centroid_AB_distance{suf}"] = np.full(E.size, np.linalg.norm(d["A"] - d["B"]), np.float32)
    for c in list(common):
        if common[c].dtype == np.float32:
            common[c] = common[c] + np.float32(0.0)
    # network columns
    net = {}
    for ridx, r in enumerate(READOUT_NAMES):
        sA = net_cache.setdefault((A["sid"], r), shower_net(A, seed, ridx, r))
        sB = net_cache.setdefault((B["sid"], r), shower_net(B, seed, ridx, r))
        rng = np.random.default_rng([seed, 13, pid, ridx])
        _, _, fr = READOUT_PARAMS[r]
        key = _token_keys(ix, iy, k, r)
        _, tinv = np.unique(key, return_inverse=True)
        ta = np.bincount(tinv, weights=np.where(isA, E, 0.0))
        tb = np.bincount(tinv, weights=np.where(isA, 0.0, E))
        share = ta / (ta + tb)
        seg_pred = np.clip(share + rng.normal(0, 0.04 * fr, share.size), 0, 1)[tinv]
        sg, ss = _maps(rng, ta + tb)
        d = {"segmentation_absolute_true": seg_true, "segmentation_absolute_pred": seg_pred,
             "segmentation_absolute_gradcam": sg[tinv], "segmentation_absolute_shapcam": ss[tinv]}
        sel = lambda a, b: np.concatenate([a, b])[order]  # noqa: E731
        d["energy_absolute_true"] = np.where(isA, A["p"], B["p"])
        d["angle_absolute_true"] = np.where(isA, A["theta"], B["theta"])
        d["energy_absolute_pred"] = np.where(isA, sA["e_pred"], sB["e_pred"])
        d["angle_absolute_pred"] = np.where(isA, sA["a_pred"], sB["a_pred"])
        d["energy_absolute_gradcam"] = sel(sA["e_gc"], sB["e_gc"])
        d["energy_absolute_shapcam"] = sel(sA["e_sc"], sB["e_sc"])
        d["angle_absolute_gradcam"] = sel(sA["a_gc"], sB["a_gc"])
        d["angle_absolute_shapcam"] = sel(sA["a_sc"], sB["a_sc"])
        net[r] = {c: _f32(v) for c, v in d.items()}
    return {"event": event, "rows": E.size, "common": common, "net": net}


def _sep(rng) -> float:
    u = rng.random()
    if u < 0.30:
        return rng.uniform(0, 100)
    if u < 0.50:
        return rng.uniform(100, 500)
    if u < 0.65:
        return rng.uniform(500, 900)
    if u < 0.80:
        return rng.uniform(900, 1100)
    return rng.uniform(1100, 2400)


def _entry(rng):
    r = math.sqrt(rng.uniform(300**2, 2100**2))
    a = rng.uniform(0, 2 * math.pi)
    return r * math.cos(a), r * math.sin(a)


def _p(rng):
    return rng.uniform(0.05, 5.0) if rng.random() < 0.04 else rng.uniform(0.3, 80.0)


def make_species_pairs(species: str, sp_idx: int, n_pairs: int, seed: int) -> list[dict]:
    rng = np.random.default_rng([seed, 5, sp_idx])
    kind = "electron" if species == "electron" else "hadron"
    showers, pairs, net_cache = [], [], {}
    base = sp_idx * 1_000_000
    for i in range(n_pairs):
        event = i + 1
        if showers and rng.random() < 0.10:
            A = showers[int(rng.integers(len(showers)))]
        else:
            x0, y0 = _entry(rng)
            A = gen_shower(base + len(showers), kind, 80.0 if i == 0 else _p(rng), x0, y0, seed)
            A["x0"], A["y0"] = x0, y0
            showers.append(A)
        sep = _sep(rng)
        for _ in range(500):
            a = rng.uniform(0, 2 * math.pi)
            bx, by = A["x0"] + sep * math.cos(a), A["y0"] + sep * math.sin(a)
            if 300 < math.hypot(bx, by) < 2100:
                break
        else:
            bx, by = _entry(rng)
        B = gen_shower(base + len(showers), kind, _p(rng), bx, by, seed)
        B["x0"], B["y0"] = bx, by
        showers.append(B)
        pairs.append(build_pair(event, base + event, A, B, seed, net_cache))
    return pairs


# ------------------------------------------------------------------------------------------------ files --

_PA = {"int32": pa.int32(), "int16": pa.int16(), "int64": pa.int64(), "string": pa.string(),
       "double": pa.float64(), "float": pa.float32()}


def _arrow_schema():
    return pa.schema([pa.field(c, _PA[schema.arrow_type(c)]) for c in schema.COLUMNS])


def _table(pairs, readout, aschema):
    cols = []
    for c in schema.COLUMNS:
        t = aschema.field(c).type
        if c in schema.ZERO_COLUMNS:
            n = sum(p["rows"] for p in pairs)
            arr = np.zeros(n, np.float32)
        else:
            src = [p["common"][c] if c in p["common"] else p["net"][readout][c] for p in pairs]
            arr = np.concatenate(src)
        if t == pa.string():
            cols.append(pa.array(arr.astype(object), type=t))
        else:
            cols.append(pa.array(arr, type=t))
    return pa.Table.from_arrays(cols, schema=aschema)


def _conventions():
    return [
        "v3 test pairs: one row per hit of each shower; a cell hit by both is one 'A' and one 'B' row, no 'A+B' rows",
        "segmentation_absolute_pred: the network's A share of the hit's readout cell (tower x channel)",
        "segmentation_absolute_true: the true A share of the hit's 60-layer cell, E_A / (E_A + E_B)",
        "energy_absolute_pred and _true: predicted and true momentum (GeV/c) of the row's shower",
        "angle_absolute_pred and _true: predicted and true polar angle (rad) of the row's shower",
        "gradcam in [0, 1] and shapcam in [-1, 1], normalised per pair (segmentation) or per shower (energy, angle)",
        "a hit takes the value of its token (tower x channel)",
        "the local and trans network columns are 0",
        "overlap is the synthetic class 10*min(4, floor(10 f)), f the shared-cell energy over the smaller shower",
        "synthetic data from figures/ai4eic_2026/synth.py",
    ]


def write_tables(out_dir, species=("proton", "pion", "electron"), n_pairs=300, rows_per_part=None,
                 row_group_rows=4096, seed=42) -> dict:
    out_dir = Path(out_dir)
    aschema = _arrow_schema()
    result = {}
    for sp in species:
        sp_idx = schema.SPECIES.index(sp) if sp in schema.SPECIES else len(schema.SPECIES)
        pairs = make_species_pairs(sp, sp_idx, n_pairs, seed)
        total = sum(p["rows"] for p in pairs)
        limit = rows_per_part or max(1, -(-total // 3))
        parts, cur, cur_rows = [], [], 0
        for p in pairs:
            if cur and cur_rows + p["rows"] > limit:
                parts.append(cur)
                cur, cur_rows = [], 0
            cur.append(p)
            cur_rows += p["rows"]
        if cur:
            parts.append(cur)
        for r, widths in schema.READOUTS.items():
            d = out_dir / schema.table_dir_name(sp, r)
            d.mkdir(parents=True, exist_ok=True)
            meta = []
            for i, grp in enumerate(parts):
                name = f"part-{i:05d}.parquet"
                path = d / name
                pq.write_table(_table(grp, r, aschema), path, compression="zstd", compression_level=3,
                               row_group_size=row_group_rows)
                meta.append({"file": name, "rows": sum(p["rows"] for p in grp), "event_min": grp[0]["event"],
                             "event_max": grp[-1]["event"], "bytes": path.stat().st_size,
                             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
            manifest = {
                "schema": schema.SCHEMA_NAME, "schema_version": schema.SCHEMA_VERSION, "synthetic": True,
                "columns": [{"name": c, "type": schema.arrow_type(c), "encoding": "plain"} for c in schema.COLUMNS],
                "sort_key": list(schema.SORT_KEY), "rows": total, "events": len(pairs), "parts": meta,
                "readout": {"name": r, "layers_per_channel": list(widths)},
                "conventions": _conventions(), "checks": {},
                "tool": {"name": TOOL_NAME, "version": TOOL_VERSION}, "created": CREATED,
            }
            (d / schema.MANIFEST_NAME).write_text(json.dumps(manifest, indent=1))
            result[(sp, r)] = d
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--species", nargs="+", default=["proton", "pion", "electron"])
    ap.add_argument("--pairs", type=int, default=300)
    ap.add_argument("--rows-per-part", type=int, default=None)
    ap.add_argument("--row-group-rows", type=int, default=4096)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    res = write_tables(a.out, a.species, a.pairs, a.rows_per_part, a.row_group_rows, a.seed)
    for (sp, r), d in res.items():
        print(d)
    return 0


if __name__ == "__main__":
    sys.exit(main())
