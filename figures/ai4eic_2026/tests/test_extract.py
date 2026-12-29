"""Tests of the server extraction (extract.py and ai4eic/source, lattice, chunk, accum_*) on synthetic tables."""

from __future__ import annotations

import dataclasses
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


def _shared_cells(t: pa.Table):
    """Row arrays of the 60-layer table and, per cell both showers of a pair hit, its A row and its B row."""
    ev = t["event_number"].to_numpy()
    is_b = pc.equal(t["particle_origin"], "B").to_numpy(zero_copy_only=False)
    cell = t["cellID"].to_numpy()
    order = np.lexsort((is_b, cell, ev))
    same = (ev[order][1:] == ev[order][:-1]) & (cell[order][1:] == cell[order][:-1])
    return ev, is_b, order[:-1][same], order[1:][same]          # A sorts before B within a cell


def test_the_true_share_check_takes_the_pairs_deposit_as_its_scale(tables, tmp_path):
    """t is the cell's A share stored as float32. Beside a large partner, a near-empty shower's own Σ E·t is off by
    far more than 1e-5 of its deposit (the v3 tables reached 1.1e-4), yet by under a float32 step of its pair's; a t
    that is really wrong is still caught."""
    key = "showers.max_true_share_deposit_minus_visible_over_pair_deposit"
    root = copy_species(tables, tmp_path / "t")
    d = root / schema.table_dir_name(SPECIES, "60")
    t = read_rows(d)
    ev, is_b, ia, ib = _shared_cells(t)
    e = t["energy"].to_numpy().astype(np.float32)
    # the pair whose shower B has the most of A's energy in its shared cells: B shrinks to a millionth
    pairs = np.unique(ev[ia])
    reach = [e[ia][ev[ia] == p].sum() / e[is_b & (ev == p)].sum() for p in pairs]
    pick = pairs[int(np.argmax(reach))]
    e = np.where(is_b & (ev == pick), (e.astype(np.float64) * 1e-6).astype(np.float32), e)
    seg = t["segmentation_absolute_true"].to_numpy().astype(np.float32)
    share = (e[ia].astype(np.float64) / (e[ia].astype(np.float64) + e[ib])).astype(np.float32)
    seg[ia], seg[ib] = share, share
    t = t.set_column(t.schema.get_field_index("energy"), "energy", pa.array(e, t.schema.field("energy").type))
    t = t.set_column(t.schema.get_field_index("segmentation_absolute_true"), "segmentation_absolute_true",
                     pa.array(seg, t.schema.field("segmentation_absolute_true").type))
    write_table(t, d, d)
    info, agg = run(root, tmp_path / "agg")
    sh, pr = agg["showers"], agg["pairs"]
    b = 2 * int(np.flatnonzero(pr["event"] == pick)[0]) + 1
    own = abs(sh["e_true_share"][b] - sh["e_vis"][b]) / sh["e_vis"][b]
    assert own > 1e-5, own                                  # the shower's own deposit is the wrong scale
    assert info["checks"][key]["ok"] is True and info["checks_failed"] == [], info["checks"][key]
    assert info["checks"][key]["value"] <= 2.0 ** -24

    # a t off by 1e-3 in the pair's largest shared cell is far beyond rounding
    other = pairs[pairs != pick][0]
    big = int(np.argmax(np.where(ev[ia] == other, e[ia] + e[ib], -1.0)))
    t0 = float(seg[ia[big]])
    seg[ia[big]] = seg[ib[big]] = np.float32(t0 - 1e-3 if t0 > 0.5 else t0 + 1e-3)
    t = t.set_column(t.schema.get_field_index("segmentation_absolute_true"), "segmentation_absolute_true",
                     pa.array(seg, t.schema.field("segmentation_absolute_true").type))
    write_table(t, d, d)
    info, _ = run(root, tmp_path / "agg_wrong")
    assert info["checks"][key]["ok"] is False and key in info["checks_failed"], info["checks"][key]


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


def unique_slots(sh: dict, readouts=READOUTS) -> np.ndarray:
    """F1's single showers (``aggregates.dedup``) that F8 counts: the first slot of each, with hits, p in range and
    a positive deposit."""
    vals = [sh["e_vis"]]
    for r in readouts:
        vals += [sh[f"p_hat__{r}"], sh[f"theta_hat__{r}"]]
    singles = aggregates.dedup(aggregates.key_bits(sh["p"], sh["theta"], sh["phi"]), vals)
    idx = singles.index
    ok = (sh["n_cells"][idx] > 0) & (schema.p_bin(sh["p"][idx], 10.0) >= 0) & (sh["e_vis"][idx] > 0)
    return idx[ok]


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
    # only each shower's first slot counts (F1's singles)
    u = unique_slots(sh)
    keep = np.isin(ev.astype(np.int64) * 2 + is_b, sh["event"][u].astype(np.int64) * 2 + u % 2)
    assert 0 < keep.sum() < keep.size, "the synthetic pairs must repeat some showers for this test to bite"
    chan = lattice.channel_of_layer(schema.READOUTS["hw1"])[k]
    p = np.where(is_b, t60["incoming_momentum_B"].to_numpy(), t60["incoming_momentum_A"].to_numpy())
    b = schema.p_bin(p, 10.0)
    tokens = np.unique(np.stack([ev, is_b, tw, chan, b])[:, keep], axis=1)
    n_tok = np.zeros((8, 13))
    np.add.at(n_tok, (tokens[4], tokens[3]), 1)
    np.testing.assert_array_equal(a["energy__n_tokens__hw1"], n_tok)
    sc = rows["energy_absolute_shapcam"].to_numpy()
    key = np.stack([ev, is_b, tw, chan])
    _, first = np.unique(key, axis=1, return_index=True)
    first = first[keep[first]]
    exp = np.zeros((8, 13))
    np.add.at(exp, (b[first], chan[first]), np.abs(sc[first].astype(np.float64)))
    np.testing.assert_allclose(a["energy__abs_shap__hw1"], exp, rtol=1e-12)
    np.testing.assert_allclose(a["energy__pos_shap__hw1"] - a["energy__neg_shap__hw1"],
                               _signed(b, chan, sc, first), rtol=1e-9, atol=1e-9)
    assert a["energy_layer"].sum() == pytest.approx(sh["e_vis"][u].sum(), rel=1e-12)
    np.testing.assert_array_equal(a["n_showers"], np.bincount(schema.p_bin(sh["p"][u], 10.0), minlength=8))
    # examples: at most two per bin, each with its own rows, each a counted shower
    assert a["ex_event"].size <= 2 * 8
    for i in range(a["ex_event"].size):
        m = a["ex_index"] == i
        sel = (ev == a["ex_event"][i]) & (is_b == bool(a["ex_origin"][i]))
        assert m.sum() == sel.sum()
        np.testing.assert_array_equal(a["ex_row_energy"][m], t60["energy"].to_numpy()[sel])
        assert np.any((sh["event"][u] == a["ex_event"][i]) & (u % 2 == a["ex_origin"][i]))


def _signed(b, chan, sc, first):
    out = np.zeros((8, 13))
    np.add.at(out, (b[first], chan[first]), sc[first].astype(np.float64))
    return out


def test_examples_do_not_depend_on_the_chunk_size(tables, tmp_path):
    _, a1 = run(tables, tmp_path / "a", batch_rows=3000, examples=3)
    _, a2 = run(tables, tmp_path / "b", batch_rows=10**9, examples=3)
    for k in ("ex_event", "ex_origin", "ex_index", "ex_row_energy"):
        np.testing.assert_array_equal(a1["attention"][k], a2["attention"][k])


# ----------------------------------------------------------------------------------------- F8's bands --

def test_band_masks_follow_the_energy_midpoints():
    from ai4eic import accum_attention as aa

    e = np.array([[0.0, 1.0, 1.0, 1.0, 1.0, 0.0], [0.0] * 6, [4.0, 0.0, 0.0, 0.0, 0.0, 0.0]])
    m = aa.band_masks(e)
    # midpoints 0, .125, .375, .625, .875, 1.0: front, front, middle, middle, end, end
    np.testing.assert_array_equal(m[0].argmax(axis=1), [0, 0, 1, 1, 2, 2])
    assert not m[1].any()
    # one populated channel holds the midpoint 0.5: the middle; the empty channels after it (midpoint 1) the end
    np.testing.assert_array_equal(m[2].argmax(axis=1), [1, 2, 2, 2, 2, 2])
    assert np.all(m[[0, 2]].sum(axis=2) == 1)


def test_depth_quantiles_interpolate_inside_the_layer():
    from ai4eic import accum_attention as aa

    e = np.array([[1.0, 1.0, 1.0, 1.0], [0.0, 2.0, 0.0, 0.0], [0.0] * 4])
    z = aa.depth_quantiles(e, np.array([0.0, 10.0, 20.0, 30.0]), 10.0, qs=(0.1, 0.25, 0.5, 0.9))
    np.testing.assert_allclose(z[0], [4.0, 10.0, 20.0, 36.0])
    np.testing.assert_allclose(z[1], [11.0, 12.5, 15.0, 19.0])
    assert np.all(np.isnan(z[2]))


def _shower_rows(t60, net, ev, origin):
    m = (t60["event_number"].to_numpy() == ev) & \
        (pc.equal(t60["particle_origin"], "B").to_numpy(zero_copy_only=False) == bool(origin))
    return m


def test_attention_groups_match_a_brute_force_per_shower(tables, baseline):
    """Every per-(bin, group) sum of F8, recomputed shower by shower from the rows."""
    from ai4eic import accum_attention as aa

    _, agg = baseline
    a, sh = agg["attention"], agg["showers"]
    t60 = read_rows(tables / schema.table_dir_name(SPECIES, "60"))
    nets = {r: read_rows(tables / schema.table_dir_name(SPECIES, r)) for r in READOUTS}
    lat = lattice.from_parts([p.path for p in source.read_table(tables, SPECIES, "60").parts])
    k_all = lat.layer_of_z(t60["z"].to_numpy())
    tw_all = lat.tower_of(t60["x"].to_numpy(), t60["y"].to_numpy())
    front = lat.layer_z - schema.SHIFT_Z_MM - 0.5 * schema.LAYER_PITCH_MM
    G = accum_oracle.N_GROUPS
    want = {"g_n": np.zeros((8, G)), "g_e_layer": np.zeros((8, G, 60)), "g_zq_sum": np.zeros((8, G, 5)),
            "g_e_band__hw1": np.zeros((8, G, 3)), "g_a_band__energy__abs_shap__hw1": np.zeros((8, G, 3)),
            "g_e_band_def__energy__abs_shap__hw1": np.zeros((8, G, 3)),
            "g_a_prof__angle__grad__60": np.zeros((8, G, 60)), "g_a_n__angle__neg_shap__epic7": np.zeros((8, G)),
            "g_a_band__angle__neg_shap__epic7": np.zeros((8, G, 3))}
    for s in unique_slots(sh):
        ev, origin = int(sh["event"][s]), int(s % 2)
        m = _shower_rows(t60, None, ev, origin)
        k, tw, e = k_all[m], tw_all[m], t60["energy"].to_numpy()[m]
        b = int(schema.p_bin(np.array([sh["p"][s]]), 10.0)[0])
        g = int(accum_oracle.shower_group(aggregates.key_bits([sh["p"][s]], [sh["theta"][s]], [sh["phi"][s]]))[0])
        e60 = np.bincount(k, weights=e, minlength=60)
        tot = e60.sum()
        want["g_n"][b, g] += 1
        want["g_e_layer"][b, g] += e60 / tot
        want["g_zq_sum"][b, g] += aa.depth_quantiles(e60[None], front, schema.LAYER_PITCH_MM)[0]

        def bands_of(e_r):
            cum = np.cumsum(e_r)
            mid = (cum - e_r / 2) / e_r.sum()
            return np.where(mid < 0.25, 0, np.where(mid > 0.75, 2, 1))

        def token_sums(r, col, f):
            chan = lattice.channel_of_layer(schema.READOUTS[r])[k]
            vals = nets[r][col].to_numpy()[m].astype(np.float64)
            _, first = np.unique(np.stack([tw, chan]), axis=1, return_index=True)
            return np.bincount(chan[first], weights=f(vals[first]), minlength=len(schema.READOUTS[r]))

        e_hw = np.bincount(lattice.channel_of_layer(schema.READOUTS["hw1"])[k], weights=e, minlength=13)
        band_hw = bands_of(e_hw)
        e_band_hw = np.bincount(band_hw, weights=e_hw, minlength=3) / tot
        want["g_e_band__hw1"][b, g] += e_band_hw
        A = token_sums("hw1", "energy_absolute_shapcam", np.abs)
        if A.sum() > 0:
            want["g_a_band__energy__abs_shap__hw1"][b, g] += np.bincount(band_hw, weights=A / A.sum(), minlength=3)
            want["g_e_band_def__energy__abs_shap__hw1"][b, g] += e_band_hw
        A = token_sums("60", "angle_absolute_gradcam", lambda v: v)
        if A.sum() > 0:
            want["g_a_prof__angle__grad__60"][b, g] += A / A.sum()
        e_ep = np.bincount(lattice.channel_of_layer(schema.READOUTS["epic7"])[k], weights=e, minlength=7)
        A = token_sums("epic7", "angle_absolute_shapcam", lambda v: np.maximum(-v, 0.0))
        if A.sum() > 0:
            want["g_a_n__angle__neg_shap__epic7"][b, g] += 1
            want["g_a_band__angle__neg_shap__epic7"][b, g] += np.bincount(bands_of(e_ep), weights=A / A.sum(),
                                                                          minlength=3)
    for key, w in want.items():
        np.testing.assert_allclose(a[key], w, rtol=1e-9, atol=1e-12, err_msg=key)
    assert want["g_a_band__energy__abs_shap__hw1"].sum() > 0 and want["g_n"].sum() == a["n_showers"].sum()
    # every shower's shares sum to one
    np.testing.assert_allclose(a["g_e_layer"].sum(axis=2), a["g_n"], rtol=1e-12)
    np.testing.assert_allclose(a["g_e_band__60"].sum(axis=2), a["g_n"], rtol=1e-12)


def test_attention_skips_the_repeats_of_a_shower(baseline):
    info, agg = baseline
    ck = info["checks"]
    a, sh = agg["attention"], agg["showers"]
    u = unique_slots(sh)
    assert ck["attention.unique_showers"]["value"] == u.size == a["n_showers"].sum()
    valid = (sh["n_cells"] > 0) & (schema.p_bin(sh["p"], 10.0) >= 0) & (sh["e_vis"] > 0)
    assert ck["attention.slots_repeating_a_shower"]["value"] == int(valid.sum()) - u.size > 0


# ------------------------------------------------------------------------------- a table in one file --

def single_file_root(tables: Path, dst: Path, *, swap=None) -> Path:
    """The synthetic tables as single Parquet files (row groups of 3000 rows); ``swap`` = (name, source readout)."""
    dst.mkdir(parents=True, exist_ok=True)
    for r in READOUTS:
        src = swap[1] if swap and swap[0] == r else r
        t = read_rows(tables / schema.table_dir_name(SPECIES, src))
        pq.write_table(t, dst / (schema.table_dir_name(SPECIES, r) + ".parquet"), compression="zstd",
                       row_group_size=3000)
    return dst


def test_a_table_in_one_parquet_file_gives_the_same_aggregates(tables, baseline, tmp_path):
    root = single_file_root(tables, tmp_path / "single")
    info, agg = run(root, tmp_path / "agg")
    _, base = baseline
    for name in ("showers", "pairs", "oracle", "attention"):
        assert_same(agg[name], base[name], label=name)
    t = info["tables"]["60"]
    assert t["layout"] == "single_file" and t["events"] is None and t["rows"] == baseline[0]["rows"]
    f = root / (schema.table_dir_name(SPECIES, "60") + ".parquet")
    assert t["parts"][0]["sha256_computed"] == hashlib.sha256(f.read_bytes()).hexdigest()
    ev = read_rows(tables / schema.table_dir_name(SPECIES, "60"))["event_number"].to_numpy()
    assert t["event_range"] == [int(ev.min()), int(ev.max())]
    assert info["checks_failed"] == []


def test_a_single_file_folder_is_preferred_and_a_missing_table_is_named(tables, tmp_path):
    root = single_file_root(tables, tmp_path / "both")
    shutil.copytree(tables / schema.table_dir_name(SPECIES, "60"), root / schema.table_dir_name(SPECIES, "60"))
    assert not source.read_table(root, SPECIES, "60").single_file
    assert source.read_table(root, SPECIES, "hw1").single_file
    with pytest.raises(source.SourceError, match="no single file"):
        source.read_table(root, "pion", "60")


def test_a_single_file_under_the_wrong_readout_fails_the_token_check(tables, tmp_path):
    root = single_file_root(tables, tmp_path / "swapped", swap=("epic7", "hw1"))
    info, _ = run(root, tmp_path / "agg")
    bad = [k for k in info["checks_failed"] if k.startswith("attention.max_token_spread.") and "epic7" in k]
    assert bad, info["checks_failed"]


def test_a_run_from_an_archive_names_its_commit(monkeypatch):
    monkeypatch.setenv(extract.ARCHIVE_COMMIT_ENV, "0123abcd")
    prov = extract.provenance_base([])
    assert (prov["git_commit"], prov["git_dirty"]) == ("0123abcd", False)
    assert prov["git_commit_from"].startswith(extract.ARCHIVE_COMMIT_ENV)
    monkeypatch.delenv(extract.ARCHIVE_COMMIT_ENV)
    assert extract.provenance_base([])["git_commit_from"] == "git rev-parse HEAD"


def test_resume_keeps_the_species_an_earlier_run_completed(tables, tmp_path, monkeypatch):
    monkeypatch.setenv(extract.ARCHIVE_COMMIT_ENV, "0123abcd")
    out = tmp_path / "agg"
    sp_dir = out / SPECIES
    args = ["--root", str(tables), "--out", str(out), "--species", SPECIES, "--threads", "2", "--examples", "2",
            "--sample-pairs", "4"]
    assert extract.main(args) == 0
    first = json.loads((out / "provenance.json").read_text())
    assert first["finished"] and list(first["species"]) == [SPECIES]
    assert (sp_dir / "dashboard_sample.parquet").is_file()
    stamp = lambda: (sp_dir / "attention.npz").stat().st_mtime_ns  # noqa: E731
    t0 = stamp()
    assert extract.main(args + ["--resume"]) == 0
    second = json.loads((out / "provenance.json").read_text())
    assert second["species"][SPECIES]["resumed_from"] == first["started"] and second["finished"]
    assert stamp() == t0                                                       # kept, not run again

    # refusals, each before anything is written
    assert extract.main(args + ["--resume", "--seed", "7"]) == 1               # other settings
    monkeypatch.setenv(extract.ARCHIVE_COMMIT_ENV, "fedcba98")
    assert extract.main(args + ["--resume"]) == 1                              # another commit
    monkeypatch.delenv(extract.ARCHIVE_COMMIT_ENV)
    monkeypatch.setattr(extract, "_git", lambda *a: " M x.py" if a[0] == "status" else "0123abcd")
    assert extract.main(args + ["--resume"]) == 1                              # the same commit, uncommitted changes
    assert json.loads((out / "provenance.json").read_text()) == second and stamp() == t0
    monkeypatch.undo()

    # a species whose files are incomplete runs again: a lost sample, or a lost array
    monkeypatch.setenv(extract.ARCHIVE_COMMIT_ENV, "0123abcd")
    for lost in ("dashboard_sample.parquet", "oracle.npz"):
        (sp_dir / lost).unlink()
        assert extract.main(args + ["--resume"]) == 0
        assert (sp_dir / lost).is_file() and stamp() != t0
        assert "resumed_from" not in json.loads((out / "provenance.json").read_text())["species"][SPECIES]
        t0 = stamp()

    (out / "provenance.json").write_text("{not json")
    assert extract.main(args + ["--resume"]) == 1                              # unreadable: refused
    (out / "provenance.json").unlink()
    assert extract.main(args + ["--resume"]) == 0 and stamp() != t0            # nothing to keep: runs


def test_the_readouts_are_compared_on_what_each_table_knows(tables):
    t = {r: source.read_table(tables, SPECIES, r) for r in READOUTS}
    single = dataclasses.replace(t["60"], manifest={**t["60"].manifest, "layout": source.SINGLE_FILE, "events": None})
    assert single.events is None
    source.check_species({"60": single, "hw1": t["hw1"], "epic7": t["epic7"]})
    off = dataclasses.replace(t["epic7"], manifest={**t["epic7"].manifest, "events": t["epic7"].events + 1})
    with pytest.raises(source.MisalignedReadouts, match="events"):
        source.check_species({"60": single, "hw1": t["hw1"], "epic7": off})


def test_a_single_file_without_statistics_and_one_with_a_text_event_number(tables, tmp_path):
    rows = read_rows(tables / schema.table_dir_name(SPECIES, "60"))
    f = tmp_path / (schema.table_dir_name(SPECIES, "60") + ".parquet")
    pq.write_table(rows, f, row_group_size=3000, write_statistics=False)
    single = source.read_single_file(f, SPECIES, "60")
    assert single.event_range is None and single.rows == rows.num_rows
    source.check_species({"60": single, **{r: source.read_table(tables, SPECIES, r) for r in ("hw1", "epic7")}})
    i = rows.schema.get_field_index("event_number")
    pq.write_table(rows.set_column(i, "event_number", pc.cast(rows["event_number"], pa.string())), f)
    with pytest.raises(source.SourceError, match="not an integer"):
        source.read_single_file(f, SPECIES, "60")


def test_the_dashboard_sample_reads_a_single_file(tables, tmp_path):
    from ai4eic import sample as smp

    root = single_file_root(tables, tmp_path / "single")
    a = smp.write_sample(root / (schema.table_dir_name(SPECIES, "60") + ".parquet"), tmp_path / "a.parquet",
                         n_per_class=4, seed=42, threads=2)
    b = smp.write_sample(tables / schema.table_dir_name(SPECIES, "60"), tmp_path / "b.parquet", n_per_class=4,
                         seed=42, threads=2)
    assert a["classes"] == b["classes"]
    ta, tb = pq.read_table(tmp_path / "a.parquet"), pq.read_table(tmp_path / "b.parquet")
    assert ta.equals(tb)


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


@pytest.mark.skipif(not Path("/proc/self/task").is_dir(), reason="counts threads through /proc/self/task (Linux)")
def test_threads_caps_duckdbs_default_connection_and_the_runs_own():
    """``import duckdb`` opens a default connection with one worker per core, and ``--threads`` caps it; the run's
    own connection then holds no more workers than its cap."""
    import subprocess
    import textwrap

    code = textwrap.dedent(f"""
        import os, sys
        sys.path.insert(0, {str(ROOT)!r})
        import duckdb, extract
        n = lambda: len(os.listdir("/proc/self/task"))
        before = n()
        extract._cap_threads(2)
        capped = n()
        con = extract._connect(2, None, None)
        print(before, capped, n(), con.execute("SELECT current_setting('threads')").fetchone()[0])
    """)
    import os

    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}  # README
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         env=env).stdout.split()
    before, capped, after, setting = map(int, out)
    assert setting == 2
    slack = 4                                   # the main thread, jemalloc's and Arrow's few, on any machine
    assert capped <= 2 + slack, (before, capped)
    assert after - capped <= 2, (capped, after)  # the run's connection: at most its own worker, never one per core


def test_threads_must_be_positive():
    """--threads 0 would read as "no cap" and a negative one crash inside Arrow: both are refused by the parser."""
    from ai4eic import sample, source

    assert source.positive_int("3") == 3
    assert extract.build_parser().parse_args(["--root", ".", "--out", "o", "--threads", "3"]).threads == 3
    for bad in ("0", "-2", "x"):
        with pytest.raises(SystemExit):
            extract.build_parser().parse_args(["--root", ".", "--out", "o", "--threads", bad])
        with pytest.raises(SystemExit):
            sample.main(["--table", ".", "--out", "x.parquet", "--threads", bad])


def test_running_max_keeps_a_nan():
    """A NaN in a checked quantity fails its check instead of vanishing from the running maximum."""
    import math

    from ai4eic.chunk import running_max

    assert running_max(0.5, [0.1, 0.7]) == 0.7 and running_max(0.5, 0.2) == 0.5
    assert math.isnan(running_max(0.0, [0.1, float("nan")])) and math.isnan(running_max(float("nan"), [0.1]))
    judged = extract.judge({"showers": {"max_abs_energy_true_minus_p_gev": float("nan")}, "oracle": {},
                            "attention": {}})
    assert judged["showers.max_abs_energy_true_minus_p_gev"]["ok"] is False
