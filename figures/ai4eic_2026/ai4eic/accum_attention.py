"""F8's ingredients: where along depth the networks' attention lies, beside the true energy.

The figure is still open (plan §5 F8), so everything it might need is collected in the one server pass:

- per readout, network (energy, angle, segmentation) and 10-GeV/c bin of the shower's own p, per readout channel:
  Σ|φ|, Σφ⁺ and Σφ⁻ (as a magnitude) of Shap-CAM, Σ Grad-CAM, and the number of tokens;
- a token is a (tower, channel) cell of one shower: a hit carries its token's value, so each token is counted once,
  at its first row (the spread of the value inside a token is checked); the segmentation maps are normalised per
  pair, so a token both showers reach counts once for each;
- per 10-GeV/c bin: the true energy per layer (60 layers) and the number of showers;
- example showers per bin, with their hits and every readout's map values: a seeded bottom-k sample (the k lowest
  splitmix64 hashes of (event, shower)), uniform over the stream and independent of how it is chunked.
"""

from __future__ import annotations

import numpy as np

from . import schema
from .chunk import PairChunk

NETWORKS = ("energy", "angle", "segmentation")
P_BIN_GEV = 10.0
N_P_BINS = int(round(schema.P_MAX / P_BIN_GEV))
_SUMS = ("abs_shap", "pos_shap", "neg_shap", "grad", "n_tokens")

_M1, _M2, _M3 = np.uint64(0x9E3779B97F4A7C15), np.uint64(0xBF58476D1CE4E5B9), np.uint64(0x94D049BB133111EB)


def splitmix64(x: np.ndarray) -> np.ndarray:
    """The splitmix64 finaliser of uint64 inputs (wrapping arithmetic)."""
    z = np.asarray(x, dtype=np.uint64) + _M1
    z = (z ^ (z >> np.uint64(30))) * _M2
    z = (z ^ (z >> np.uint64(27))) * _M3
    return z ^ (z >> np.uint64(31))


def _bc(idx, w, m):
    return np.bincount(idx, weights=w, minlength=m)[:m]


class AttentionAccumulator:
    def __init__(self, readouts: tuple[str, ...], lattice, *, n_examples: int = 3, seed: int = 42):
        self.readouts = tuple(readouts)
        self.lattice = lattice
        self.L = lattice.n_layers
        self.n_examples = int(n_examples)
        self.seed = int(seed)
        self.sums = {(n, f, r): np.zeros((N_P_BINS, len(lattice.widths(r))))
                     for r in self.readouts for n in NETWORKS for f in _SUMS}
        self.energy_layer = np.zeros((N_P_BINS, self.L))
        self.n_showers = np.zeros(N_P_BINS, np.int64)
        self.checks = {"max_token_spread": {f"{n}_{m}__{r}": 0.0 for r in self.readouts for n in NETWORKS
                                            for m in ("gradcam", "shapcam")}}
        self._examples: dict[int, list] = {b: [] for b in range(N_P_BINS)}

    def update(self, ch: PairChunk) -> None:
        if ch.n_pairs == 0:
            return
        L = self.L
        is_b_slot = np.tile(np.array([False, True]), ch.n_pairs)
        p = np.where(is_b_slot, np.repeat(ch.pair_value("incoming_momentum_B"), 2),
                     np.repeat(ch.pair_value("incoming_momentum_A"), 2))
        pbin = schema.p_bin(p, P_BIN_GEV).astype(np.int64)
        n_cells = np.bincount(ch.slot_id, minlength=ch.n_slots)[:ch.n_slots]
        occupied = (n_cells > 0) & (pbin >= 0)
        self.n_showers += np.bincount(pbin[occupied], minlength=N_P_BINS)[:N_P_BINS]
        rb = pbin[ch.slot_id]
        ok = rb >= 0
        self.energy_layer += _bc(rb[ok] * L + ch.layer[ok], ch.energy[ok], N_P_BINS * L).reshape(N_P_BINS, L)

        order = ch.order_by_cell()
        slot_s, tower_s, layer_s = ch.slot_id[order], ch.tower[order], ch.layer[order]
        base = np.r_[True, (slot_s[1:] != slot_s[:-1]) | (tower_s[1:] != tower_s[:-1])]
        for r in self.readouts:
            chan = self.lattice.channel_map(r)[layer_s]
            start = base | np.r_[True, chan[1:] != chan[:-1]]
            starts = np.flatnonzero(start)
            tok = np.cumsum(start) - 1
            tb = pbin[slot_s[starts]]
            keep = tb >= 0
            C = len(self.lattice.widths(r))
            idx = tb[keep] * C + chan[starts][keep]
            for n in NETWORKS:
                g = ch.net[r][f"{n}_absolute_gradcam"][order]
                s = ch.net[r][f"{n}_absolute_shapcam"][order]
                for m, v in (("gradcam", g), ("shapcam", s)):
                    spread = float(np.max(np.abs(v - v[starts][tok]))) if v.size else 0.0
                    key = f"{n}_{m}__{r}"
                    self.checks["max_token_spread"][key] = max(self.checks["max_token_spread"][key], spread)
                gv = g[starts][keep].astype(np.float64)
                sv = s[starts][keep].astype(np.float64)
                m = N_P_BINS * C
                self.sums[(n, "grad", r)] += _bc(idx, gv, m).reshape(N_P_BINS, C)
                self.sums[(n, "abs_shap", r)] += _bc(idx, np.abs(sv), m).reshape(N_P_BINS, C)
                self.sums[(n, "pos_shap", r)] += _bc(idx, np.maximum(sv, 0.0), m).reshape(N_P_BINS, C)
                self.sums[(n, "neg_shap", r)] += _bc(idx, np.maximum(-sv, 0.0), m).reshape(N_P_BINS, C)
                self.sums[(n, "n_tokens", r)] += np.bincount(idx, minlength=m)[:m].reshape(N_P_BINS, C)

        self._pick_examples(ch, pbin, occupied, n_cells)

    def _pick_examples(self, ch: PairChunk, pbin, occupied, n_cells) -> None:
        if self.n_examples <= 0:
            return
        ev = np.repeat(ch.pair_value("event_number").astype(np.int64), 2)
        origin = np.tile(np.array([0, 1], np.int64), ch.n_pairs)
        key = (ev.astype(np.uint64) << np.uint64(1)) | origin.astype(np.uint64)
        prio = splitmix64(key ^ splitmix64(np.full(key.shape, self.seed, np.uint64)))
        first = ch.slot_first()
        for b in range(N_P_BINS):
            cand = np.flatnonzero(occupied & (pbin == b))
            if cand.size == 0:
                continue
            kept = self._examples[b]
            bound = kept[-1][0] if len(kept) >= self.n_examples else None
            if bound is not None:
                cand = cand[prio[cand] < bound]
            if cand.size == 0:
                continue
            cand = cand[np.argsort(prio[cand], kind="stable")][: self.n_examples]
            for s in cand:
                kept.append((int(prio[s]), self._example(ch, int(s), int(first[s]), int(n_cells[s]),
                                                         int(ev[s]), int(origin[s]), b)))
            kept.sort(key=lambda t: t[0])
            del kept[self.n_examples:]

    def _example(self, ch: PairChunk, slot: int, first: int, n: int, event: int, origin: int, b: int) -> dict:
        sl = slice(first, first + n)
        rows = ch.rows
        side = "B" if origin else "A"
        d = {"x": rows["x"][sl].copy(), "y": rows["y"][sl].copy(), "z": rows["z"][sl].copy(),
             "energy": ch.energy[sl].copy(), "layer": ch.layer[sl].astype(np.int16),
             "segmentation_true": rows["segmentation_absolute_true"][sl].copy()}
        for r in self.readouts:
            for n in NETWORKS:
                for m in ("gradcam", "shapcam"):
                    d[f"{n}_{m}__{r}"] = ch.net[r][f"{n}_absolute_{m}"][sl].copy()
            d[f"segmentation_pred__{r}"] = ch.net[r]["segmentation_absolute_pred"][sl].copy()
        meta = {"event": event, "origin": origin, "bin": b,
                "p": float(rows[f"incoming_momentum_{side}"][first]),
                "theta": float(rows[f"incoming_theta_{side}"][first]),
                "phi": float(rows[f"incoming_phi_{side}"][first])}
        return {"meta": meta, "rows": d}

    def finish(self) -> tuple[dict[str, np.ndarray], dict]:
        out: dict[str, np.ndarray] = {f"{n}__{f}__{r}": v for (n, f, r), v in self.sums.items()}
        out["energy_layer"] = self.energy_layer
        out["n_showers"] = self.n_showers
        out["p_bin_edges_gev"] = np.arange(N_P_BINS + 1) * P_BIN_GEV
        examples = [e for b in range(N_P_BINS) for _, e in self._examples[b]]
        if examples:
            meta_keys = list(examples[0]["meta"])
            for k in meta_keys:
                out[f"ex_{k}"] = np.array([e["meta"][k] for e in examples])
            out["ex_index"] = np.concatenate([np.full(len(e["rows"]["x"]), i, np.int32)
                                              for i, e in enumerate(examples)])
            for k in examples[0]["rows"]:
                out[f"ex_row_{k}"] = np.concatenate([e["rows"][k] for e in examples])
        return out, self.checks
