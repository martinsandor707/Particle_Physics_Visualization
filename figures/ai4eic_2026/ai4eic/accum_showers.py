"""Per shower slot and per pair: the truth, the networks' outputs, the split deposits and centroids.

For one pair and one readout, with s the network's A share of each row's readout cell (``segmentation_absolute_pred``)
and t the true A share of its 60-layer cell (``segmentation_absolute_true``), over all the pair's rows:

- split deposits Ê_A = Σ E·s and Ê_B = Σ E·(1 − s), so Ê_A + Ê_B = E_tot (summed separately, so Ê_B >= 0 exactly);
- split centroids: the means of (x, y, z_c) weighted by E·s (A) or E·(1 − s) (B); x and y are the row's tower, z_c is
  the depth of the row's readout channel (the mean of its layers' stored z: a summed readout does not know a hit's
  layer). Where the split deposit is <= 0 the centroid is undefined: NaN, counted;
- the true centroid of each shower, recomputed from its own rows (weights E), beside the stored one;
- per pair, Σ E·|s − t| and E_tot: the pieces of MAE_w60 (either the mean of per-pair ratios or the ratio of sums).

Every array is kept in stream (event) order; slot k of a pair is ``2 * pair + (origin == 'B')``.
"""

from __future__ import annotations

import numpy as np

from .chunk import PAIR_COLUMNS, SHOWER_COLUMNS, PairChunk, running_max

#: Energy quantiles along depth stored per shower (the layer where the cumulative deposit first reaches q).
DEPTH_QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)


def _bc(idx: np.ndarray, w: np.ndarray | None, m: int) -> np.ndarray:
    return np.bincount(idx, weights=w, minlength=m)[:m] if w is not None else np.bincount(idx, minlength=m)[:m]


def _ratio(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    out = np.full(num.shape, np.nan)
    ok = den > 0
    out[ok] = num[ok] / den[ok]
    return out


class ShowerAccumulator:
    """Collects the per-slot and per-pair arrays of every chunk; :meth:`finish` concatenates them."""

    def __init__(self, readouts: tuple[str, ...]):
        self.readouts = tuple(readouts)
        self._slots: list[dict[str, np.ndarray]] = []
        self._pairs: list[dict[str, np.ndarray]] = []
        self.checks = {
            "pairs_not_constant": {c: 0 for c in PAIR_COLUMNS},
            "showers_not_constant": {r: {c: 0 for c in SHOWER_COLUMNS[:2]} for r in self.readouts},
            "showers_truth_not_constant": {c: 0 for c in SHOWER_COLUMNS[2:]},
            "empty_slots": 0,
            "max_abs_energy_true_minus_p_gev": 0.0,
            "max_abs_angle_true_minus_theta_rad": 0.0,
            "max_abs_centroid_recomputed_minus_stored_mm": 0.0,
            "max_true_share_deposit_minus_visible_over_pair_deposit": 0.0,
            "max_rel_split_sum_minus_total": {r: 0.0 for r in self.readouts},
            "split_deposit_nonpositive": {r: 0 for r in self.readouts},
        }

    # ---------------------------------------------------------------------------------------------- update --
    def update(self, ch: PairChunk) -> None:
        P, S = ch.n_pairs, ch.n_slots
        if P == 0:
            return
        ck = self.checks
        rows = ch.rows
        for c in PAIR_COLUMNS:
            ck["pairs_not_constant"][c] += ch.not_constant(rows[c], "pair")
        for c in SHOWER_COLUMNS[2:]:
            ck["showers_truth_not_constant"][c] += ch.not_constant(rows[c], "slot")
        for r in self.readouts:
            for c in SHOWER_COLUMNS[:2]:
                ck["showers_not_constant"][r][c] += ch.not_constant(ch.net[r][c], "slot")

        E = ch.energy
        x, y, z = ch.f64("x"), ch.f64("y"), ch.f64("z")
        pid, sid = ch.pair_id, ch.slot_id
        e_tot = _bc(pid, E, P)
        e_vis = _bc(sid, E, S)
        n_cells = _bc(sid, None, S)
        empty = n_cells == 0
        ck["empty_slots"] += int(empty.sum())
        c_true = [_ratio(_bc(sid, E * v, S), e_vis) for v in (x, y, z)]
        t = ch.f64("segmentation_absolute_true")
        e_t = _bc(pid, E * t, P)
        e_true_share = np.empty(S)
        e_true_share[0::2], e_true_share[1::2] = e_t, _bc(pid, E * (1.0 - t), P)

        # truth per slot: incident p, theta, phi of the slot's own shower; stored centroids
        is_b = np.tile(np.array([False, True]), P)
        pv = lambda a, b: np.where(is_b, np.repeat(ch.pair_value(b), 2), np.repeat(ch.pair_value(a), 2))  # noqa: E731
        p = pv("incoming_momentum_A", "incoming_momentum_B")
        theta = pv("incoming_theta_A", "incoming_theta_B")
        phi = pv("incoming_phi_A", "incoming_phi_B")
        c_stored = [pv(f"centroid_A_{a}", f"centroid_B_{a}") for a in "xyz"]
        p_true = ch.slot_value(ch.f64("energy_absolute_true"))
        theta_true = ch.slot_value(ch.f64("angle_absolute_true"))

        has = ~empty
        if np.any(has):
            dp = np.abs(p_true[has] - p[has].astype(np.float64))
            dt = np.abs(theta_true[has] - theta[has].astype(np.float64))
            ck["max_abs_energy_true_minus_p_gev"] = running_max(ck["max_abs_energy_true_minus_p_gev"], dp)
            ck["max_abs_angle_true_minus_theta_rad"] = running_max(ck["max_abs_angle_true_minus_theta_rad"], dt)
            dc = [np.max(np.abs(c_true[i][has] - c_stored[i][has].astype(np.float64))) for i in range(3)]
            ck["max_abs_centroid_recomputed_minus_stored_mm"] = running_max(
                ck["max_abs_centroid_recomputed_minus_stored_mm"], dc)
            # Against the pair's deposit, never the shower's own: t is the cell's A share stored as float32, so a
            # shower's Σ E·t carries up to one float32 step of the pair's deposit, which a near-empty shower beside a
            # large partner cannot absorb (v3 tables: 1.1e-4 of a 0.44 keV shower's own deposit, 0.08 step of its
            # pair's; at most 0.50 step over every shower).
            e_pair = np.repeat(e_tot, 2)
            ok = has & (e_pair > 0)
            if np.any(ok):
                rel = np.abs(e_true_share[ok] - e_vis[ok]) / e_pair[ok]
                key = "max_true_share_deposit_minus_visible_over_pair_deposit"
                ck[key] = running_max(ck[key], rel)

        ev = ch.pair_value("event_number")
        slots = {
            "event": np.repeat(ev, 2).astype(np.int32),
            "origin": is_b.astype(np.int8),
            "p": p.astype(np.float32), "theta": theta.astype(np.float32), "phi": phi.astype(np.float32),
            "p_true": p_true, "theta_true": theta_true,
            "d": np.repeat(ch.pair_value("centroid_AB_distance"), 2).astype(np.float32),
            "overlap": np.repeat(ch.pair_value("overlap"), 2).astype(np.int16),
            "e_vis": e_vis, "n_cells": n_cells.astype(np.int32), "e_true_share": e_true_share,
            "c_true_x": c_true[0], "c_true_y": c_true[1], "c_true_z": c_true[2],
            "c_stored_x": c_stored[0].astype(np.float32), "c_stored_y": c_stored[1].astype(np.float32),
            "c_stored_z": c_stored[2].astype(np.float32),
            "depth_q": self._depth_quantiles(ch, e_vis),
        }
        pairs = {
            "event": ev.astype(np.int32),
            "d": ch.pair_value("centroid_AB_distance").astype(np.float32),
            "overlap": ch.pair_value("overlap").astype(np.int16),
            "e_tot": e_tot, "n_rows": _bc(pid, None, P).astype(np.int32),
            "smaller": (e_vis[1::2] < e_vis[0::2]).astype(np.int8),
        }

        for r in self.readouts:
            net = ch.net[r]
            s = net["segmentation_absolute_pred"].astype(np.float64)
            zc = ch.lattice.layer_channel_z(r)[ch.layer]
            w_a, w_b = E * s, E * (1.0 - s)
            dep_a, dep_b = _bc(pid, w_a, P), _bc(pid, w_b, P)
            split = np.empty(S)
            split[0::2], split[1::2] = dep_a, dep_b
            cent = {}
            for a, v in (("x", x), ("y", y), ("z", zc)):
                c = np.empty(S)
                c[0::2] = _ratio(_bc(pid, w_a * v, P), dep_a)
                c[1::2] = _ratio(_bc(pid, w_b * v, P), dep_b)
                cent[a] = c
            ck["split_deposit_nonpositive"][r] += int(np.count_nonzero(split <= 0))
            ok = e_tot > 0
            if np.any(ok):
                rel = np.abs(dep_a[ok] + dep_b[ok] - e_tot[ok]) / e_tot[ok]
                ck["max_rel_split_sum_minus_total"][r] = running_max(ck["max_rel_split_sum_minus_total"][r], rel)
            slots[f"p_hat__{r}"] = ch.slot_value(net["energy_absolute_pred"].astype(np.float64))
            slots[f"theta_hat__{r}"] = ch.slot_value(net["angle_absolute_pred"].astype(np.float64))
            slots[f"e_split__{r}"] = split
            for a in "xyz":
                slots[f"c_split_{a}__{r}"] = cent[a]
            pairs[f"sae__{r}"] = _bc(pid, E * np.abs(s - t), P)
        self._slots.append(slots)
        self._pairs.append(pairs)

    @staticmethod
    def _depth_quantiles(ch: PairChunk, e_vis: np.ndarray) -> np.ndarray:
        L = ch.lattice.n_layers
        prof = _bc(ch.slot_id * L + ch.layer, ch.energy, ch.n_slots * L).reshape(ch.n_slots, L)
        cum = np.cumsum(prof, axis=1)
        out = np.full((ch.n_slots, len(DEPTH_QUANTILES)), -1, np.int8)
        ok = e_vis > 0
        if np.any(ok):
            frac = cum[ok] / cum[ok, -1:]
            for j, q in enumerate(DEPTH_QUANTILES):
                out[ok, j] = np.argmax(frac >= q - 1e-12, axis=1).astype(np.int8)
        return out

    # ---------------------------------------------------------------------------------------------- finish --
    def finish(self) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict]:
        """(slots, pairs, checks): the concatenated arrays and the checks' results."""
        def cat(parts):
            if not parts:
                return {}
            return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}

        slots, pairs = cat(self._slots), cat(self._pairs)
        return slots, pairs, self.checks
