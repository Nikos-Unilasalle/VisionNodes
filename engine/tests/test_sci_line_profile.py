"""Tests for sci_line_profile — profile output must be a DataFrame (data port)."""
import importlib.util
import os
import sys

import numpy as np
import pandas as pd

_ENGINE = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, _ENGINE)

from registry import NODE_CLASS_REGISTRY  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'plugins.sci_line_profile', os.path.join(_ENGINE, 'plugins', 'sci_line_profile.py'))
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)


def _run(image, **params):
    return NODE_CLASS_REGISTRY['sci_line_profile']().process({'image': image}, params)


def _ramp():
    """Horizontal ramp: value = column index."""
    return np.tile(np.arange(101, dtype=np.uint8), (11, 1))


def test_profile_is_dataframe_with_position_columns():
    out = _run(_ramp(), x1=0.0, y1=50.0, x2=100.0, y2=50.0, samples=11)

    df = out['profile']
    assert isinstance(df, pd.DataFrame)
    assert list(df.columns) == ['sample', 'distance_px', 'x', 'y', 'value']
    assert len(df) == 11


def test_profile_values_and_distance_follow_the_line():
    out = _run(_ramp(), x1=0.0, y1=50.0, x2=100.0, y2=50.0, samples=11)

    df = out['profile']
    np.testing.assert_allclose(df['value'], np.arange(0, 101, 10))
    np.testing.assert_allclose(df['distance_px'], np.arange(0, 101, 10))
    assert df['distance_px'].iloc[-1] == 100.0


def test_float_map_keeps_its_values():
    image = np.full((20, 20), 3.25, np.float32)

    df = _run(image, x1=0.0, y1=0.0, x2=90.0, y2=90.0, samples=5)['profile']

    np.testing.assert_allclose(df['value'], 3.25)


def test_value_column_uses_selected_channel():
    image = np.zeros((10, 10, 3), np.uint8)
    image[..., 2] = 200  # red in BGR

    df = _run(image, channel=1, samples=4)['profile']

    np.testing.assert_allclose(df['value'], 200.0)


def test_chart_and_overlay_still_rendered():
    out = _run(_ramp())

    assert out['main'].shape == (11, 101, 3)
    assert out['chart'].ndim == 3


def test_missing_image_returns_empty_outputs():
    assert _run(None) == {'main': None, 'chart': None, 'profile': None}
