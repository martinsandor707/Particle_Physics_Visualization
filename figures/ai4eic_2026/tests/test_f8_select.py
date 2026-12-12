"""f8_select: F8's single showers and pairs, chosen from the aggregates by rules fixed before any map is seen."""

import dataclasses
import importlib.util
import json

import numpy as np
import pyarrow.parquet as pq
import pytest

from ai4eic import aggregates, containment, f8_select, schema


@pytest.fixture(scope="module")
def chosen(synth_aggregates):
    face = containment.face_for(synth_aggregates)
    out = {}
    for name in schema.SPECIES:
        sp = aggregates.load(synth_aggregates, name)
        c = f8_select.contained_slots(sp, face)
        out[name] = (sp, c, f8_select.select(sp, c))
    return out


def _window(sp, c, sel):
    p, th = sp.slot("p"), np.degrees(sp.slot("theta"))
    lo, hi = sel.theta_window_deg
    u = sp.singles.index
    in_bin = u[(p[u] >= 40) & (p[u] < 50) & c[u]]
    return in_bin, in_bin[(th[in_bin] >= lo) & (th[in_bin] < hi)]


def test_singles_are_contained_de_duplicated_and_in_the_bin_and_the_window(chosen):
    for sp, c, sel in chosen.values():
        p, th = sp.slot("p"), np.degrees(sp.slot("theta"))
        s = sel.singles
        assert s.size > 0 and np.all(c[s])
        assert np.all((p[s] >= 40) & (p[s] < 50)) and sel.p_bin == (40.0, 50.0)
        lo, hi = sel.theta_window_deg
        assert hi - lo == pytest.approx(2 * f8_select.THETA_HALF_WIDTH_DEG)
        assert np.all((th[s] >= lo) & (th[s] < hi))
        assert np.isin(s, sp.singles.index).all()
        assert np.isin(sel.single_picks, s).all() and 0 < sel.single_picks.size <= f8_select.N_PICKS
        in_bin, window = _window(sp, c, sel)
        assert sel.theta_c_deg == np.rint(np.median(th[in_bin]))
        assert set(s.tolist()) == set(window.tolist())          # under the cap, every shower of the window


def test_the_one_event_single_is_the_most_typical(chosen):
    for sp, c, sel in chosen.values():
        p, th = sp.slot("p"), np.degrees(sp.slot("theta"))
        d50 = sp.slots["depth_q"][:, 2].astype(np.float64)
        _, w = _window(sp, c, sel)
        w = w[d50[w] >= 0]

        def iqr(a):
            q = np.percentile(a, [25, 75])
            return max(q[1] - q[0], 1e-9)

        score = (np.abs(p[w] - np.median(p[w])) / iqr(p[w]) + np.abs(d50[w] - np.median(d50[w])) / iqr(d50[w])
                 + np.abs(th[w] - sel.theta_c_deg) / f8_select.THETA_HALF_WIDTH_DEG)
        by_slot = dict(zip(w.tolist(), score.tolist()))
        picked = [by_slot[s] for s in sel.single_picks.tolist()]
        assert picked[0] == pytest.approx(score.min())
        assert picked == sorted(picked)


def test_pairs_meet_the_class_rule_and_the_pick_lies_along_u(chosen):
    seen_pair = False
    for sp, c, sel in chosen.values():
        p, th = sp.slot("p"), np.degrees(sp.slot("theta"))
        ex, ey = f8_select.entry_points(sp)
        lo, hi = sel.theta_window_deg
        assert sel.pair_frame.size == sel.pairs.size
        for k, f in zip(sel.pairs.tolist(), sel.pair_frame.tolist()):
            a, b = 2 * k, 2 * k + 1
            assert f // 2 == k and c[a] and c[b]
            assert 100.0 <= np.hypot(ex[a] - ex[b], ey[a] - ey[b]) < 200.0
            assert 20.0 <= p[a] < 60.0 and 20.0 <= p[b] < 60.0
            assert f == (a if lo <= th[a] < hi else b) and lo <= th[f] < hi
        frames = sel.pair_frame[np.searchsorted(sel.pairs, sel.pair_picks)]
        gaps = []
        for k, f in zip(sel.pair_picks.tolist(), frames.tolist()):
            seen_pair = True
            assert 35.0 <= p[2 * k] < 55.0 and 35.0 <= p[2 * k + 1] < 55.0
            u, v = f8_select._partner_uv(sp, np.array([f]), np.array([f ^ 1]), ex, ey)
            assert abs(u[0]) >= f8_select.ALONG_U * abs(v[0])
            gaps.append(abs(p[2 * k] - p[2 * k + 1]))
        assert gaps == sorted(gaps)
        assert sel.info["pairs"]["picks_event"] == [int(sp.pairs["event"][k]) for k in sel.pair_picks]
    assert seen_pair, "the synthetic tables hold no pick: the pair checks ran on nothing"


def test_the_events_table_lists_singles_by_origin_and_pairs_once(chosen, tmp_path):
    sp, _c, sel = chosen["pion"]
    t = f8_select.events_table(sp, sel)
    n_s, n_p = sel.singles.size, sel.pairs.size
    assert t["event_number"].size == n_s + n_p
    np.testing.assert_array_equal(t["event_number"][:n_s], sp.slots["event"][sel.singles])
    np.testing.assert_array_equal(t["origin"][:n_s], sel.singles % 2)
    np.testing.assert_array_equal(t["event_number"][n_s:], sp.pairs["event"][sel.pairs])
    assert np.all(t["origin"][n_s:] == -1)
    assert t["kind"].tolist() == [f8_select.KIND_SINGLE] * n_s + [f8_select.KIND_PAIR] * n_p
    f8_select.write_events(tmp_path / "events.parquet", sp, sel)
    back = pq.read_table(tmp_path / "events.parquet").to_pydict()
    assert back["event_number"] == t["event_number"].tolist() and back["origin"] == t["origin"].tolist()
    assert back["kind"] == t["kind"].tolist()


def test_the_selection_is_deterministic(chosen, synth_aggregates):
    _sp, c, sel = chosen["pion"]
    again = f8_select.select(aggregates.load(synth_aggregates, "pion"), c)
    for name in ("singles", "single_picks", "pairs", "pair_frame", "pair_picks"):
        np.testing.assert_array_equal(getattr(sel, name), getattr(again, name))
    assert sel.info == again.info


def test_a_bin_without_a_contained_shower_is_refused(chosen):
    sp, c, _ = chosen["pion"]
    with pytest.raises(ValueError, match="no contained single shower"):
        f8_select.select(sp, np.zeros_like(c))


def test_the_command_writes_what_plot_py_chooses_again(chosen, synth_aggregates, tmp_path):
    """select_f8.py writes each species' events file; fig_f8 then finds its own choice in it, for the same bin."""
    from synth_helper import PACKAGE_ROOT

    spec = importlib.util.spec_from_file_location("select_f8", PACKAGE_ROOT / "select_f8.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    assert cli.main(["--agg", str(synth_aggregates), "--out", str(tmp_path), "--f8-bin", "47.5"]) == 0
    assert f8_select.bin_low(47.5) == 40.0 and f8_select.bin_low(40.0) == 40.0 and f8_select.bin_low(39.9) == 30.0
    for name, (sp, _c, sel) in chosen.items():
        back = pq.read_table(tmp_path / name / "f8_events.parquet").to_pydict()
        want = f8_select.events_table(sp, sel)
        assert back["event_number"] == want["event_number"].tolist() and back["kind"] == want["kind"].tolist()
    info = json.loads((tmp_path / "selection_info.json").read_text())
    assert set(info["species"]) == set(schema.SPECIES)
    face = containment.face_for(synth_aggregates)
    assert info["face"]["cells"] == face.n_cells and info["face"]["source"] == face.source


def test_f8_calls_the_same_showers_contained_as_f1(chosen):
    for sp, c, _sel in chosen.values():
        np.testing.assert_array_equal(c, containment.of_species(sp).contained)


def test_a_window_without_a_measured_depth_is_refused(chosen):
    sp, c, _ = chosen["pion"]
    blind = dataclasses.replace(sp, slots={**sp.slots, "depth_q": np.full_like(sp.slots["depth_q"], -1)})
    with pytest.raises(ValueError, match="θ window"):
        f8_select.select(blind, c)
