"""Tests of synth.py: the synthetic tables must reproduce the real layout and invariants."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import synth  # noqa: E402
from ai4eic import schema  # noqa: E402

SPECIES = ("proton", "electron")
NET_ABS = [c for c in schema.COLUMNS if "_absolute_" in c]


@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    out = tmp_path_factory.mktemp("synth")
    res = synth.write_tables(out, species=SPECIES, n_pairs=60, rows_per_part=6000, row_group_rows=1000)
    return out, res


def load(d):
    man = json.loads((d / schema.MANIFEST_NAME).read_text())
    t = pa.concat_tables([pq.read_table(d / p["file"]) for p in man["parts"]])
    return man, {c: t[c].to_numpy(zero_copy_only=False) for c in t.column_names}, t


def test_layout_and_manifest(tables):
    out, res = tables
    assert len(res) == len(SPECIES) * 3
    for (sp, r), d in res.items():
        assert d.name == schema.table_dir_name(sp, r)
        man, cols, t = load(d)
        assert t.schema.names == list(schema.COLUMNS)
        for f in t.schema:
            assert str(f.type) == schema.arrow_type(f.name) and f.nullable
        assert man["schema"] == schema.SCHEMA_NAME and man["synthetic"] is True
        assert man["sort_key"] == list(schema.SORT_KEY)
        assert man["readout"]["layers_per_channel"] == list(schema.READOUTS[r])
        assert len(man["parts"]) >= 2
        assert sum(p["rows"] for p in man["parts"]) == man["rows"] == t.num_rows
        ev = cols["event_number"]
        assert man["events"] == len(np.unique(ev))
        for p in man["parts"]:
            f = d / p["file"]
            assert p["bytes"] == f.stat().st_size
            assert p["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()
            e = pq.read_table(f, columns=["event_number"])["event_number"].to_numpy()
            assert len(e) == p["rows"] and e.min() == p["event_min"] and e.max() == p["event_max"]
        mins = [p["event_min"] for p in man["parts"]]
        maxs = [p["event_max"] for p in man["parts"]]
        assert all(maxs[i] < mins[i + 1] for i in range(len(mins) - 1))   # whole pairs per part
        assert np.all(np.diff(ev) >= 0)
        # sorted by (event, origin, z, cellID)
        o = (cols["particle_origin"] == "B").astype(int)
        key = np.lexsort((cols["cellID"], cols["z"], o, ev))
        assert np.array_equal(key, np.arange(len(ev)))


def test_readouts_share_rows(tables):
    _, res = tables
    for sp in SPECIES:
        loaded = {r: load(res[(sp, r)]) for r in schema.READOUTS}
        ref_man, ref_cols, _ = loaded["60"]
        for r, (man, cols, _) in loaded.items():
            assert man["rows"] == ref_man["rows"] and man["events"] == ref_man["events"]
            assert [p["rows"] for p in man["parts"]] == [p["rows"] for p in ref_man["parts"]]
            for c in schema.COLUMNS:
                if c in NET_ABS:
                    continue
                assert np.array_equal(cols[c], ref_cols[c]), c
        assert not np.array_equal(loaded["60"][1]["energy_absolute_pred"], loaded["hw1"][1]["energy_absolute_pred"])
        assert np.array_equal(loaded["60"][1]["segmentation_absolute_true"],
                              loaded["epic7"][1]["segmentation_absolute_true"])


def pairs_of(cols):
    ev = cols["event_number"]
    idx = np.flatnonzero(np.r_[True, ev[1:] != ev[:-1], True])
    return [slice(idx[i], idx[i + 1]) for i in range(len(idx) - 1)]


def test_pair_invariants(tables):
    _, res = tables
    for sp in SPECIES:
        _, c, _ = load(res[(sp, "hw1")])
        assert (c["energy"] > 0).all()
        for sl in pairs_of(c):
            o = c["particle_origin"][sl]
            assert set(o) == {"A", "B"}
            E, x, y, z = (np.asarray(c[k][sl], np.float64) for k in ("energy", "x", "y", "z"))
            isA = o == "A"
            cents = {}
            for s, m in (("A", isA), ("B", ~isA)):
                cents[s] = np.array([np.average(v[m], weights=E[m]) for v in (x, y, z)])
                for a, v in zip("xyz", cents[s]):
                    assert abs(c[f"centroid_{s}_{a}"][sl][0] - v) <= 1e-3
                zm = z[m]
                first = m & (z == zm.min())
                p0 = (np.average(x[first], weights=E[first]), np.average(y[first], weights=E[first]), zm.min())
                th, ph = c[f"incoming_theta_{s}"][sl][0], c[f"incoming_phi_{s}"][sl][0]
                tr, lo = schema.rebuild_frames(*cents[s], p0, float(th), float(ph))
                for suf, vals in (("_trans", tr), ("_local", lo)):
                    for a, v in zip("xyz", vals):
                        assert abs(c[f"centroid_{s}_{a}{suf}"][sl][0] - v) <= 1e-3, (suf, a)
                cents[s + "t"], cents[s + "l"] = np.array(tr), np.array(lo)
            assert abs(c["centroid_AB_distance"][sl][0] - np.linalg.norm(cents["A"] - cents["B"])) <= 1e-3
            assert abs(c["centroid_AB_distance_trans"][sl][0] - np.linalg.norm(cents["At"] - cents["Bt"])) <= 1e-3
            assert abs(c["centroid_AB_distance_local"][sl][0] - np.linalg.norm(cents["Al"] - cents["Bl"])) <= 1e-3
            # truth columns
            for s, m in (("A", isA), ("B", ~isA)):
                assert (c["energy_absolute_true"][sl][m] == c[f"incoming_momentum_{s}"][sl][m]).all()
                assert (c["angle_absolute_true"][sl][m] == c[f"incoming_theta_{s}"][sl][m]).all()
                for k in ("energy_absolute_pred", "angle_absolute_pred"):
                    assert len(np.unique(c[k][sl][m])) == 1
            # segmentation truth
            cid = c["cellID"][sl]
            t = np.asarray(c["segmentation_absolute_true"][sl], np.float64)
            assert abs((E * t).sum() - E[isA].sum()) <= 1e-4 * E[isA].sum()
            for u in np.unique(cid):
                m = cid == u
                if m.sum() == 2:
                    assert t[m][0] == t[m][1]
            # maps
            assert np.max(c["segmentation_absolute_gradcam"][sl]) == 1.0
            assert np.abs(c["segmentation_absolute_shapcam"][sl]).max() == 1.0
            for k in ("energy", "angle"):
                for m in (isA, ~isA):
                    assert c[f"{k}_absolute_gradcam"][sl][m].max() == 1.0
                    assert np.abs(c[f"{k}_absolute_shapcam"][sl][m]).max() == 1.0
        for k in NET_ABS:
            if k.endswith("gradcam"):
                assert c[k].min() >= 0 and c[k].max() <= 1
            if k.endswith("shapcam"):
                assert c[k].min() >= -1 and c[k].max() <= 1
        for k in schema.ZERO_COLUMNS:
            assert not c[k].any()
        for k in schema.COLUMNS:
            if c[k].dtype == np.float32:
                assert not (np.signbit(c[k]) & (c[k] == 0)).any()


def test_seg_pred_constant_per_token(tables):
    _, res = tables
    for r in ("hw1", "epic7"):
        _, c, _ = load(res[("proton", r)])
        ch = synth.CHANNELS[r]
        zi = np.rint((c["z"] - schema.Z_FIRST_MM) / schema.LAYER_PITCH_MM).astype(int)
        cid = c["cellID"]
        tower = cid % 1000000
        for sl in pairs_of(c)[:15]:
            key = tower[sl] * 100 + ch[zi[sl]]
            for u in np.unique(key):
                m = key == u
                assert len(np.unique(c["segmentation_absolute_pred"][sl][m])) == 1
                assert len(np.unique(c["segmentation_absolute_gradcam"][sl][m])) == 1


def test_reused_showers_identical(tables):
    _, res = tables
    _, c, _ = load(res[("proton", "60")])
    seen = {}
    reused = 0
    for sl in pairs_of(c):
        for s in "AB":
            m = c["particle_origin"][sl] == s
            key = (c[f"incoming_momentum_{s}"][sl][0], c[f"incoming_theta_{s}"][sl][0])
            val = tuple(np.asarray(c[k][sl][m]).tobytes() for k in
                        ("cellID", "energy", "energy_absolute_pred", "angle_absolute_pred",
                         "energy_absolute_gradcam", "angle_absolute_shapcam"))
            if key in seen:
                reused += 1
                assert seen[key] == val
            seen[key] = val
    assert reused >= 1


def test_separation_mix_and_edges():
    pairs = synth.make_species_pairs("proton", 0, 150, 42)
    d = np.array([p["common"]["centroid_AB_distance"][0] for p in pairs])
    share = 0
    for p in pairs:
        if p["common"]["centroid_AB_distance"][0] < 100:
            cid, o = p["common"]["cellID"], p["common"]["particle_origin"]
            if set(cid[o == "A"]) & set(cid[o == "B"]):
                share += 1
    assert share >= 1
    assert ((d > 900) & (d < 1100)).any() and (d > 1100).any() and ((d > 100) & (d < 500)).any()
    assert pairs[0]["common"]["incoming_momentum_A"][0] == 80.0
    ps = np.array([p["common"]["incoming_momentum_B"][0] for p in pairs])
    assert (ps < 5).any()
    assert {p["common"]["overlap"][0] for p in pairs} <= set(schema.OVERLAP_CLASSES)


def _digest(d):
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(Path(d).rglob("*")) if f.is_file()}


def test_deterministic(tmp_path):
    a = synth.write_tables(tmp_path / "a", species=("electron",), n_pairs=15, rows_per_part=1500)
    b = synth.write_tables(tmp_path / "b", species=("electron",), n_pairs=15, rows_per_part=1500)
    for k in a:
        assert _digest(a[k]) == _digest(b[k])


def test_cli(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "synth.py"), "--out", str(tmp_path / "o"), "--species", "pion",
                        "--pairs", "8"], capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "o" / "v3_pion_60" / schema.MANIFEST_NAME).exists()
