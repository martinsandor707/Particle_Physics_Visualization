"""The overlap oracle's sums (particle issue #3), from the truth only.

For one pair m, a *tower* is a stored (x, y) column; E_A[l], E_B[l] are the two showers' energies in its layer l. For a
layer interval [i, j) the pair's cost is

    W_m(i, j) = Σ_towers min(Σ_{l in [i, j)} E_A[l], Σ_{l in [i, j)} E_B[l]) / E_tot,m.

A tower only one shower reaches adds 0 to every interval, so only *shared* towers (both showers deposit somewhere in
the column) are visited. Their 60-layer profiles are cumulated in float64 and every interval's minimum is taken at
once, in blocks of ``block`` towers ((block, 61, 61) float64 temporaries: 2,000 towers ~ 60 MB each).

Sums are kept per fine separation class (``schema.D_EDGES_MM`` on ``centroid_AB_distance``; one extra class for an
undefined D), so classes can be merged later: W (n_class + 1, 61, 61), upper triangle; the pair count M, pairs
without a shared tower included at 0; the mean per-layer fraction of E_tot (sum over pairs).

Two independent checks of the W sums, per pair, as Tamás's ``oracle.py`` computes them:

- O60_m = Σ_cells min(E_A, E_B) / E_tot, matching each cell's A row to its B row by ``cellID``, not by the
  tower/layer indices W uses; Σ_m O60_m must equal Σ_l W(l, l + 1);
- O1_m = Σ_towers min(Σ_l E_A, Σ_l E_B) / E_tot; Σ_m O1_m must equal W(0, 60).
"""

from __future__ import annotations

import numpy as np

from . import schema
from .chunk import PairChunk


def _bc(idx, w, m):
    return np.bincount(idx, weights=w, minlength=m)[:m]


def interval_minima(pa: np.ndarray, pb: np.ndarray) -> np.ndarray:
    """For towers' layer profiles pa, pb (n, L): M[t, i, j] = min(Σ pa[t, i:j], Σ pb[t, i:j]) for i < j (n, L+1, L+1).

    Entries with i >= j are not meaningful (they are <= 0) and must be ignored.
    """
    n, L = pa.shape
    ca = np.zeros((n, L + 1))
    cb = np.zeros((n, L + 1))
    np.cumsum(pa, axis=1, out=ca[:, 1:])
    np.cumsum(pb, axis=1, out=cb[:, 1:])
    da = ca[:, None, :] - ca[:, :, None]
    db = cb[:, None, :] - cb[:, :, None]
    np.minimum(da, db, out=da)
    return da


class OracleAccumulator:
    def __init__(self, n_layers: int = schema.N_LAYERS, d_edges=schema.D_EDGES_MM, block: int = 2000):
        self.L = int(n_layers)
        self.d_edges = tuple(float(v) for v in d_edges)
        self.n_class = len(self.d_edges) - 1
        k = self.n_class + 1
        self.block = int(block)
        self.W = np.zeros((k, self.L + 1, self.L + 1))
        self.M = np.zeros(k, np.int64)
        self.o60_sum = np.zeros(k)
        self.o1_sum = np.zeros(k)
        self.layer_frac_sum = np.zeros((k, self.L))
        self.shared_pairs = np.zeros(k, np.int64)
        self.shared_towers = 0
        self._pairs: list[dict[str, np.ndarray]] = []
        self.checks = {"cells_with_more_than_two_rows": 0, "cells_with_two_rows_of_one_origin": 0,
                       "pairs_without_d": 0, "pairs_without_energy": 0}

    def _class(self, d: np.ndarray) -> np.ndarray:
        cls = schema.d_class(d) if self.d_edges == schema.D_EDGES_MM else _d_class(d, self.d_edges)
        return np.where(cls < 0, self.n_class, cls).astype(np.int64)

    def update(self, ch: PairChunk) -> None:
        P, L = ch.n_pairs, self.L
        if P == 0:
            return
        if ch.lattice.n_layers != L:
            raise ValueError(f"lattice has {ch.lattice.n_layers} layers, the oracle {L}")
        E, is_b, pid = ch.energy, ch.is_b, ch.pair_id
        e_tot = _bc(pid, E, P)
        inv_tot = np.zeros(P)
        pos = e_tot > 0
        inv_tot[pos] = 1.0 / e_tot[pos]
        self.checks["pairs_without_energy"] += int(np.count_nonzero(~pos))
        d = ch.pair_value("centroid_AB_distance")
        cls = self._class(d)
        self.checks["pairs_without_d"] += int(np.count_nonzero(cls == self.n_class))

        # towers of each pair
        nt = ch.lattice.n_towers
        u, inv = np.unique(pid * nt + ch.tower, return_inverse=True)
        inv = inv.reshape(-1)
        ea = _bc(inv, np.where(is_b, 0.0, E), u.size)
        eb = _bc(inv, np.where(is_b, E, 0.0), u.size)
        gpair = u // nt
        shared = (ea > 0) & (eb > 0)
        n_shared = np.bincount(gpair[shared], minlength=P)[:P]
        o1 = _bc(gpair, np.minimum(ea, eb), P) * inv_tot

        # cells of each pair, matched by cellID
        cu, cinv = np.unique(ch.rows["cellID"], return_inverse=True)
        key = pid * cu.size + cinv.reshape(-1)
        order = np.argsort(key, kind="stable")
        ks = key[order]
        same = ks[1:] == ks[:-1]
        self.checks["cells_with_more_than_two_rows"] += int(np.count_nonzero(same[1:] & same[:-1]))
        i = np.flatnonzero(same)
        ra, rb = order[i], order[i + 1]
        self.checks["cells_with_two_rows_of_one_origin"] += int(np.count_nonzero(is_b[ra] == is_b[rb]))
        o60 = _bc(pid[ra], np.minimum(E[ra], E[rb]), P) * inv_tot

        # mean per-layer fraction of E_tot
        lf = _bc(pid * L + ch.layer, E, P * L).reshape(P, L) * inv_tot[:, None]
        np.add.at(self.layer_frac_sum, cls, lf)

        # W from the shared towers' profiles
        g = int(shared.sum())
        if g:
            sel = shared[inv]
            gi = (np.cumsum(shared) - 1)[inv[sel]]
            lay, es, bs = ch.layer[sel], E[sel], is_b[sel]
            pa = _bc(gi * L + lay, np.where(bs, 0.0, es), g * L).reshape(g, L)
            pb = _bc(gi * L + lay, np.where(bs, es, 0.0), g * L).reshape(g, L)
            gp = gpair[shared]
            w, gc = inv_tot[gp], cls[gp]
            k = self.n_class + 1
            for b0 in range(0, g, self.block):
                b1 = min(g, b0 + self.block)
                m = interval_minima(pa[b0:b1], pb[b0:b1]).reshape(b1 - b0, -1)
                wm = np.zeros((k, b1 - b0))
                wm[gc[b0:b1], np.arange(b1 - b0)] = w[b0:b1]
                self.W += (wm @ m).reshape(k, L + 1, L + 1)
            self.shared_towers += g

        self.M += np.bincount(cls, minlength=self.n_class + 1)
        self.o60_sum += _bc(cls, o60, self.n_class + 1)
        self.o1_sum += _bc(cls, o1, self.n_class + 1)
        self.shared_pairs += np.bincount(cls[n_shared > 0], minlength=self.n_class + 1)
        self._pairs.append({"n_shared_towers": n_shared.astype(np.int32), "o60": o60, "o1": o1,
                            "d_class": np.where(cls == self.n_class, -1, cls).astype(np.int16)})

    def finish(self) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict]:
        """(oracle arrays, per-pair arrays, checks)."""
        W = np.triu(self.W, k=1)
        L = self.L
        o60_w = np.array([np.trace(W[c], offset=1) for c in range(W.shape[0])])
        o1_w = W[:, 0, L].copy()

        def rel(a, b):
            scale = np.maximum(np.abs(b), 1e-300)
            return float(np.max(np.where(np.abs(a - b) > 0, np.abs(a - b) / scale, 0.0))) if a.size else 0.0

        checks = dict(self.checks)
        checks["max_rel_o60_direct_minus_w"] = rel(o60_w, self.o60_sum)
        checks["max_rel_o1_direct_minus_w"] = rel(o1_w, self.o1_sum)
        checks["shared_towers"] = int(self.shared_towers)
        arrays = {"W": W, "M": self.M.copy(), "o60_direct_sum": self.o60_sum.copy(),
                  "o1_direct_sum": self.o1_sum.copy(), "o60_from_w": o60_w, "o1_from_w": o1_w,
                  "layer_frac_sum": self.layer_frac_sum.copy(), "pairs_with_shared_tower": self.shared_pairs.copy(),
                  "d_edges_mm": np.asarray(self.d_edges)}
        pairs = {k: np.concatenate([p[k] for p in self._pairs]) for k in self._pairs[0]} if self._pairs else {}
        return arrays, pairs, checks


def _d_class(d, edges):
    d = np.asarray(d, dtype=np.float64)
    idx = np.searchsorted(np.asarray(edges), d, side="right") - 1
    bad = ~np.isfinite(d) | (d < 0)
    return np.where(bad, -1, np.minimum(idx, len(edges) - 2)).astype(np.int16)
