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

**Groups, for intervals.** η, the per-layer mixing and the seam importance are ratios of sums over pairs, so their
uncertainty cannot be read from the sums alone. Every sum is therefore also kept per group of pairs:
``W_groups`` (n_class + 1, G, 61, 61), ``M_groups`` and ``layer_frac_sum_groups``, with G = :data:`N_GROUPS` and a
pair's group a splitmix64 hash of its event number (independent of the chunking). ``W`` is the sum of ``W_groups``
over the groups.

**Shower groups.** Pairs are not independent: the test pairs are built from a pool of test showers, and one shower
can sit in several pairs. So every sum is kept a second time per *shower* group (:func:`shower_group`, a hash of the
shower's key (p, θ, φ), the same key as ``showers.npz``'s): ``W_touch_groups``, ``M_touch_groups`` and
``layer_frac_sum_touch_groups`` hold, for group g, every pair one of whose showers falls in g (a pair whose two showers
fall in one group is counted there once). Deleting a pair group and deleting a shower group give two jackknife
variances, whose difference is the dyadic-robust variance (``stats.jackknife``, ``oracle_view``).

Two independent checks of the W sums, per pair, as Tamás's ``oracle.py`` computes them:

- O60_m = Σ_cells min(E_A, E_B) / E_tot, matching each cell's A row to its B row by ``cellID``, not by the
  tower/layer indices W uses; Σ_m O60_m must equal Σ_l W(l, l + 1);
- O1_m = Σ_towers min(Σ_l E_A, Σ_l E_B) / E_tot; Σ_m O1_m must equal W(0, 60).
"""

from __future__ import annotations

import numpy as np

from . import schema
from .accum_attention import splitmix64
from .aggregates import key_bits
from .chunk import PairChunk

#: Groups of pairs kept apart for the jackknife (see the module docstring).
N_GROUPS = 32
#: Seed of the group hash.
GROUP_SEED = 0x41493445
#: Seed of the shower-group hash.
SHOWER_GROUP_SEED = 0x53484F57


def pair_group(event: np.ndarray, n_groups: int = N_GROUPS) -> np.ndarray:
    """The jackknife group of each pair: splitmix64(event ^ seed) mod n_groups (int64)."""
    e = np.asarray(event).astype(np.int64).astype(np.uint64)
    with np.errstate(over="ignore"):
        h = splitmix64(e ^ np.uint64(GROUP_SEED))
    return (h % np.uint64(n_groups)).astype(np.int64)


def shower_group(bits: np.ndarray, n_groups: int = N_GROUPS) -> np.ndarray:
    """The shower group of each key (``aggregates.key_bits``, (n, 3) uint32): splitmix64 of its words mod n_groups."""
    b = np.asarray(bits).astype(np.uint64)
    with np.errstate(over="ignore"):
        h = splitmix64((b[:, 0] | (b[:, 1] << np.uint64(32))) ^ np.uint64(SHOWER_GROUP_SEED))
        h = splitmix64(h ^ b[:, 2])
    return (h % np.uint64(n_groups)).astype(np.int64)


def _add_rows(target: np.ndarray, keys: np.ndarray, rows: np.ndarray) -> None:
    """target[keys[i]] += rows[i], summed per key (sorted, one reduceat: sparse, not a one-hot matmul)."""
    if keys.size == 0:
        return
    order = np.argsort(keys, kind="stable")
    k = keys[order]
    uniq, start = np.unique(k, return_index=True)
    target[uniq] += np.add.reduceat(rows[order], start, axis=0).reshape((uniq.size,) + target.shape[1:])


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
    def __init__(self, n_layers: int = schema.N_LAYERS, d_edges=schema.D_EDGES_MM, block: int = 2000,
                 n_groups: int = N_GROUPS):
        self.L = int(n_layers)
        self.d_edges = tuple(float(v) for v in d_edges)
        self.n_class = len(self.d_edges) - 1
        k = self.n_class + 1
        self.G = int(n_groups)
        self.block = int(block)
        self.Wg = np.zeros((k * self.G, self.L + 1, self.L + 1))
        self.Mg = np.zeros(k * self.G, np.int64)
        self.layer_frac_g = np.zeros((k * self.G, self.L))
        # the same sums per shower group: every pair touching the group (see the module docstring)
        self.Wt = np.zeros((k * self.G, self.L + 1, self.L + 1))
        self.Mt = np.zeros(k * self.G, np.int64)
        self.layer_frac_t = np.zeros((k * self.G, self.L))
        self.pairs_in_two_shower_groups = np.zeros(k, np.int64)
        self.o60_sum = np.zeros(k)
        self.o1_sum = np.zeros(k)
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
        cg = cls * self.G + pair_group(ch.pair_value("event_number"), self.G)
        # shower groups of A and B (the key showers.npz stores); a pair in two groups is added to both
        ta = cls * self.G + shower_group(key_bits(ch.pair_value("incoming_momentum_A"),
                                                  ch.pair_value("incoming_theta_A"),
                                                  ch.pair_value("incoming_phi_A")), self.G)
        tb = cls * self.G + shower_group(key_bits(ch.pair_value("incoming_momentum_B"),
                                                  ch.pair_value("incoming_theta_B"),
                                                  ch.pair_value("incoming_phi_B")), self.G)
        two = tb != ta
        self.pairs_in_two_shower_groups += np.bincount(cls[two], minlength=self.n_class + 1)
        t_pair = np.concatenate([np.arange(P), np.flatnonzero(two)])    # each pair once per group it touches
        t_key = np.concatenate([ta, tb[two]])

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
        _add_rows(self.layer_frac_g, cg, lf)
        _add_rows(self.layer_frac_t, t_key, lf[t_pair])

        # W from the shared towers' profiles
        g = int(shared.sum())
        if g:
            sel = shared[inv]
            gi = (np.cumsum(shared) - 1)[inv[sel]]
            lay, es, bs = ch.layer[sel], E[sel], is_b[sel]
            pa = _bc(gi * L + lay, np.where(bs, 0.0, es), g * L).reshape(g, L)
            pb = _bc(gi * L + lay, np.where(bs, es, 0.0), g * L).reshape(g, L)
            gp = gpair[shared]
            w = inv_tot[gp]
            for b0 in range(0, g, self.block):
                b1 = min(g, b0 + self.block)
                m = interval_minima(pa[b0:b1], pb[b0:b1]).reshape(b1 - b0, -1) * w[b0:b1, None]
                q = gp[b0:b1]
                _add_rows(self.Wg, cg[q], m)            # the towers of each (class, pair group) cell
                _add_rows(self.Wt, ta[q], m)            # and of each (class, shower group) a pair touches
                also = two[q]
                _add_rows(self.Wt, tb[q][also], m[also])
            self.shared_towers += g

        self.Mg += np.bincount(cg, minlength=self.Mg.size)[:self.Mg.size]
        self.Mt += np.bincount(t_key, minlength=self.Mt.size)[:self.Mt.size]
        self.o60_sum += _bc(cls, o60, self.n_class + 1)
        self.o1_sum += _bc(cls, o1, self.n_class + 1)
        self.shared_pairs += np.bincount(cls[n_shared > 0], minlength=self.n_class + 1)
        self._pairs.append({"n_shared_towers": n_shared.astype(np.int32), "o60": o60, "o1": o1,
                            "d_class": np.where(cls == self.n_class, -1, cls).astype(np.int16)})

    def finish(self) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict]:
        """(oracle arrays, per-pair arrays, checks)."""
        k, G, L = self.n_class + 1, self.G, self.L
        Wg = np.triu(self.Wg, k=1).reshape(k, G, L + 1, L + 1)
        W = Wg.sum(axis=1)
        M = self.Mg.reshape(k, G)
        lfg = self.layer_frac_g.reshape(k, G, L)
        Wt = np.triu(self.Wt, k=1).reshape(k, G, L + 1, L + 1)
        Mt = self.Mt.reshape(k, G)
        lft = self.layer_frac_t.reshape(k, G, L)
        o60_w = np.array([np.trace(W[c], offset=1) for c in range(W.shape[0])])
        o1_w = W[:, 0, L].copy()

        def rel(a, b):
            scale = np.maximum(np.abs(b), 1e-300)
            return float(np.max(np.where(np.abs(a - b) > 0, np.abs(a - b) / scale, 0.0))) if a.size else 0.0

        checks = dict(self.checks)
        checks["max_rel_o60_direct_minus_w"] = rel(o60_w, self.o60_sum)
        checks["max_rel_o1_direct_minus_w"] = rel(o1_w, self.o1_sum)
        checks["shared_towers"] = int(self.shared_towers)
        # every pair is in the shower groups once, and a second time when its showers fall in two groups
        checks["touch_group_pairs_mismatch"] = int(np.abs(Mt.sum(axis=1) - M.sum(axis=1)
                                                          - self.pairs_in_two_shower_groups).sum())
        arrays = {"W": W, "M": M.sum(axis=1), "o60_direct_sum": self.o60_sum.copy(),
                  "o1_direct_sum": self.o1_sum.copy(), "o60_from_w": o60_w, "o1_from_w": o1_w,
                  "layer_frac_sum": lfg.sum(axis=1), "pairs_with_shared_tower": self.shared_pairs.copy(),
                  "d_edges_mm": np.asarray(self.d_edges),
                  "W_groups": Wg, "M_groups": M.copy(), "layer_frac_sum_groups": lfg.copy(),
                  "W_touch_groups": Wt, "M_touch_groups": Mt.copy(), "layer_frac_sum_touch_groups": lft.copy(),
                  "pairs_in_two_shower_groups": self.pairs_in_two_shower_groups.copy(),
                  "n_groups": np.array(G)}
        pairs = {k: np.concatenate([p[k] for p in self._pairs]) for k in self._pairs[0]} if self._pairs else {}
        return arrays, pairs, checks


def _d_class(d, edges):
    d = np.asarray(d, dtype=np.float64)
    idx = np.searchsorted(np.asarray(edges), d, side="right") - 1
    bad = ~np.isfinite(d) | (d < 0)
    return np.where(bad, -1, np.minimum(idx, len(edges) - 2)).astype(np.int16)
