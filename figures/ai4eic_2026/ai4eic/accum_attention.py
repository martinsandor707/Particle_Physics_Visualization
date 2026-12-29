"""F8's ingredients: where along depth a shower's energy lies, and where the networks' attention lies.

**Every shower once.** The energy and angle networks ran on each shower alone, and one shower can sit in several test
pairs, so F8 counts each shower once: a slot is taken at its first appearance in the stream and skipped wherever its
identity appears again. The identity is F1's (``aggregates.Species.singles``): the float32 bits of p, θ, φ, E_vis and
of every readout's p̂ and θ̂, hashed to 64 bits (``hashing.hash_words``; two distinct identities share a hash with odds
of about 10⁻⁸ at 10⁶ showers). The segmentation network's maps are normalised per pair, so its sums are those of each
shower's first pair.

**Tokens.** A network sees tokens (tower × readout channel) and a hit carries its token's value, so every per-channel
sum counts a token once, at its first row; the spread of a value inside a token is checked (0 expected; for a table
read without a manifest it is also the check that the readout's widths are the right ones).

**Bands along depth, per shower and readout** (:func:`band_masks`). A channel's energy midpoint is the share of the
shower's energy before it plus half its own, m_c = (Σ_{c' < c} E_c' + E_c / 2) / E. The *front* is the channels with
m_c < 0.25, the *middle* those with 0.25 ≤ m_c ≤ 0.75 (the channels holding the central half of the energy) and the
*end* those with m_c > 0.75 (its last quarter). Bands are whole channels, so a band's energy share is near 50% or 25%,
not exactly that: it is measured per shower, and every attention share is compared with the energy share of the same
channels.

**What is kept,** per 10-GeV/c bin of the shower's own p and per jackknife group (``accum_oracle.shower_group``,
G = 32 groups of showers by their key, the oracle's own), as sums over the group's showers:

- the number of showers, Σ 1/√p and Σ p;
- the energy share per 60-layer layer (the mean profile);
- the depths Z_q (q = 0.10, 0.25, 0.50, 0.75, 0.90) where the shower's cumulative energy reaches q, linear inside the
  layer, with their squares (Z = z − 3649 mm; :func:`depth_quantiles`);
- per readout, the energy share in each band;
- per readout, network and measure (Shap-CAM Σ|φ|, Σφ⁺ and Σφ⁻, and Σ Grad-CAM), over the showers whose total of that
  measure is positive: the share in each band, the energy share of the same channels, the share per channel, and the
  number of such showers.

Pooled over a bin's showers: the per-channel sums of every measure and the token counts, and the energy per layer.

**Example showers** per bin, with their hits and every readout's maps: a seeded bottom-k sample (the k lowest hashes of
the identity), so the choice does not depend on the chunking.
"""

from __future__ import annotations

import numpy as np

from . import schema
from .accum_oracle import N_GROUPS, shower_group
from .chunk import PairChunk, running_max
from .hashing import bits32, hash_words, key_bits, splitmix64  # noqa: F401  (splitmix64 re-exported)

NETWORKS = ("energy", "angle", "segmentation")
#: Shap-CAM |φ|, its positive and negative parts (as magnitudes), and Grad-CAM.
MEASURES = ("abs_shap", "pos_shap", "neg_shap", "grad")
BANDS = ("front", "middle", "end")
#: The energy-midpoint edges between the bands: front < 0.25 ≤ middle ≤ 0.75 < end.
BAND_EDGES = (0.25, 0.75)
DEPTH_QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
P_BIN_GEV = 10.0
N_P_BINS = int(round(schema.P_MAX / P_BIN_GEV))
#: Mixed into the example priorities, so they are not the identity hashes themselves.
EXAMPLE_SEED_TAG = 0x45584D50
_POOLED = MEASURES + ("n_tokens",)

RULES = {
    "showers": "each shower once, at its first slot in the stream: identity = float32 bits of p, theta, phi, E_vis and "
               "every readout's p-hat and theta-hat (F1's singles), hashed to 64 bits",
    "bands": "per shower and readout, whole channels by their energy midpoint m_c = (E before c + E_c/2)/E: front "
             "m_c < 0.25, middle 0.25 <= m_c <= 0.75, end m_c > 0.75",
    "groups": "accum_oracle.shower_group of the shower's key (p, theta, phi), the delete-one-group jackknife's groups",
    "examples": "per 10-GeV/c bin, the k showers with the lowest splitmix64(identity ^ seed hash)",
}


def _sum_rows(idx: np.ndarray, rows: np.ndarray, m: int) -> np.ndarray:
    """(m, k): the rows summed by their index."""
    out = np.zeros((m,) + rows.shape[1:])
    if idx.size:
        np.add.at(out, idx, rows)
    return out


def band_masks(e: np.ndarray, edges=BAND_EDGES) -> np.ndarray:
    """(n, C, 3) bool: each channel's band (front, middle, end) by its energy midpoint; a row with no energy has none."""
    e = np.asarray(e, dtype=np.float64)
    tot = e.sum(axis=1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        mid = (np.cumsum(e, axis=1) - 0.5 * e) / tot
    ok = np.broadcast_to(tot > 0, e.shape)
    lo, hi = edges
    front = (mid < lo) & ok
    end = (mid > hi) & ok
    middle = ok & ~front & ~end
    return np.stack([front, middle, end], axis=-1)


def depth_quantiles(e: np.ndarray, front_mm: np.ndarray, pitch_mm: float, qs=DEPTH_QUANTILES) -> np.ndarray:
    """(n, len(qs)): the depth at which each row's cumulative energy reaches q, linear inside the layer.

    ``e`` (n, L) the energy per layer, ``front_mm`` (L,) each layer's front face. NaN for a row with no energy.
    """
    e = np.asarray(e, dtype=np.float64)
    out = np.full((e.shape[0], len(qs)), np.nan)
    tot = e.sum(axis=1)
    ok = tot > 0
    if not ok.any():
        return out
    frac = np.cumsum(e[ok], axis=1) / tot[ok, None]
    own = e[ok] / tot[ok, None]
    rows = np.arange(frac.shape[0])
    for j, q in enumerate(qs):
        layer = np.argmax(frac >= q - 1e-12, axis=1)
        before = np.where(layer > 0, frac[rows, np.maximum(layer - 1, 0)], 0.0)
        f = np.clip((q - before) / own[rows, layer], 0.0, 1.0)
        out[ok, j] = np.asarray(front_mm, dtype=np.float64)[layer] + f * pitch_mm
    return out


class AttentionAccumulator:
    def __init__(self, readouts: tuple[str, ...], lattice, *, n_examples: int = 8, seed: int = 42):
        self.readouts = tuple(readouts)
        self.lattice = lattice
        self.L = lattice.n_layers
        self.n_examples = int(n_examples)
        self.seed = int(seed)
        self.G = N_GROUPS
        self.M = N_P_BINS * self.G
        self.C = {r: len(lattice.widths(r)) for r in self.readouts}
        self.starts = {r: np.r_[0, np.cumsum(lattice.widths(r))[:-1]].astype(np.int64) for r in self.readouts}
        self.front_mm = np.asarray(lattice.layer_z, dtype=np.float64) - schema.SHIFT_Z_MM - 0.5 * schema.LAYER_PITCH_MM
        # pooled per bin
        self.sums = {(n, f, r): np.zeros((N_P_BINS, self.C[r])) for r in self.readouts for n in NETWORKS
                     for f in _POOLED}
        self.energy_layer = np.zeros((N_P_BINS, self.L))
        self.n_showers = np.zeros(N_P_BINS, np.int64)
        # per (bin, group): row index bin * G + group
        self.g_n = np.zeros(self.M, np.int64)
        self.g_inv_sqrt_p = np.zeros(self.M)
        self.g_p = np.zeros(self.M)
        self.g_e_layer = np.zeros((self.M, self.L))
        self.g_zq_sum = np.zeros((self.M, len(DEPTH_QUANTILES)))
        self.g_zq_sq = np.zeros((self.M, len(DEPTH_QUANTILES)))
        self.g_e_band = {r: np.zeros((self.M, 3)) for r in self.readouts}
        keys = [(n, m, r) for r in self.readouts for n in NETWORKS for m in MEASURES]
        self.g_a_band = {k: np.zeros((self.M, 3)) for k in keys}
        self.g_e_band_def = {k: np.zeros((self.M, 3)) for k in keys}
        self.g_a_prof = {k: np.zeros((self.M, self.C[k[2]])) for k in keys}
        self.g_a_n = {k: np.zeros(self.M, np.int64) for k in keys}
        self._seen = np.zeros(0, np.uint64)
        self.checks = {"max_token_spread": {f"{n}_{m}__{r}": 0.0 for r in self.readouts for n in NETWORKS
                                            for m in ("gradcam", "shapcam")},
                       "slots_with_hits": 0, "slots_repeating_a_shower": 0, "slots_outside_p_range": 0,
                       "showers_without_energy": 0, "unique_showers": 0}
        self._examples: dict[int, list] = {b: [] for b in range(N_P_BINS)}

    # ------------------------------------------------------------------------------------------- per chunk --

    def _slot_truth(self, ch: PairChunk, a: str, b: str) -> np.ndarray:
        out = np.empty(ch.n_slots, np.float64)
        out[0::2] = ch.pair_value(a)
        out[1::2] = ch.pair_value(b)
        return out

    def update(self, ch: PairChunk) -> None:
        if ch.n_pairs == 0:
            return
        L, G, M = self.L, self.G, self.M
        n_slots = ch.n_slots
        p = self._slot_truth(ch, "incoming_momentum_A", "incoming_momentum_B")
        theta = self._slot_truth(ch, "incoming_theta_A", "incoming_theta_B")
        phi = self._slot_truth(ch, "incoming_phi_A", "incoming_phi_B")
        pbin = schema.p_bin(p, P_BIN_GEV).astype(np.int64)
        n_cells = np.bincount(ch.slot_id, minlength=n_slots)[:n_slots]
        e_vis = np.bincount(ch.slot_id, weights=ch.energy, minlength=n_slots)[:n_slots]
        first = ch.slot_first()
        has = n_cells > 0
        self.checks["slots_with_hits"] += int(has.sum())
        self.checks["slots_outside_p_range"] += int(np.count_nonzero(has & (pbin < 0)))
        self.checks["showers_without_energy"] += int(np.count_nonzero(has & (pbin >= 0) & ~(e_vis > 0)))
        valid = has & (pbin >= 0) & (e_vis > 0)

        kb = key_bits(p, theta, phi)
        words = [kb[:, 0], kb[:, 1], kb[:, 2], bits32(e_vis)]
        f0 = np.maximum(first, 0)
        for r in self.readouts:
            words += [bits32(ch.net[r]["energy_absolute_pred"][f0]), bits32(ch.net[r]["angle_absolute_pred"][f0])]
        ident = hash_words(words)
        cand = np.flatnonzero(valid)
        _, firsts = np.unique(ident[cand], return_index=True)
        cand = cand[np.sort(firsts)]
        U = cand[~np.isin(ident[cand], self._seen)]
        self.checks["slots_repeating_a_shower"] += int(valid.sum()) - int(U.size)
        self.checks["unique_showers"] += int(U.size)
        if U.size == 0:
            return
        self._seen = np.union1d(self._seen, ident[U])

        nU = U.size
        uidx = np.full(n_slots, -1, np.int64)
        uidx[U] = np.arange(nU)
        row_u = uidx[ch.slot_id]
        rmask = row_u >= 0
        e60 = np.bincount(row_u[rmask] * L + ch.layer[rmask], weights=ch.energy[rmask],
                          minlength=nU * L)[:nU * L].reshape(nU, L)
        tot = e60.sum(axis=1)
        b = pbin[U]
        cell = b * G + shower_group(kb[U])

        self.n_showers += np.bincount(b, minlength=N_P_BINS)[:N_P_BINS]
        self.energy_layer += _sum_rows(b, e60, N_P_BINS)
        self.g_n += np.bincount(cell, minlength=M)[:M]
        pu = p[U]
        with np.errstate(divide="ignore"):
            inv = np.where(pu > 0, 1.0 / np.sqrt(pu), 0.0)
        self.g_inv_sqrt_p += np.bincount(cell, weights=inv, minlength=M)[:M]
        self.g_p += np.bincount(cell, weights=pu, minlength=M)[:M]
        self.g_e_layer += _sum_rows(cell, e60 / tot[:, None], M)
        zq = depth_quantiles(e60, self.front_mm, schema.LAYER_PITCH_MM)
        self.g_zq_sum += _sum_rows(cell, zq, M)
        self.g_zq_sq += _sum_rows(cell, zq ** 2, M)

        order = ch.order_by_cell()
        o = order[rmask[order]]
        slot_s, tower_s, layer_s = row_u[o], ch.tower[o], ch.layer[o]
        base = np.r_[True, (slot_s[1:] != slot_s[:-1]) | (tower_s[1:] != tower_s[:-1])]
        for r in self.readouts:
            C = self.C[r]
            e_r = np.add.reduceat(e60, self.starts[r], axis=1)
            masks = band_masks(e_r).astype(np.float64)
            e_band = np.einsum("uc,ucb->ub", e_r, masks) / tot[:, None]
            self.g_e_band[r] += _sum_rows(cell, e_band, M)

            chan = self.lattice.channel_map(r)[layer_s]
            start = base | np.r_[True, chan[1:] != chan[:-1]]
            starts = np.flatnonzero(start)
            tok = np.cumsum(start) - 1
            tu, tc = slot_s[starts], chan[starts].astype(np.int64)
            idx = tu * C + tc
            n_tok = np.bincount(idx, minlength=nU * C)[:nU * C].reshape(nU, C).astype(np.float64)
            pooled_tok = _sum_rows(b, n_tok, N_P_BINS)
            for n in NETWORKS:
                self.sums[(n, "n_tokens", r)] += pooled_tok
                g = ch.net[r][f"{n}_absolute_gradcam"][o]
                s = ch.net[r][f"{n}_absolute_shapcam"][o]
                for mname, v in (("gradcam", g), ("shapcam", s)):
                    spread = np.max(np.abs(v - v[starts][tok])) if v.size else 0.0
                    key = f"{n}_{mname}__{r}"
                    self.checks["max_token_spread"][key] = running_max(self.checks["max_token_spread"][key], spread)
                gv = g[starts].astype(np.float64)
                sv = s[starts].astype(np.float64)
                for meas, v in (("abs_shap", np.abs(sv)), ("pos_shap", np.maximum(sv, 0.0)),
                                ("neg_shap", np.maximum(-sv, 0.0)), ("grad", gv)):
                    a = np.bincount(idx, weights=v, minlength=nU * C)[:nU * C].reshape(nU, C)
                    self.sums[(n, meas, r)] += _sum_rows(b, a, N_P_BINS)
                    total = a.sum(axis=1)
                    ok = total > 0
                    if not ok.any():
                        continue
                    share = a[ok] / total[ok, None]
                    k = (n, meas, r)
                    c_ok = cell[ok]
                    self.g_a_band[k] += _sum_rows(c_ok, np.einsum("uc,ucb->ub", share, masks[ok]), M)
                    self.g_e_band_def[k] += _sum_rows(c_ok, e_band[ok], M)
                    self.g_a_prof[k] += _sum_rows(c_ok, share, M)
                    self.g_a_n[k] += np.bincount(c_ok, minlength=M)[:M]

        self._pick_examples(ch, U, b, ident, e_vis, first, n_cells, p, theta, phi)

    def _pick_examples(self, ch: PairChunk, U, b, ident, e_vis, first, n_cells, p, theta, phi) -> None:
        if self.n_examples <= 0:
            return
        tag = splitmix64(np.array([self.seed ^ EXAMPLE_SEED_TAG], np.uint64))[0]
        prio = splitmix64(ident[U] ^ tag)
        ev = ch.pair_value("event_number").astype(np.int64)
        for bb in np.unique(b):
            sel = np.flatnonzero(b == bb)
            kept = self._examples[int(bb)]
            if len(kept) >= self.n_examples:
                sel = sel[prio[sel] < kept[-1][0]]
            if sel.size == 0:
                continue
            sel = sel[np.argsort(prio[sel], kind="stable")][: self.n_examples]
            for j in sel:
                s = int(U[j])
                kept.append((int(prio[j]), self._example(ch, s, int(first[s]), int(n_cells[s]), int(ev[s // 2]),
                                                         s % 2, int(bb), float(e_vis[s]), int(ident[s]),
                                                         float(p[s]), float(theta[s]), float(phi[s]))))
            kept.sort(key=lambda t: t[0])
            del kept[self.n_examples:]

    def _example(self, ch: PairChunk, slot: int, first: int, n: int, event: int, origin: int, b: int, e_vis: float,
                 ident: int, p: float, theta: float, phi: float) -> dict:
        sl = slice(first, first + n)
        rows = ch.rows
        d = {"x": rows["x"][sl].copy(), "y": rows["y"][sl].copy(), "z": rows["z"][sl].copy(),
             "energy": ch.energy[sl].copy(), "layer": ch.layer[sl].astype(np.int16),
             "segmentation_true": rows["segmentation_absolute_true"][sl].copy()}
        for r in self.readouts:
            for net in NETWORKS:
                for m in ("gradcam", "shapcam"):
                    d[f"{net}_{m}__{r}"] = ch.net[r][f"{net}_absolute_{m}"][sl].copy()
            d[f"segmentation_pred__{r}"] = ch.net[r]["segmentation_absolute_pred"][sl].copy()
        meta = {"event": event, "origin": origin, "bin": b, "p": p, "theta": theta, "phi": phi, "e_vis": e_vis,
                "ident": np.uint64(ident)}
        return {"meta": meta, "rows": d}

    # ------------------------------------------------------------------------------------------------ out --

    def finish(self) -> tuple[dict[str, np.ndarray], dict]:
        nb, G = N_P_BINS, self.G

        def grid(a):
            return np.asarray(a).reshape((nb, G) + np.asarray(a).shape[1:])

        out: dict[str, np.ndarray] = {f"{n}__{f}__{r}": v for (n, f, r), v in self.sums.items()}
        out["energy_layer"] = self.energy_layer
        out["n_showers"] = self.n_showers
        out["p_bin_edges_gev"] = np.arange(nb + 1) * P_BIN_GEV
        out["layer_front_mm"] = self.front_mm
        out["layer_pitch_mm"] = np.array(schema.LAYER_PITCH_MM)
        out["depth_quantile_probs"] = np.asarray(DEPTH_QUANTILES)
        out["band_edges"] = np.asarray(BAND_EDGES)
        out["g_n"] = grid(self.g_n)
        out["g_inv_sqrt_p"] = grid(self.g_inv_sqrt_p)
        out["g_p"] = grid(self.g_p)
        out["g_e_layer"] = grid(self.g_e_layer)
        out["g_zq_sum"] = grid(self.g_zq_sum)
        out["g_zq_sq"] = grid(self.g_zq_sq)
        for r, v in self.g_e_band.items():
            out[f"g_e_band__{r}"] = grid(v)
        for (n, m, r) in self.g_a_band:
            out[f"g_a_band__{n}__{m}__{r}"] = grid(self.g_a_band[(n, m, r)])
            out[f"g_e_band_def__{n}__{m}__{r}"] = grid(self.g_e_band_def[(n, m, r)])
            out[f"g_a_prof__{n}__{m}__{r}"] = grid(self.g_a_prof[(n, m, r)])
            out[f"g_a_n__{n}__{m}__{r}"] = grid(self.g_a_n[(n, m, r)])
        examples = [e for b in range(nb) for _, e in self._examples[b]]
        if examples:
            for k in examples[0]["meta"]:
                out[f"ex_{k}"] = np.array([e["meta"][k] for e in examples])
            out["ex_index"] = np.concatenate([np.full(len(e["rows"]["x"]), i, np.int32)
                                              for i, e in enumerate(examples)])
            for k in examples[0]["rows"]:
                out[f"ex_row_{k}"] = np.concatenate([e["rows"][k] for e in examples])
        return out, self.checks
