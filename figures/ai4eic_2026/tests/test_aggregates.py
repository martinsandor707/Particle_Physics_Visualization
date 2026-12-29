"""Tests of ai4eic/aggregates.py: the loader, the de-duplicated single showers and the calibration folds."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import extract  # noqa: E402
import synth  # noqa: E402
from ai4eic import aggregates  # noqa: E402

RNG = np.random.default_rng(11)


def test_dedup_counts_repeats_and_collisions():
    p = np.array([10.0, 20.0, 10.0, 30.0, 20.0, 30.0], np.float32)
    th = np.array([0.1, 0.2, 0.1, 0.3, 0.2, 0.3], np.float32)
    ph = np.zeros(6, np.float32)
    e_vis = np.array([1.0, 2.0, 1.0, 3.0, 2.0, 3.5])        # the key (30, 0.3, 0) repeats with another E_vis
    s = aggregates.dedup(aggregates.key_bits(p, th, ph), [e_vis])
    assert s.n == 4 and s.n_slots == 6
    np.testing.assert_array_equal(s.index, [0, 1, 3, 5])
    np.testing.assert_array_equal(s.inverse, [0, 1, 0, 2, 1, 3])
    np.testing.assert_array_equal(s.multiplicity, [2, 2, 1, 1])
    assert s.collisions == 1 and s.collided == 2
    d = s.as_dict()
    assert d["unique_showers"] == 4 and d["key_collisions"] == 1


def test_fold_is_a_function_of_the_key():
    n = 20000
    p, th, ph = RNG.uniform(1, 80, n), RNG.uniform(0, 0.5, n), RNG.uniform(-np.pi, np.pi, n)
    f = aggregates.fold_of(aggregates.key_bits(p, th, ph))
    assert set(np.unique(f)) == {0, 1} and abs(f.mean() - 0.5) < 0.02
    again = aggregates.fold_of(aggregates.key_bits(p[::-1], th[::-1], ph[::-1]))[::-1]
    np.testing.assert_array_equal(f, again)
    z = aggregates.fold_of(aggregates.key_bits([5.0, 5.0], [0.1, 0.1], [0.0, -0.0]))
    assert z[0] == z[1]


@pytest.fixture(scope="module")
def agg(tmp_path_factory):
    tables = tmp_path_factory.mktemp("synth_agg")
    synth.write_tables(tables, species=("proton",), n_pairs=30, rows_per_part=20000, row_group_rows=3000)
    out = tmp_path_factory.mktemp("agg")
    extract.run_species(tables, out, "proton", ("60", "hw1", "epic7"), batch_rows=10**9, limit_pairs=None,
                        threads=2, memory_limit=None, temp_dir=None, verify=False, n_examples=1, seed=42,
                        oracle_block=97, sample_pairs=0)
    return out


def test_load_species(agg):
    assert aggregates.available(agg) == ["proton"]
    sp = aggregates.load(agg, "proton")
    assert sp.n_pairs == 30 and sp.n_slots == 60 and sp.readouts == ("60", "hw1", "epic7")
    np.testing.assert_array_equal(sp.pair_of_slot[:4], [0, 0, 1, 1])
    assert sp.slot("p_hat", "hw1").dtype == np.float64
    s = sp.singles
    assert s.n <= sp.n_slots and s.multiplicity.sum() == sp.n_slots and s.collisions == 0
    assert sp.fold.shape == (60,)
    m = sp.d_class_mask(0, 1e9)
    assert m.sum() == np.isfinite(sp.slots["d"]).sum()
    with pytest.raises(FileNotFoundError, match="pion"):
        aggregates.load(agg, "pion")


def _keyed_species(keys_ab: list[tuple[int, int]]) -> aggregates.Species:
    """Pairs whose showers are given as integer ids: one (p, θ, φ) key per id."""
    ids = np.asarray(keys_ab, dtype=np.int64).ravel()
    slots = {"event": np.repeat(np.arange(len(keys_ab)), 2), "p": 5.0 + ids.astype(np.float64),
             "theta": 0.1 + 1e-3 * ids, "phi": -1.0 + 1e-3 * ids}
    return aggregates.Species("proton", Path("."), {"readouts": ["60"]}, slots, {"event": np.arange(len(keys_ab))},
                              {}, {})


def test_shower_ids_dyads_and_reuse():
    # shower 7 sits in three pairs, shower 2 in two; pair 3 holds the same shower twice
    sp = _keyed_species([(7, 2), (7, 9), (2, 7), (4, 4)])
    sid = sp.shower_id
    assert sid[0] == sid[2] == sid[5] and sid[1] == sid[4] and sid[6] == sid[7]
    assert np.unique(sid).size == 4
    np.testing.assert_array_equal(sp.dyads(np.array([0, 1, 5])), [[sid[0], sid[1]]] * 2 + [[sid[4], sid[5]]])
    np.testing.assert_array_equal(sp.pair_dyads(), sid.reshape(-1, 2))
    r = sp.reuse()
    # pair memberships: 7 -> 3, 2 -> 2, 9 -> 1, 4 -> 1 (pair 3 holds it twice and counts once)
    assert r == {"pairs": 4, "showers": 4, "pairs_holding_one_shower_twice": 1, "showers_in_two_or_more_pairs": 2,
                 "max_pairs_per_shower": 3, "mean_pairs_per_shower": 7 / 4, "sum_k2_over_sum_k": (9 + 4 + 1 + 1) / 7}
    assert sp.reuse(np.array([2, 3]))["pairs"] == 1
