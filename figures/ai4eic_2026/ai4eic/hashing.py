"""The hashes and keys the accumulators and the aggregates share: splitmix64 and a shower's identity.

A shower of the v3 test pairs is known by its truth: the float32 bits of its incident p, θ and φ (−0.0 read as +0.0).
One shower can sit in several pairs, so every single-shower statistic de-duplicates by this key (``aggregates``) and
every hash below is a function of values alone, never of where a row sits in the stream, so no result depends on how
the stream is cut into chunks.
"""

from __future__ import annotations

import numpy as np

_M1, _M2, _M3 = np.uint64(0x9E3779B97F4A7C15), np.uint64(0xBF58476D1CE4E5B9), np.uint64(0x94D049BB133111EB)


def splitmix64(x: np.ndarray) -> np.ndarray:
    """The splitmix64 finaliser of uint64 inputs (wrapping arithmetic)."""
    with np.errstate(over="ignore"):
        z = np.asarray(x, dtype=np.uint64) + _M1
        z = (z ^ (z >> np.uint64(30))) * _M2
        z = (z ^ (z >> np.uint64(27))) * _M3
    return z ^ (z >> np.uint64(31))


def bits32(a) -> np.ndarray:
    """float32 bit patterns (uint32), −0.0 read as +0.0."""
    return (np.asarray(a, dtype=np.float32) + np.float32(0.0)).view(np.uint32)


def key_bits(p, theta, phi) -> np.ndarray:
    """(n, 3) uint32: the float32 bits of a shower's incident p, θ and φ, its identity in the test set."""
    return np.column_stack([bits32(p), bits32(theta), bits32(phi)])


def hash_words(words) -> np.ndarray:
    """One uint64 per row of uint32 words (a list of equal-length arrays): splitmix64 chained over them."""
    w = [np.asarray(v).astype(np.uint64) for v in words]
    if not w:
        raise ValueError("no words to hash")
    if len(w) == 1:
        return splitmix64(w[0])
    with np.errstate(over="ignore"):
        h = splitmix64(w[0] | (w[1] << np.uint64(32)))
        for v in w[2:]:
            h = splitmix64(h ^ v)
    return h
