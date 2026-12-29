"""containment: the active face from the occupied cells, the ring's inner gaps filled, and each axis's containment."""

import numpy as np
import pytest

from ai4eic import containment, schema

LAYER_Z = schema.Z_FIRST_MM + schema.LAYER_PITCH_MM * np.arange(schema.N_LAYERS)


def _ring(r_in: float = 600.0, r_out: float = 1500.0, pitch: float = 48.0, drop=()) -> np.ndarray:
    """Cell centres on a square lattice through the origin, kept in the ring r_in ≤ r ≤ r_out, less ``drop``."""
    g = pitch * np.arange(-40, 41)
    x, y = np.meshgrid(g, g, indexing="ij")
    keep = (np.hypot(x, y) >= r_in) & (np.hypot(x, y) <= r_out)
    for dx, dy in drop:
        keep &= ~((np.abs(x - dx) < 1.0) & (np.abs(y - dy) < 1.0))
    return np.column_stack([x[keep], y[keep]])


def test_the_face_is_the_ring_of_cells():
    face = containment.face_from_cells(_ring())
    assert face.filled == 0                                   # a regular lattice leaves no gap at this radius
    assert face.covered(1000.0, 0.0) and face.covered(0.0, -1200.0)
    assert not face.covered(0.0, 0.0)                         # the beam hole
    assert not face.covered(300.0, 300.0)
    assert not face.covered(1700.0, 0.0)                      # beyond the outer edge
    assert not face.covered(5000.0, 0.0) and not face.covered(np.nan, 0.0)   # off the raster, undefined
    np.testing.assert_array_equal(face.covered([1000.0, 0.0], [0.0, 0.0]), [True, False])
    np.testing.assert_array_equal(face.covered([1000.0, 0.0], 0.0), [True, False])          # y broadcast


def test_a_cell_no_shower_hit_inside_the_ring_is_filled():
    full = containment.face_from_cells(_ring())
    gap = containment.face_from_cells(_ring(drop=[(960.0, 0.0)]))
    assert gap.filled > 0 and gap.n_cells == full.n_cells - 1
    assert gap.covered(960.0, 0.0)                           # inside the ring: active, not a hole
    np.testing.assert_array_equal(gap.cover, full.cover)


def test_an_axis_is_contained_only_inside_the_face_at_every_layer():
    face = containment.face_from_cells(_ring())
    theta = np.arctan([0.22, 0.35, 0.10, np.nan])            # inside; leaves through the outer edge; in the hole; none
    c = containment.axis_containment(face, theta, np.zeros(4), LAYER_Z)
    np.testing.assert_array_equal(c.contained, [True, False, False, False])
    assert c.n_in[0] == c.first_out[0] == schema.N_LAYERS
    # the second axis reaches r = 1500 + 36 mm (the cover radius) at z ≈ 4389 mm, layer ≈ 35
    assert 30 < c.first_out[1] < 40 and c.n_in[1] == c.first_out[1]
    assert c.n_in[2] == 0 and c.first_out[2] == 0
    assert c.n_in[3] == 0
    np.testing.assert_array_equal(c.leaking, ~c.contained)


def test_distinct_cells_round_float_noise_away():
    x = np.array([1.000001, 0.999999, 2.0], dtype=np.float32)
    y = np.array([5.0, 5.0, 5.0], dtype=np.float32)
    cells = containment.distinct_cells(x, y)
    assert cells.shape == (2, 2)
    np.testing.assert_allclose(cells, [[1.0, 5.0], [2.0, 5.0]])


def test_the_aggregates_face_is_the_full_tables_cells(synth_aggregates):
    cells, src = containment.cells_from_aggregates(synth_aggregates, list(schema.SPECIES))
    assert "face_cells.parquet" in src and cells.shape[1] == 2
    face = containment.face_for(synth_aggregates)
    assert face.n_cells == cells.shape[0]
    assert containment.face_for(synth_aggregates) is face        # cached per folder
    with pytest.raises(FileNotFoundError):
        containment.cells_from_aggregates(synth_aggregates, ["no_such_species"])
