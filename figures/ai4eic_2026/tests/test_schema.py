"""The v3 layout against calosrv's v2 hit layout and the binning helpers."""

import math

import numpy as np

from ai4eic import schema


def test_v3_is_calosrv_v2_without_the_contribution_times():
    from calosrv.db import ddl

    v2 = [name for name, _ in ddl.HIT_COLUMNS_V2]
    assert len(v2) == 69
    assert set(v2) == set(schema.COLUMNS) | set(schema.CONTRIBUTION_TIMES)
    assert len(set(schema.COLUMNS)) == 67


def test_zero_columns_are_the_local_and_trans_networks():
    assert all("_local_" in c or "_trans_" in c for c in schema.ZERO_COLUMNS)
    assert not any(c.startswith(("angle_absolute", "energy_absolute", "segmentation_absolute"))
                   for c in schema.ZERO_COLUMNS)


def test_readouts_cover_sixty_layers():
    for widths in [*schema.READOUTS.values(), *schema.OTHER_PARTITIONS.values()]:
        assert sum(widths) == schema.N_LAYERS


def test_d_class_edges_and_nan():
    d = np.array([0.0, 9.99, 10.0, 79.9, 80.0, 999.0, 1000.0, 5000.0, np.nan, -1.0])
    idx = schema.d_class(d)
    edges = schema.D_EDGES_MM
    for value, k in zip(d[:8], idx[:8]):
        assert edges[k] <= value < edges[k + 1]
    assert list(idx[8:]) == [-1, -1]
    assert edges[-1] == math.inf


def test_p_bin_puts_80_in_the_top_bin():
    p = np.array([0.0, 4.999, 5.0, 79.9, 80.0, 80.01, -0.1, np.nan])
    assert list(schema.p_bin(p, 5.0)) == [0, 0, 1, 15, 15, -1, -1, -1]
    assert list(schema.p_bin(np.array([79.0, 80.0]), 10.0)) == [7, 7]


def test_rebuild_frames_rotates_the_direction_onto_w():
    theta, phi = 0.3, 1.1
    direction = np.array([math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta)])
    c = 100.0 * direction
    (xt, yt, zt), (xl, yl, zl) = schema.rebuild_frames(c[0], c[1], c[2], (0.0, 0.0, 0.0), theta, phi)
    assert np.allclose([xt, yt, zt], c)
    assert np.allclose([xl, yl, zl], [0.0, 0.0, 100.0], atol=1e-9)
