"""extract.py's aggregates, read for plot.py: one :class:`Species` per folder, with its single showers.

**Single showers.** The energy and angle networks ran on each shower alone, and one shower can sit in several test
pairs, so the single-shower figures (F1, F7's energy and angle) use the showers de-duplicated by their truth
(p, θ, φ) (:meth:`Species.singles`). A repeated key must carry the same E_vis, p̂ and θ̂ of every readout; a key
whose repeats differ is a collision: counted, and each distinct version kept.

**Folds.** The energy-sum calibration is cross-fitted on two folds (``stats.cross_fit``). A shower's fold is a hash
of its key alone (:func:`fold_of`), so the same shower takes the same fold, and so the same out-of-fold calibration,
wherever it appears: in F1's single showers and in F6's pairs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np

from . import schema
from .accum_attention import splitmix64


def _bits32(a) -> np.ndarray:
    """float32 bit patterns, −0.0 read as +0.0."""
    return (np.asarray(a, dtype=np.float32) + np.float32(0.0)).view(np.uint32)


def key_bits(p, theta, phi) -> np.ndarray:
    """(n, 3) uint32: the float32 bits of a shower's incident p, θ and φ, its identity in the test set."""
    return np.column_stack([_bits32(p), _bits32(theta), _bits32(phi)])


def fold_of(bits: np.ndarray) -> np.ndarray:
    """The calibration fold (0 or 1, int8) of each key: a splitmix64 hash of its three words."""
    b = np.asarray(bits).astype(np.uint64)
    with np.errstate(over="ignore"):
        h = splitmix64(b[:, 0] | (b[:, 1] << np.uint64(32)))
        h = splitmix64(h ^ b[:, 2])
    return (h & np.uint64(1)).astype(np.int8)


@dataclass(frozen=True)
class Singles:
    """The de-duplicated showers of a species, in stream order of their first appearance.

    ``index`` the slot of each unique shower's first occurrence; ``inverse`` each slot's unique shower;
    ``multiplicity`` how many slots repeat each; ``collisions`` the keys (p, θ, φ) carried by more than one distinct
    shower, and ``collided`` the distinct showers under them (all kept).
    """

    index: np.ndarray
    inverse: np.ndarray
    multiplicity: np.ndarray
    collisions: int
    collided: int
    n_slots: int

    @property
    def n(self) -> int:
        return int(self.index.size)

    def as_dict(self) -> dict:
        return {"slots": self.n_slots, "unique_showers": self.n, "max_repeats": int(self.multiplicity.max(initial=0)),
                "repeated_showers": int(np.count_nonzero(self.multiplicity > 1)),
                "key_collisions": self.collisions, "showers_under_collided_keys": self.collided,
                "rule": "unique by (p, theta, phi); a key whose repeats differ in E_vis, p-hat or theta-hat of any "
                        "readout is a collision, counted, every distinct version kept"}


def dedup(key: np.ndarray, values: list[np.ndarray]) -> Singles:
    """Unique showers by key and the values that must agree (float32 bits of each)."""
    key = np.asarray(key, dtype=np.uint32)
    rows = np.column_stack([key] + [_bits32(v) for v in values]) if values else key
    n = rows.shape[0]
    if n == 0:
        z = np.zeros(0, np.int64)
        return Singles(z, z, z, 0, 0, 0)
    uniq, first, inv, counts = np.unique(rows, axis=0, return_index=True, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    order = np.argsort(first, kind="stable")
    remap = np.empty(order.size, np.int64)
    remap[order] = np.arange(order.size)
    _, kcount = np.unique(uniq[:, :3], axis=0, return_counts=True)
    return Singles(first[order].astype(np.int64), remap[inv], counts[order].astype(np.int64),
                   int(np.count_nonzero(kcount > 1)), int(kcount[kcount > 1].sum()), int(n))


def _load_npz(path: Path) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


@dataclass
class Species:
    """One species' aggregates: ``slots`` (showers.npz), ``pairs``, ``oracle``, ``attention`` and ``meta``."""

    name: str
    root: Path
    meta: dict
    slots: dict[str, np.ndarray]
    pairs: dict[str, np.ndarray]
    oracle: dict[str, np.ndarray]
    attention: dict[str, np.ndarray]

    @property
    def readouts(self) -> tuple[str, ...]:
        return tuple(self.meta["readouts"])

    @property
    def n_pairs(self) -> int:
        return int(self.pairs["event"].size)

    @property
    def n_slots(self) -> int:
        return int(self.slots["event"].size)

    @property
    def pair_of_slot(self) -> np.ndarray:
        """Each slot's pair index (slot k of a pair is 2·pair + is_B)."""
        return np.arange(self.n_slots, dtype=np.int64) // 2

    def slot(self, name: str, readout: str | None = None) -> np.ndarray:
        """A per-slot array as float64 (``readout`` for the ``name__readout`` arrays)."""
        k = name if readout is None else f"{name}__{readout}"
        return np.asarray(self.slots[k], dtype=np.float64)

    @cached_property
    def key(self) -> np.ndarray:
        return key_bits(self.slots["p"], self.slots["theta"], self.slots["phi"])

    @cached_property
    def fold(self) -> np.ndarray:
        return fold_of(self.key)

    @cached_property
    def singles(self) -> Singles:
        vals = [self.slots["e_vis"]]
        for r in self.readouts:
            vals += [self.slots[f"p_hat__{r}"], self.slots[f"theta_hat__{r}"]]
        return dedup(self.key, vals)

    def d_class_mask(self, lo: float, hi: float, per: str = "slot") -> np.ndarray:
        """Slots (or pairs) whose separation D lies in [lo, hi) mm; NaN D in none."""
        d = np.asarray(self.slots["d"] if per == "slot" else self.pairs["d"], dtype=np.float64)
        return np.isfinite(d) & (d >= lo) & (d < hi)


def load(root: Path | str, species: str) -> Species:
    """Read ``<root>/<species>/``; raise FileNotFoundError naming what is missing."""
    d = Path(root) / species
    need = ["meta.json", "showers.npz", "pairs.npz", "oracle.npz", "attention.npz"]
    missing = [f for f in need if not (d / f).is_file()]
    if missing:
        raise FileNotFoundError(f"{d}: missing {', '.join(missing)} (run extract.py for {species})")
    meta = json.loads((d / "meta.json").read_text())
    sp = Species(species, d, meta, _load_npz(d / "showers.npz"), _load_npz(d / "pairs.npz"),
                 _load_npz(d / "oracle.npz"), _load_npz(d / "attention.npz"))
    if sp.n_slots != 2 * sp.n_pairs:
        raise ValueError(f"{d}: {sp.n_slots} shower slots for {sp.n_pairs} pairs")
    return sp


def available(root: Path | str) -> list[str]:
    """The species with aggregates under ``root``, in the schema's order."""
    return [s for s in schema.SPECIES if (Path(root) / s / "meta.json").is_file()]


def provenance(root: Path | str) -> dict:
    p = Path(root) / "provenance.json"
    return json.loads(p.read_text()) if p.is_file() else {}
