"""Which showers and pairs F8 draws, chosen from the aggregates alone, by rules fixed before any map is seen.

F8 (Martin, 2026-12-12, after the meeting with Novitzky) draws the networks' energy-weighted Grad-CAM and Shap-CAM in
the dashboard's **Local** frame (each shower moved to its entry point P₀ and rotated by its own R(θ, φ), so its
direction lies along +w; axes u, v, w): a **single particle** for the energy and angle networks, which see one shower,
and an **A/B pair** for the segmentation network, which sees both. The server extracts the hit rows of the events
chosen here (``extract_extra.py``); ``fig_f8`` draws them.

**Why a θ window.** The detector's layers are planes of constant z, so in one shower's Local frame each layer seam is
the tilted line w = s/cos θ + u tan θ on u–w (s the seam's depth below P₀), and its slope is the shower's own θ. An
ensemble of showers of different θ has no common seams (calosrv draws none on a Local ensemble). The ensemble is
therefore taken in a narrow θ window, ±:data:`THETA_HALF_WIDTH_DEG` about the median θ of the contained showers of the
momentum bin, so the seams of every shower in it lie within a few millimetres of the window centre's (the figure
states the largest offset over the drawn region).

**Single particle.** The de-duplicated showers (``Species.singles``) in the momentum bin ([lo, lo + 10) GeV/c, the
``--f8-bin``), contained (``containment``) and in the θ window; at most :data:`N_SINGLES`, the smallest hashes of their
truth key. ``fig_f8`` keeps those whose first populated layer is the detector's first (98.9% of pions), so the seams
are the readouts' own detector seams, and counts the rest. The one-event figure takes the most typical of them: the
smallest |p − median|/IQR + |median layer − median|/IQR + |θ − θ_c|/half-width; its four runners-up are extracted too.

**Pairs.** Pairs whose two showers are both contained, whose entry points (the 3-D centroids back-projected along
the true directions to the first layer, calosrv's ``entry_anchor``) are :data:`PAIR_D_ENTRY_MM` apart, with both
momenta in :data:`PAIR_P_GEV` and at least one shower, the *frame shower*, in the θ window (A when both are). The
one-event figure draws the whole pair in the frame shower's Local frame (every hit moved by the same rigid motion, so
the seams stay exact for both showers); its pair is the one of most equal momenta among the class's pairs with both
momenta in :data:`PICK_P_GEV` whose partner lies along u in that frame (|u| ≥ 2|v| for the partner's centroid), so the
u–w view shows the two showers side by side rather than one behind the other.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import containment, schema
from .aggregates import Species
from .hashing import hash_words

THETA_HALF_WIDTH_DEG = 0.5
P_BIN_WIDTH_GEV = 10.0
DEFAULT_BIN_GEV = 40.0
N_SINGLES = 1000
N_PAIRS = 300
N_PICKS = 5
PAIR_D_ENTRY_MM = (100.0, 200.0)
PAIR_P_GEV = (20.0, 60.0)
PICK_P_GEV = (35.0, 55.0)
#: The partner lies "along u" in the frame shower's Local frame when |u| ≥ this times |v|.
ALONG_U = 2.0

KIND_SINGLE = "single"
KIND_PAIR = "pair"


@dataclass
class Selection:
    species: str
    p_bin: tuple[float, float]
    theta_c_deg: float
    theta_window_deg: tuple[float, float]
    singles: np.ndarray          # slots, the ensemble (picks included)
    single_picks: np.ndarray     # slots, most typical first
    pairs: np.ndarray            # pair indices, the ensemble (picks included)
    pair_frame: np.ndarray       # the frame shower's slot of each pair in ``pairs``
    pair_picks: np.ndarray       # pair indices, the pick first
    info: dict = field(default_factory=dict)


def _hash_order(sp: Species, slots: np.ndarray) -> np.ndarray:
    """``slots`` ordered by a hash of their truth key (stable, independent of where they sit in the stream)."""
    k = sp.key[slots]
    h = hash_words([k[:, 0], k[:, 1], k[:, 2]])
    return slots[np.lexsort((slots, h))]


def _iqr(a: np.ndarray) -> float:
    q = np.percentile(a, [25, 75])
    return float(max(q[1] - q[0], 1e-9))


def entry_points(sp: Species) -> tuple[np.ndarray, np.ndarray]:
    """Each slot's entry point (x, y) at the first layer: calosrv's ``entry_anchor`` of its true centroid."""
    from calosrv.grid import frame as fr

    return fr.entry_anchor(sp.slot("c_true_x"), sp.slot("c_true_y"), sp.slot("c_true_z"), sp.slot("theta"),
                           sp.slot("phi"), schema.Z_FIRST_MM)


def bin_low(bin_gev: float) -> float:
    """The lower edge of the :data:`P_BIN_WIDTH_GEV` bin holding ``bin_gev`` (GeV/c)."""
    return math.floor(bin_gev / P_BIN_WIDTH_GEV) * P_BIN_WIDTH_GEV


def select(sp: Species, contained: np.ndarray, *, p_lo: float = DEFAULT_BIN_GEV) -> Selection:
    """F8's showers and pairs of one species; ``contained`` per slot (``containment.axis_containment``)."""
    p, th = sp.slot("p"), sp.slot("theta")
    th_deg = np.degrees(th)
    p_hi = p_lo + P_BIN_WIDTH_GEV
    uniq = sp.singles.index
    in_bin = uniq[(p[uniq] >= p_lo) & (p[uniq] < p_hi) & contained[uniq]]
    if in_bin.size == 0:
        raise ValueError(f"{sp.name}: no contained single shower in {p_lo:g}-{p_hi:g} GeV/c")
    theta_c = float(np.rint(np.median(th_deg[in_bin])))
    lo, hi = theta_c - THETA_HALF_WIDTH_DEG, theta_c + THETA_HALF_WIDTH_DEG
    window = in_bin[(th_deg[in_bin] >= lo) & (th_deg[in_bin] < hi)]

    # The one-event single: the most typical shower of the window in p, median depth and θ.
    d50 = sp.slots["depth_q"][:, 2].astype(np.float64)
    ok = window[d50[window] >= 0]
    if ok.size == 0:
        raise ValueError(f"{sp.name}: no contained single shower with a measured depth in the θ window "
                         f"{lo:g}–{hi:g}° of {p_lo:g}-{p_hi:g} GeV/c")
    score = (np.abs(p[ok] - np.median(p[ok])) / _iqr(p[ok])
             + np.abs(d50[ok] - np.median(d50[ok])) / _iqr(d50[ok])
             + np.abs(th_deg[ok] - theta_c) / THETA_HALF_WIDTH_DEG)
    picks = ok[np.lexsort((sp.slots["event"][ok], score))][:N_PICKS]
    ens = _hash_order(sp, window)[:N_SINGLES]
    singles = np.union1d(ens, picks)

    # Pairs.
    ex, ey = entry_points(sp)
    a = np.arange(0, sp.n_slots, 2)
    b = a + 1
    d_entry = np.hypot(ex[a] - ex[b], ey[a] - ey[b])
    a_in = (th_deg[a] >= lo) & (th_deg[a] < hi)
    b_in = (th_deg[b] >= lo) & (th_deg[b] < hi)
    cls = (contained[a] & contained[b] & (d_entry >= PAIR_D_ENTRY_MM[0]) & (d_entry < PAIR_D_ENTRY_MM[1])
           & (p[a] >= PAIR_P_GEV[0]) & (p[a] < PAIR_P_GEV[1]) & (p[b] >= PAIR_P_GEV[0]) & (p[b] < PAIR_P_GEV[1])
           & (a_in | b_in))
    pairs_all = np.flatnonzero(cls)
    frame_all = np.where(a_in[pairs_all], a[pairs_all], b[pairs_all])
    partner = frame_all ^ 1
    u, v = _partner_uv(sp, frame_all, partner, ex, ey)
    pa, pb = p[a[pairs_all]], p[b[pairs_all]]
    pick_ok = ((pa >= PICK_P_GEV[0]) & (pa < PICK_P_GEV[1]) & (pb >= PICK_P_GEV[0]) & (pb < PICK_P_GEV[1])
               & (np.abs(u) >= ALONG_U * np.abs(v)))
    cand = np.flatnonzero(pick_ok)
    order = np.lexsort((sp.pairs["event"][pairs_all[cand]], np.abs(pa[cand] - pb[cand])))
    pair_picks = pairs_all[cand[order]][:N_PICKS]
    ens_pairs = _hash_order(sp, a[pairs_all])[:N_PAIRS] // 2
    pairs = np.union1d(ens_pairs, pair_picks)
    pair_frame = frame_all[np.searchsorted(pairs_all, pairs)]

    info = {
        "p_bin_gev": [p_lo, p_hi],
        "theta_c_deg": theta_c,
        "theta_window_deg": [lo, hi],
        "theta_c_rule": "the median theta of the contained de-duplicated showers of the momentum bin, rounded to 1 deg",
        "singles": {"contained_in_bin": int(in_bin.size), "in_theta_window": int(window.size),
                    "extracted": int(singles.size), "cap": N_SINGLES,
                    "pick_rule": "smallest |p - median|/IQR + |median layer - median|/IQR + |theta - theta_c|/half-width",
                    "picks_event_origin": [[int(sp.slots["event"][s]), "AB"[int(s % 2)]] for s in picks]},
        "pairs": {"rule": (f"both showers contained, entry separation {PAIR_D_ENTRY_MM[0]:g}-{PAIR_D_ENTRY_MM[1]:g} mm, "
                           f"both p in {PAIR_P_GEV[0]:g}-{PAIR_P_GEV[1]:g} GeV/c, one shower in the theta window "
                           "(the frame shower; A when both are)"),
                  "in_class": int(pairs_all.size), "extracted": int(pairs.size), "cap": N_PAIRS,
                  "pick_rule": (f"both p in {PICK_P_GEV[0]:g}-{PICK_P_GEV[1]:g} GeV/c, the partner's centroid along u in "
                                f"the frame shower's Local frame (|u| >= {ALONG_U:g}|v|), most equal momenta"),
                  "pick_candidates": int(cand.size),
                  "picks_event": [int(sp.pairs["event"][k]) for k in pair_picks]},
    }
    return Selection(sp.name, (p_lo, p_hi), theta_c, (lo, hi), singles, picks, pairs, pair_frame, pair_picks, info)


def _partner_uv(sp: Species, frame: np.ndarray, partner: np.ndarray, ex: np.ndarray, ey: np.ndarray):
    """The partner's 3-D centroid in the frame shower's Local frame (u, v), the frame anchored at its entry point."""
    from calosrv.grid import frame as fr

    d = np.column_stack([sp.slot("c_true_x")[partner] - ex[frame], sp.slot("c_true_y")[partner] - ey[frame],
                         sp.slot("c_true_z")[partner] - schema.Z_FIRST_MM])
    r = fr.rotation_matrix(sp.slot("theta")[frame], sp.slot("phi")[frame])
    loc = np.einsum("nij,nj->ni", r, d)
    return loc[:, 0], loc[:, 1]


def events_table(sp: Species, sel: Selection) -> dict[str, np.ndarray]:
    """The rows the server extracts: (event_number, origin, kind); origin 0 = A, 1 = B, −1 = both (a pair)."""
    ev_s = sp.slots["event"][sel.singles].astype(np.int32)
    org_s = (sel.singles % 2).astype(np.int8)
    ev_p = sp.pairs["event"][sel.pairs].astype(np.int32)
    return {"event_number": np.concatenate([ev_s, ev_p]),
            "origin": np.concatenate([org_s, np.full(ev_p.size, -1, np.int8)]),
            "kind": np.array([KIND_SINGLE] * ev_s.size + [KIND_PAIR] * ev_p.size)}


def write_events(path, sp: Species, sel: Selection) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    t = events_table(sp, sel)
    pq.write_table(pa.table({"event_number": pa.array(t["event_number"], pa.int32()),
                             "origin": pa.array(t["origin"], pa.int8()),
                             "kind": pa.array(t["kind"].tolist(), pa.string())}), path)


def contained_slots(sp: Species, face: containment.Face) -> np.ndarray:
    """Each slot's containment, at the lattice's recorded layer z (``containment.of_species``'s rule, so F1 and F8
    call the same showers contained)."""
    return containment.axis_containment(face, sp.slot("theta"), sp.slot("phi"), containment.layer_z(sp.meta)).contained
