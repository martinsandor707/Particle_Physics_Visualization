"""Tests of the server extraction (extract.py and ai4eic/source, lattice, chunk, accum_*) on synthetic tables."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import extract  # noqa: E402
import synth  # noqa: E402
from ai4eic import accum_oracle, aggregates, lattice, schema, source  # noqa: E402

READOUTS = ("60", "hw1", "epic7")
SPECIES = "proton"


# -------------------------------------------------------------------------------------------------- helpers --

def read_rows(table_dir: Path) -> pa.Table:
    man = json.loads((table_dir / schema.MANIFEST_NAME).read_text())
    return pa.concat_tables([pq.read_table(table_dir / p["file"]) for p in man["parts"]])


def write_table(t: pa.Table, src_dir: Path, dst_dir: Path, *, part_events=None) -> None:
    """Write ``t`` as a dataset folder at ``dst_dir`` with ``src_dir``'s manifest, parts cut before ``part_events``."""
    man = json.loads((src_dir / schema.MANIFEST_NAME).read_text())
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True)
    ev = t["event_number"].to_numpy()
    if part_events is None:
        part_events = [p["event_min"] for p in man["parts"]][1:]
    cuts = [0] + [int(np.searchsorted(ev, e, side="left")) for e in part_events] + [len(ev)]
    meta = []
    for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
        name = f"part-{i:05d}.parquet"
        pq.write_table(t.slice(a, b - a), dst_dir / name, compression="zstd", row_group_size=2500)
        data = (dst_dir / name).read_bytes()
        meta.append({"file": name, "rows": b - a, "event_min": int(ev[a]), "event_max": int(ev[b - 1]),
                     "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    man["parts"] = meta
    man["rows"] = t.num_rows
    (dst_dir / schema.MANIFEST_NAME).write_text(json.dumps(man, indent=1))


def copy_species(src_root: Path, dst_root: Path, species: str = SPECIES) -> Path:
    for r in READOUTS:
        name = schema.table_dir_name(species, r)
        shutil.copytree(src_root / name, dst_root / name)
    return dst_root


def run(root: Path, out: Path, *, batch_rows=10**9, limit_pairs=None, readouts=READOUTS, examples=2):
    info = extract.run_species(root, out, SPECIES, readouts, batch_rows=batch_rows, limit_pairs=limit_pairs,
                               threads=2, memory_limit=None, temp_dir=None, verify=True, n_examples=examples,
                               seed=42, oracle_block=97, sample_pairs=0)
    load = lambda n: dict(np.load(out / SPECIES / f"{n}.npz"))  # noqa: E731
    return info, {n: load(n) for n in ("showers", "pairs", "oracle", "attention")}


def assert_same(a: dict, b: dict, *, rtol=0.0, label=""):
    assert sorted(a) == sorted(b), label
    for k in a:
        x, y = a[k], b[k]
        assert x.shape == y.shape and x.dtype == y.dtype, (label, k)
        if rtol and np.issubdtype(x.dtype, np.floating):
            np.testing.assert_allclose(x, y, rtol=rtol, atol=1e-300, equal_nan=True, err_msg=f"{label} {k}")
        else:
            np.testing.assert_array_equal(x, y, err_msg=f"{label} {k}")


# ------------------------------------------------------------------------------------------------- fixtures --

@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    out = tmp_path_factory.mktemp("synth_extract")
    synth.write_tables(out, species=(SPECIES,), n_pairs=40, rows_per_part=20000, row_group_rows=3000)
    return out


@pytest.fixture(scope="module")
def baseline(tables, tmp_path_factory):
    return run(tables, tmp_path_factory.mktemp("agg_base"))


# ------------------------------------------------------------------------------------------------- lattice --

def test_lattice_from_parts(tables):
    t = source.read_table(tables, SPECIES, "60")
    lat = lattice.from_parts([p.path for p in t.parts], {r: schema.READOUTS[r] for r in READOUTS})
    rows = read_rows(t.path)
    z = rows["z"].to_numpy()
    k = lat.layer_of_z(z)
    np.testing.assert_array_equal(lat.layer_z[k], z.astype(np.float64))
    # within a shower the rows are sorted by z: its layers never decrease
    ev = rows["event_number"].to_numpy()
    slot = (ev - ev.min()) * 2 + pc.equal(rows["particle_origin"], "B").to_numpy(zero_copy_only=False)
    same = slot[1:] == slot[:-1]
    assert np.all(np.diff(k.astype(int))[same] >= 0)
    tw = lat.tower_of(rows["x"].to_numpy(), rows["y"].to_numpy())
    np.testing.assert_array_equal(lat.tower_x[tw], rows["x"].to_numpy())
    np.testing.assert_array_equal(lat.tower_y[tw], rows["y"].to_numpy())
    # a channel's depth is the mean of its layers' stored z
    zc = lat.channel_z("hw1")
    assert zc.size == 13
    assert zc[0] == pytest.approx(lat.layer_z[:3].mean()) and zc[-1] == pytest.approx(lat.layer_z[-8:].mean())
    assert np.all(np.diff(lat.layer_channel_z("epic7")) >= 0)
    with pytest.raises(ValueError, match="outside the lattice"):
        lat.layer_of_z(np.array([schema.Z_FIRST_MM + 1.0], np.float32))
    with pytest.raises(ValueError, match="off the layer grid"):
        lattice.build(np.array([schema.Z_FIRST_MM + 3.0], np.float32), np.zeros(1), np.zeros(1))


# ---------------------------------------------------------------------------------------------- the stream --

def test_extract_writes_everything_and_passes_its_checks(baseline, tables):
    info, agg = baseline
    assert info["checks_failed"] == []
    assert info["pairs"] == 40 and not info["limited"]
    sh, pr = agg["showers"], agg["pairs"]
    assert sh["event"].size == 80 and pr["event"].size == 40
    np.testing.assert_array_equal(sh["event"][0::2], pr["event"])
    np.testing.assert_array_equal(sh["origin"], np.tile([0, 1], 40))
    # Ê_A + Ê_B = E_tot, per readout
    for r in READOUTS:
        tot = sh[f"e_split__{r}"][0::2] + sh[f"e_split__{r}"][1::2]
        np.testing.assert_allclose(tot, pr["e_tot"], rtol=1e-12)
    np.testing.assert_allclose(sh["e_vis"][0::2] + sh["e_vis"][1::2], pr["e_tot"], rtol=1e-12)
    # the truth the rows carry
    rows = read_rows(tables / schema.table_dir_name(SPECIES, "60"))
    ev = rows["event_number"].to_numpy()
    is_b = pc.equal(rows["particle_origin"], "B").to_numpy(zero_copy_only=False)
    e = rows["energy"].to_numpy()
    for i in (0, 7, 39):
        m = ev == pr["event"][i]
        assert pr["e_tot"][i] == pytest.approx(e[m].sum(), rel=1e-12)
        assert sh["e_vis"][2 * i + 1] == pytest.approx(e[m & is_b].sum(), rel=1e-12)
        assert pr["n_rows"][i] == m.sum()
        p_a = rows["incoming_momentum_A"].to_numpy()[m][0]
        assert sh["p"][2 * i] == p_a
    assert np.all(np.isin(pr["smaller"], (0, 1)))
    assert np.all(pr["smaller"] == (sh["e_vis"][1::2] < sh["e_vis"][0::2]))
    # every check's verdict is recorded
    assert info["checks"]["showers.max_abs_energy_true_minus_p_gev"]["ok"] is True


def test_results_do_not_depend_on_the_chunk_size(tables, baseline, tmp_path):
    _, base = baseline
    for batch in (1000, 7777):          # 1000 rows is shorter than every proton pair: the carry grows a chunk
        info, agg = run(tables, tmp_path / str(batch), batch_rows=batch)
        assert info["chunks"] > 5
        for name in ("showers", "pairs"):
            assert_same(agg[name], base[name], label=f"{name} batch {batch}")
        assert_same(agg["oracle"], base["oracle"], rtol=1e-12, label=f"oracle batch {batch}")
        assert_same(agg["attention"], base["attention"], rtol=1e-12, label=f"attention batch {batch}")


def test_readouts_with_different_part_splits_are_streamed_row_for_row(tables, baseline, tmp_path):
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "hw1")
    t = read_rows(d)
    write_table(t, d, d, part_events=[5, 6, 23, 31])
    assert len(json.loads((d / schema.MANIFEST_NAME).read_text())["parts"]) == 5
    _, agg = run(root, tmp_path / "agg", batch_rows=4321)
    for name in ("showers", "pairs"):
        assert_same(agg[name], baseline[1][name], label=name)


def test_limit_pairs_keeps_the_first_pairs(tables, baseline, tmp_path):
    info, agg = run(tables, tmp_path / "agg", batch_rows=5000, limit_pairs=17)
    assert info["pairs"] == 17 and info["limited"]
    _, base = baseline
    for k, v in agg["showers"].items():
        np.testing.assert_array_equal(v, base["showers"][k][:34], err_msg=k)
    for k, v in agg["pairs"].items():
        np.testing.assert_array_equal(v, base["pairs"][k][:17], err_msg=k)
    assert int(agg["oracle"]["M"].sum()) == 17


# ------------------------------------------------------------------------------------------------ refusals --

def test_a_misaligned_readout_is_refused(tables, tmp_path):
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "epic7")
    t = read_rows(d)
    cid = t["cellID"].to_numpy().copy()
    cid[12345] += 1
    t = t.set_column(t.schema.get_field_index("cellID"), "cellID", pa.array(cid, pa.int64()))
    write_table(t, d, d)
    with pytest.raises(source.MisalignedReadouts, match="row 12345: cellID"):
        run(root, tmp_path / "agg", batch_rows=6000)


def test_manifests_that_disagree_are_refused_before_reading(tables, tmp_path):
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "hw1")
    t = read_rows(d)
    write_table(t.slice(0, t.num_rows - 50), d, d)
    with pytest.raises(source.MisalignedReadouts, match="rows"):
        run(root, tmp_path / "agg")


@pytest.mark.parametrize("fault, match", [
    ("widths", "layers_per_channel"), ("missing_part", "listed but missing"), ("columns", "columns differ"),
    ("schema", "schema"),
])
def test_manifest_refusals(tables, tmp_path, fault, match):
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "hw1")
    mp = d / schema.MANIFEST_NAME
    man = json.loads(mp.read_text())
    if fault == "widths":
        man["readout"]["layers_per_channel"] = [5] * 12
    elif fault == "missing_part":
        (d / man["parts"][-1]["file"]).unlink()
    elif fault == "columns":
        man["columns"] = man["columns"][:-1]
    else:
        man["schema_version"] = 3
    mp.write_text(json.dumps(man))
    with pytest.raises(source.SourceError, match=match):
        source.read_table(root, SPECIES, "hw1")


def test_cli_exit_codes(tables, tmp_path):
    assert extract.main(["--root", str(tmp_path / "nowhere"), "--out", str(tmp_path / "a"), "--species", SPECIES,
                         "--sample-pairs", "0"]) == 1
    assert extract.main(["--root", str(tables), "--out", str(tmp_path / "b"), "--species", SPECIES,
                         "--sample-pairs", "0", "--threads", "2"]) == 0
    prov = json.loads((tmp_path / "b" / "provenance.json").read_text())
    assert prov["species"][SPECIES]["pairs"] == 40
    assert prov["species"][SPECIES]["tables"]["hw1"]["widths"] == list(schema.READOUTS["hw1"])
    assert (tmp_path / "b" / "extract.log").read_text().count("40 pairs") >= 1
    assert extract.main(["--root", str(tables), "--out", str(tmp_path / "c"), "--readouts", "hw1"]) == 2


# ------------------------------------------------------------------------------------------- the quantities --

def test_s_equal_t_gives_no_split_error(tables, tmp_path):
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "60")
    t = read_rows(d)
    i = t.schema.get_field_index("segmentation_absolute_pred")
    t = t.set_column(i, "segmentation_absolute_pred", t["segmentation_absolute_true"])
    write_table(t, d, d)
    info, agg = run(root, tmp_path / "agg")
    sh, pr = agg["showers"], agg["pairs"]
    np.testing.assert_array_equal(pr["sae__60"], 0.0)
    np.testing.assert_array_equal(sh["e_split__60"], sh["e_true_share"])
    np.testing.assert_allclose(sh["e_split__60"], sh["e_vis"], rtol=1e-6)
    for a in "xyz":
        np.testing.assert_allclose(sh[f"c_split_{a}__60"], sh[f"c_true_{a}"], atol=1e-3)
        np.testing.assert_allclose(sh[f"c_true_{a}"], sh[f"c_stored_{a}"], atol=1e-3)
    assert np.all(pr["sae__hw1"] > 0)


def test_split_centroid_uses_the_channel_depth(tables, baseline):
    """The 13- and 7-channel centroids' depth is a weighted mean of channel centres, the 60-layer one of layer z."""
    _, agg = baseline
    sh = agg["showers"]
    t = source.read_table(tables, SPECIES, "60")
    lat = lattice.from_parts([p.path for p in t.parts], {r: schema.READOUTS[r] for r in READOUTS})
    rows = read_rows(t.path)
    ev = rows["event_number"].to_numpy()
    e = rows["energy"].to_numpy()
    k = lat.layer_of_z(rows["z"].to_numpy())
    hw1 = read_rows(tables / schema.table_dir_name(SPECIES, "hw1"))
    s = hw1["segmentation_absolute_pred"].to_numpy().astype(np.float64)
    for i in (3, 21):
        m = ev == sh["event"][2 * i]
        w = e[m] * s[m]
        zc = lat.layer_channel_z("hw1")[k[m]]
        assert sh["c_split_z__hw1"][2 * i] == pytest.approx((w * zc).sum() / w.sum(), abs=1e-3)
        wb = e[m] * (1 - s[m])
        x = rows["x"].to_numpy()[m]
        assert sh["c_split_x__hw1"][2 * i + 1] == pytest.approx((wb * x).sum() / wb.sum(), abs=1e-3)


def test_oracle_matches_a_brute_force(tables, baseline):
    """W against a per-pair loop over every tower (shared or not) and every interval."""
    _, agg = baseline
    o, pr = agg["oracle"], agg["pairs"]
    rows = read_rows(tables / schema.table_dir_name(SPECIES, "60"))
    t = source.read_table(tables, SPECIES, "60")
    lat = lattice.from_parts([p.path for p in t.parts])
    ev = rows["event_number"].to_numpy()
    is_b = pc.equal(rows["particle_origin"], "B").to_numpy(zero_copy_only=False)
    e = rows["energy"].to_numpy()
    k = lat.layer_of_z(rows["z"].to_numpy())
    tw = lat.tower_of(rows["x"].to_numpy(), rows["y"].to_numpy())
    L = lat.n_layers
    n_class = len(schema.D_EDGES_MM) - 1
    G = accum_oracle.N_GROUPS
    W = np.zeros((n_class + 1, L + 1, L + 1))
    Wt = np.zeros((n_class + 1, G, L + 1, L + 1))
    Mt = np.zeros((n_class + 1, G), np.int64)
    lft = np.zeros((n_class + 1, G, L))
    iu = np.triu_indices(L + 1, k=1)
    sh = agg["showers"]
    sgroup = accum_oracle.shower_group(aggregates.key_bits(sh["p"], sh["theta"], sh["phi"]))
    for i, event in enumerate(pr["event"]):
        m = ev == event
        towers, tinv = np.unique(tw[m], return_inverse=True)
        pa_ = np.zeros((towers.size, L))
        pb_ = np.zeros((towers.size, L))
        np.add.at(pa_, (tinv[~is_b[m]], k[m][~is_b[m]]), e[m][~is_b[m]])
        np.add.at(pb_, (tinv[is_b[m]], k[m][is_b[m]]), e[m][is_b[m]])
        etot = e[m].sum()
        c = pr["d_class"][i] if pr["d_class"][i] >= 0 else n_class
        Wp = np.zeros((L + 1, L + 1))
        for a, b in zip(*iu):
            Wp[a, b] = np.minimum(pa_[:, a:b].sum(1), pb_[:, a:b].sum(1)).sum() / etot
        W[c] += Wp
        lf = np.bincount(k[m], weights=e[m], minlength=L)[:L] / etot
        for g in {int(sgroup[2 * i]), int(sgroup[2 * i + 1])}:     # every shower group the pair touches, once
            Wt[c, g] += Wp
            Mt[c, g] += 1
            lft[c, g] += lf
        # the direct per-pair O60 and O1
        assert pr["o60"][i] == pytest.approx(np.minimum(pa_, pb_).sum() / etot, rel=1e-12, abs=1e-15)
        assert pr["o1"][i] == pytest.approx(np.minimum(pa_.sum(1), pb_.sum(1)).sum() / etot, rel=1e-12, abs=1e-15)
        assert pr["n_shared_towers"][i] == np.count_nonzero((pa_.sum(1) > 0) & (pb_.sum(1) > 0))
    np.testing.assert_allclose(o["W"], W, rtol=1e-10, atol=1e-14)
    assert np.all(np.tril(o["W"]) == 0)
    # the shower groups: every pair in each group one of its showers hashes to, once per group
    np.testing.assert_allclose(o["W_touch_groups"], Wt, rtol=1e-10, atol=1e-14)
    np.testing.assert_array_equal(o["M_touch_groups"], Mt)
    np.testing.assert_allclose(o["layer_frac_sum_touch_groups"], lft, rtol=1e-10, atol=1e-14)
    two = sgroup[0::2] != sgroup[1::2]
    assert two.any()
    np.testing.assert_array_equal(o["M_touch_groups"].sum(axis=1), o["M"] + o["pairs_in_two_shower_groups"])
    np.testing.assert_array_equal(o["M"], np.bincount(np.where(pr["d_class"] < 0, n_class, pr["d_class"]),
                                                      minlength=n_class + 1))
    np.testing.assert_allclose(o["o60_from_w"], o["o60_direct_sum"], rtol=1e-12, atol=1e-15)
    # W is superadditive, so eta of every partition lies in [0, 1]
    from ai4eic import partitions
    Wt = o["W"].sum(0)
    for widths in (schema.READOUTS["hw1"], schema.READOUTS["epic7"]):
        assert 0.0 <= partitions.eta(Wt, widths) <= 1.0
    assert o["layer_frac_sum"].sum() == pytest.approx(40.0, rel=1e-12)


def test_interval_minima_small_case():
    pa_ = np.array([[1.0, 0.0, 2.0]])
    pb_ = np.array([[0.5, 3.0, 0.0]])
    m = accum_oracle.interval_minima(pa_, pb_)[0]
    assert m[0, 1] == 0.5 and m[1, 2] == 0.0 and m[2, 3] == 0.0
    assert m[0, 2] == 1.0 and m[1, 3] == 2.0 and m[0, 3] == 3.0


def test_attention_counts_each_token_once(tables, baseline):
    _, agg = baseline
    a, sh = agg["attention"], agg["showers"]
    rows = read_rows(tables / schema.table_dir_name(SPECIES, "hw1"))
    t60 = read_rows(tables / schema.table_dir_name(SPECIES, "60"))
    lat = lattice.from_parts([p.path for p in source.read_table(tables, SPECIES, "60").parts])
    k = lat.layer_of_z(t60["z"].to_numpy())
    tw = lat.tower_of(t60["x"].to_numpy(), t60["y"].to_numpy())
    ev = t60["event_number"].to_numpy()
    is_b = pc.equal(t60["particle_origin"], "B").to_numpy(zero_copy_only=False)
    chan = lattice.channel_of_layer(schema.READOUTS["hw1"])[k]
    p = np.where(is_b, t60["incoming_momentum_B"].to_numpy(), t60["incoming_momentum_A"].to_numpy())
    b = schema.p_bin(p, 10.0)
    tokens = np.unique(np.stack([ev, is_b, tw, chan, b]), axis=1)
    n_tok = np.zeros((8, 13))
    np.add.at(n_tok, (tokens[4], tokens[3]), 1)
    np.testing.assert_array_equal(a["energy__n_tokens__hw1"], n_tok)
    sc = rows["energy_absolute_shapcam"].to_numpy()
    key = np.stack([ev, is_b, tw, chan])
    _, first = np.unique(key, axis=1, return_index=True)
    exp = np.zeros((8, 13))
    np.add.at(exp, (b[first], chan[first]), np.abs(sc[first].astype(np.float64)))
    np.testing.assert_allclose(a["energy__abs_shap__hw1"], exp, rtol=1e-12)
    np.testing.assert_allclose(a["energy__pos_shap__hw1"] - a["energy__neg_shap__hw1"],
                               _signed(b, chan, sc, first), rtol=1e-9, atol=1e-9)
    assert a["energy_layer"].sum() == pytest.approx(sh["e_vis"].sum(), rel=1e-12)
    assert a["n_showers"].sum() == np.count_nonzero(sh["n_cells"] > 0)
    # examples: at most two per bin, each with its own rows
    assert a["ex_event"].size <= 2 * 8
    for i in range(a["ex_event"].size):
        m = a["ex_index"] == i
        sel = (ev == a["ex_event"][i]) & (is_b == bool(a["ex_origin"][i]))
        assert m.sum() == sel.sum()
        np.testing.assert_array_equal(a["ex_row_energy"][m], t60["energy"].to_numpy()[sel])


def _signed(b, chan, sc, first):
    out = np.zeros((8, 13))
    np.add.at(out, (b[first], chan[first]), sc[first].astype(np.float64))
    return out


def test_examples_do_not_depend_on_the_chunk_size(tables, tmp_path):
    _, a1 = run(tables, tmp_path / "a", batch_rows=3000, examples=3)
    _, a2 = run(tables, tmp_path / "b", batch_rows=10**9, examples=3)
    for k in ("ex_event", "ex_origin", "ex_index", "ex_row_energy"):
        np.testing.assert_array_equal(a1["attention"][k], a2["attention"][k])


# ------------------------------------------------------------------------------------- slide 11's sample --

def test_extract_writes_the_dashboard_sample(tables, tmp_path):
    info = extract.run_species(tables, tmp_path, SPECIES, READOUTS, batch_rows=10**9, limit_pairs=None, threads=2,
                               memory_limit=None, temp_dir=None, verify=False, n_examples=1, seed=42,
                               oracle_block=500, sample_pairs=4)
    s = info["sample"]
    assert "refused" not in s and info["checks_failed"] == []
    assert s["classes"]["far"]["selected"] == 4 and s["classes"]["close"]["selected"] == 4
    path = tmp_path / SPECIES / "dashboard_sample.parquet"
    assert path.is_file() and s["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    t = pq.read_table(path)
    assert t.num_columns == 69 and np.unique(t["event_number"].to_numpy()).size == 8


def test_a_limited_run_samples_only_the_pairs_it_streamed(tables, tmp_path):
    info = extract.run_species(tables, tmp_path, SPECIES, READOUTS, batch_rows=5000, limit_pairs=17, threads=2,
                               memory_limit=None, temp_dir=None, verify=False, n_examples=1, seed=42,
                               oracle_block=500, sample_pairs=4)
    assert info["limited"] and info["pairs"] == 17
    s = info["sample"]
    assert "refused" not in s and s["limited_to_events"] == 17
    streamed = set(np.load(tmp_path / SPECIES / "pairs.npz")["event"].tolist())
    got = set(pq.read_table(tmp_path / SPECIES / "dashboard_sample.parquet")["event_number"].to_numpy().tolist())
    assert got and got <= streamed
    assert sum(c["available"] for c in s["classes"].values()) <= 17


def test_a_duckdb_error_in_the_sample_is_recorded_and_the_aggregates_stand(tables, tmp_path, monkeypatch):
    import duckdb

    from ai4eic import sample as smp

    def boom(*a, **k):
        raise duckdb.IOException("disk full (simulated)")

    monkeypatch.setattr(smp, "write_sample", boom)
    info = extract.run_species(tables, tmp_path, SPECIES, READOUTS, batch_rows=10**9, limit_pairs=None, threads=2,
                               memory_limit=None, temp_dir=None, verify=False, n_examples=1, seed=42,
                               oracle_block=500, sample_pairs=4)
    assert "IOException" in info["sample"]["refused"] and "sample" in info["checks_failed"]
    assert (tmp_path / SPECIES / "oracle.npz").is_file()


def test_a_refused_sample_is_recorded_and_the_aggregates_stand(tables, tmp_path):
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "60")
    t = read_rows(d)
    i = t.schema.get_field_index("angle_absolute_true")
    shifted = pc.add(t["angle_absolute_true"], pa.scalar(1e-3, pa.float32()))
    write_table(t.set_column(i, "angle_absolute_true", shifted), d, d)
    out = tmp_path / "agg"
    info = extract.run_species(root, out, SPECIES, READOUTS, batch_rows=10**9, limit_pairs=None, threads=2,
                               memory_limit=None, temp_dir=None, verify=False, n_examples=1, seed=42,
                               oracle_block=500, sample_pairs=4)
    assert "truth_theta" in info["sample"]["refused"]
    assert "sample" in info["checks_failed"]
    assert "showers.max_abs_angle_true_minus_theta_rad" in info["checks_failed"]
    assert not (out / SPECIES / "dashboard_sample.parquet").exists()
    assert (out / SPECIES / "showers.npz").is_file()


def test_oracle_groups_sum_to_the_totals_and_follow_the_event_hash(baseline):
    """The jackknife groups: W is the sum of W_groups, and each pair sits in the group its event number hashes to."""
    _, a = baseline
    o, pairs = a["oracle"], a["pairs"]
    G = accum_oracle.N_GROUPS
    assert int(o["n_groups"]) == G and o["W_groups"].shape[1] == G
    np.testing.assert_array_equal(o["W_groups"].sum(axis=1), o["W"])
    np.testing.assert_array_equal(o["M_groups"].sum(axis=1), o["M"])
    n_class = o["W"].shape[0] - 1
    cls = np.where(pairs["d_class"] < 0, n_class, pairs["d_class"]).astype(np.int64)
    want = np.bincount(cls * G + accum_oracle.pair_group(pairs["event"]), minlength=(n_class + 1) * G)
    np.testing.assert_array_equal(o["M_groups"].ravel(), want)
    assert o["W_groups"][o["M_groups"] == 0].sum() == 0.0
