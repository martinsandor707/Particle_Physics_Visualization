"""extract_extra.py against brute force on synthetic tables: the F8 rows, the log-weighted angles, the face cells."""

from __future__ import annotations

import numpy as np
import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
pytest.importorskip("duckdb")

import extract_extra  # noqa: E402
import synth  # noqa: E402
from ai4eic import schema, source  # noqa: E402


@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    root = tmp_path_factory.mktemp("extra_tables")
    synth.write_tables(root, species=("pion",), n_pairs=60)
    return root


def _rows(root, readout, columns):
    t = source.read_table(root, "pion", readout)
    return pa.concat_tables([pq.read_table(p.path, columns=columns) for p in t.parts]).to_pydict()


@pytest.fixture(scope="module")
def run(tables, tmp_path_factory):
    h = _rows(tables, "60", ["event_number", "particle_origin"])
    events = np.unique(np.asarray(h["event_number"]))
    singles = [(int(events[0]), 1), (int(events[3]), 0), (int(events[7]), 1)]
    pairs = [int(events[2]), int(events[5])]
    ev_dir = tmp_path_factory.mktemp("events")
    (ev_dir / "pion").mkdir()
    pq.write_table(pa.table({
        "event_number": pa.array([e for e, _ in singles] + pairs, pa.int32()),
        "origin": pa.array([o for _, o in singles] + [-1] * len(pairs), pa.int8()),
        "kind": pa.array(["single"] * len(singles) + ["pair"] * len(pairs), pa.string())}),
        ev_dir / "pion" / "f8_events.parquet")
    out = tmp_path_factory.mktemp("extra_out")
    code = extract_extra.main(["--root", str(tables), "--events", str(ev_dir), "--out", str(out),
                               "--species", "pion", "--threads", "2"])
    return out / "pion", code, singles, pairs


def test_exit_code_and_outputs(run):
    d, code, _, _ = run
    assert code == 0
    for f in ("f8_singles.parquet", "f8_pairs.parquet", "theta_lw.parquet", "face_cells.parquet"):
        assert (d / f).is_file(), f


def test_rows_are_the_requested_showers_with_every_readout(run, tables):
    d, _, singles, pairs = run
    got = pq.read_table(d / "f8_singles.parquet").to_pydict()
    for r in schema.READOUTS:
        src = _rows(tables, r, ["event_number", "particle_origin", "cellID", "energy_absolute_gradcam",
                                "angle_absolute_shapcam"])
        keys = {(e, 0 if o == "A" else 1, c): (g, s) for e, o, c, g, s in zip(
            src["event_number"], src["particle_origin"], src["cellID"], src["energy_absolute_gradcam"],
            src["angle_absolute_shapcam"])}
        want = [k for k in keys if (k[0], k[1]) in set(singles)]
        assert len(got["event_number"]) == len(want)
        for e, o, c, g, s in zip(got["event_number"], got["org"], got["cellID"], got[f"energy_gradcam__{r}"],
                                 got[f"angle_shapcam__{r}"]):
            assert keys[(e, o, c)] == pytest.approx((g, s), abs=0)
    gp = pq.read_table(d / "f8_pairs.parquet").to_pydict()
    src = _rows(tables, "60", ["event_number"])
    assert len(gp["event_number"]) == sum(1 for e in src["event_number"] if e in set(pairs))
    assert set(gp["org"]) == {0, 1}
    assert {"seg_true", "segmentation_pred__hw1", "segmentation_shapcam__epic7"} <= set(gp)


def test_log_weighted_theta_matches_numpy(run, tables):
    d, _, _, _ = run
    t = pq.read_table(d / "theta_lw.parquet").to_pydict()
    h = _rows(tables, "60", ["event_number", "particle_origin", "x", "y", "z", "energy"])
    ev = np.asarray(h["event_number"])
    org = np.array([0 if o == "A" else 1 for o in h["particle_origin"]])
    x, y, z, e = (np.asarray(h[k], np.float64) for k in ("x", "y", "z", "energy"))
    lay = np.rint((z - schema.Z_FIRST_MM) / schema.LAYER_PITCH_MM)
    checked = 0
    for i in range(0, len(t["event_number"]), max(1, len(t["event_number"]) // 12)):
        m = (ev == t["event_number"][i]) & (org == t["org"][i]) & (e > 0)
        rel = lay[m] - lay[m].min()
        assert t["k0"][i] == lay[m].min() and t["n_hits"][i] == m.sum()
        for w0, n in ((4.5, 20), (3.5, 10), (6.5, 60)):
            w = np.maximum(0.0, w0 + np.log(e[m] / e[m].sum())) * (rel < n)
            if w.sum() == 0:
                assert t[extract_extra.theta_column(w0, n)][i] is None
                continue
            want = np.arctan2(np.hypot((w * x[m]).sum(), (w * y[m]).sum()), (w * z[m]).sum())
            assert t[extract_extra.theta_column(w0, n)][i] == pytest.approx(want, abs=2e-7)
        want = np.arctan2(np.hypot((e[m] * x[m]).sum(), (e[m] * y[m]).sum()), (e[m] * z[m]).sum())
        assert t["theta_plain"][i] == pytest.approx(want, abs=2e-7)
        checked += 1
    assert checked >= 10
    assert len(t["event_number"]) == len(set(zip(ev[e > 0], org[e > 0])))


def test_face_cells_are_the_distinct_hit_positions(run, tables):
    d, _, _, _ = run
    f = pq.read_table(d / "face_cells.parquet").to_pydict()
    h = _rows(tables, "60", ["x", "y"])
    want = {(round(float(a) / 0.1) * 0.1, round(float(b) / 0.1) * 0.1) for a, b in zip(h["x"], h["y"])}
    assert len(f["x"]) == len(want)


def test_a_missing_event_fails_the_species(tables, tmp_path):
    ev_dir = tmp_path / "events"
    (ev_dir / "pion").mkdir(parents=True)
    pq.write_table(pa.table({"event_number": pa.array([-5], pa.int32()), "origin": pa.array([0], pa.int8()),
                             "kind": pa.array(["single"], pa.string())}), ev_dir / "pion" / "f8_events.parquet")
    out = tmp_path / "out"
    assert extract_extra.main(["--root", str(tables), "--events", str(ev_dir), "--out", str(out),
                               "--species", "pion", "--threads", "1"]) == 1
    assert not (out / "pion" / "f8_singles.parquet").exists()
