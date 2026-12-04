"""Tests for sci_zone_sampler — sample a value map per zone (mask or label map)."""
import importlib.util
import os
import sys

import numpy as np
import pandas as pd

_ENGINE = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, _ENGINE)

from registry import NODE_CLASS_REGISTRY  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'plugins.sci_zone_sampler', os.path.join(_ENGINE, 'plugins', 'sci_zone_sampler.py'))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)


def _run(inputs, **params):
    return NODE_CLASS_REGISTRY['sci_zone_sampler']().process(inputs, params)


def _half_split():
    values = np.zeros((20, 40), np.float32)
    values[:, :20] = 10.0
    values[:, 20:] = 20.0
    mask = np.zeros((20, 40), np.uint8)
    mask[:, :20] = 255
    return values, mask


def test_mask_gives_inside_and_outside_stats():
    values, mask = _half_split()

    out = _run({'values': values, 'mask': mask}, samples_per_zone=0)

    stats = out['stats']
    assert stats['inside_median'] == 10.0
    assert stats['outside_median'] == 20.0
    assert stats['inside_area_pct'] == 50.0
    assert stats['inside_n_px'] == 400
    assert out['ratio'] == 0.5
    assert list(out['table'].columns) == ['inside', 'outside']


def test_sampling_is_equal_per_zone_and_reproducible():
    rng = np.random.default_rng(1)
    values = rng.normal(size=(100, 100)).astype(np.float32)
    mask = np.zeros((100, 100), np.uint8)
    mask[:30] = 255  # 3000 px inside, 7000 outside

    a = _run({'values': values, 'mask': mask}, samples_per_zone=500, seed=3)['table']
    b = _run({'values': values, 'mask': mask}, samples_per_zone=500, seed=3)['table']

    assert a['inside'].count() == 500
    assert a['outside'].count() == 500
    pd.testing.assert_frame_equal(a, b)


def test_sample_size_larger_than_zone_keeps_whole_zone():
    values, mask = _half_split()

    table = _run({'values': values, 'mask': mask}, samples_per_zone=10_000)['table']

    assert table['inside'].count() == 400


def test_label_map_zones_with_custom_names_ignore_background():
    values = np.arange(30, dtype=np.float32).reshape(3, 10)
    zones = np.zeros((3, 10), np.int32)
    zones[0], zones[1], zones[2] = 1, 2, 0  # row 2 = background

    out = _run({'values': values, 'zones': zones}, zone_names='1=plain,2=knobs', samples_per_zone=0)

    assert list(out['table'].columns) == ['plain', 'knobs']
    assert out['stats']['plain_median'] == 4.5
    assert out['stats']['knobs_median'] == 14.5
    assert 'background' not in ''.join(out['stats'])


def test_long_layout_has_zone_and_value_columns():
    values, mask = _half_split()

    table = _run({'values': values, 'mask': mask}, samples_per_zone=0, layout='Long')['table']

    assert list(table.columns) == ['zone', 'value']
    assert set(table['zone']) == {'inside', 'outside'}
    assert len(table) == 800


def test_color_image_uses_selected_channel():
    image = np.zeros((10, 10, 3), np.uint8)
    image[..., 2] = 200  # red in BGR
    mask = np.full((10, 10), 255, np.uint8)

    out = _run({'values': image, 'mask': mask}, channel='Red', samples_per_zone=0)

    assert out['stats']['inside_median'] == 200.0


def test_mask_is_resized_to_values():
    values, mask = _half_split()
    small_mask = mask[::2, ::2]

    out = _run({'values': values, 'mask': small_mask}, samples_per_zone=0)

    assert out['stats']['inside_median'] == 10.0


def test_non_finite_values_are_ignored():
    values, mask = _half_split()
    values[0, 0] = np.nan
    values[0, 1] = np.inf

    out = _run({'values': values, 'mask': mask}, samples_per_zone=0)

    assert out['stats']['inside_n_px'] == 398


def test_without_zones_everything_is_one_zone():
    values, _ = _half_split()

    out = _run({'values': values}, samples_per_zone=0)

    assert list(out['table'].columns) == ['all']
    assert out['stats']['all_median'] == 15.0
    assert out['ratio'] == 1.0


def test_missing_values_returns_empty():
    assert _run({'values': None}) == {}
