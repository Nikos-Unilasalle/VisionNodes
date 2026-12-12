"""Tests for Mask to Polygon and Polygon Properties."""
import importlib.util
import os
import sys

import cv2
import numpy as np
import pytest

_ENGINE = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, _ENGINE)

from registry import NODE_CLASS_REGISTRY  # noqa: E402


def _load(name):
    path = os.path.join(_ENGINE, 'plugins', f'{name}.py')
    spec = importlib.util.spec_from_file_location(f'plugins.{name}', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_m2p = _load('geom_mask_to_polygon')
_props = _load('geom_polygon_props')


def _run(type_id, inputs, **params):
    return NODE_CLASS_REGISTRY[type_id]().process(inputs, params)


def test_rectangle_exact():
    # 4 x 2 rectangle, corner at (1, 1).
    p = _props.polygon_properties([[1, 1], [5, 1], [5, 3], [1, 3]])
    assert p['area'] == pytest.approx(8)
    assert (p['cx'], p['cy']) == (pytest.approx(3), pytest.approx(2))
    assert p['perimeter'] == pytest.approx(12)
    assert p['ixx'] == pytest.approx(4 * 2 ** 3 / 12)
    assert p['iyy'] == pytest.approx(2 * 4 ** 3 / 12)
    assert p['ixy'] == pytest.approx(0, abs=1e-9)


def test_orientation_does_not_matter():
    cw = [[0, 0], [0, 3], [6, 0]]
    ccw = cw[::-1]
    a, b = _props.polygon_properties(cw), _props.polygon_properties(ccw)
    for k in ('area', 'cx', 'cy', 'ixx', 'iyy', 'ixy'):
        assert a[k] == pytest.approx(b[k])
    assert a['area'] == pytest.approx(9)
    assert (a['cx'], a['cy']) == (pytest.approx(2), pytest.approx(1))


def test_trapezoid_wall_typed_vertices_bottom_left():
    # Wall section: base 2, top 1, height 3, vertical back (y up, metres).
    out = _run('geom_polygon_props', {}, vertices='0,0; 2,0; 1,3; 0,3',
               y_up=True, origin=1, unit='m')
    d = out['data']
    assert d['area'] == pytest.approx(4.5)
    # Centroid of a right trapezoid: y = h(b + 2a) / 3(a + b) with a = top, b = base.
    assert d['cy'] == pytest.approx(3 * (2 + 2 * 1) / (3 * (1 + 2)))
    # Rectangle 1x3 (cx 0.5) + triangle of area 1.5 (cx 4/3).
    assert d['cx'] == pytest.approx((3 * 0.5 + 1.5 * 4 / 3) / 4.5)
    assert out['main'] is not None


def test_several_polygons_and_scale():
    polys = [{'label': 'a', 'pts': [[0, 0], [10, 0], [10, 10], [0, 10]]},
             {'label': 'b', 'pts': [[20, 0], [40, 0], [40, 10], [20, 10]]}]
    out = _run('geom_polygon_props', {'polygons': polys, 'px_per_unit': 10.0})
    assert [r['area'] for r in out['table']] == [pytest.approx(1), pytest.approx(2)]
    assert out['table'][1]['cx'] == pytest.approx(3)


def test_offset_keeps_sharp_corners():
    sq = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], float)
    big = _m2p.offset_polygon(sq, 1.0)
    assert _props.polygon_properties(big)['area'] == pytest.approx(144)
    small = _m2p.offset_polygon(sq[::-1], -1.0)
    assert _props.polygon_properties(small)['area'] == pytest.approx(64)


def test_mask_to_polygon_matches_pixel_area_and_centroid():
    mask = np.zeros((300, 300), np.uint8)
    tri = np.array([[50, 250], [250, 250], [80, 40]], np.int32)
    cv2.fillPoly(mask, [tri], 255)
    # Debris that must be dropped.
    cv2.circle(mask, (270, 30), 5, 255, -1)
    out = _run('geom_mask_to_polygon', {'mask': mask}, max_polygons=1, epsilon=1.5, offset=0.5)
    assert out['count'] == 1
    assert 3 <= out['polygons'][0]['n_vertices'] <= 5
    props = _run('geom_polygon_props', {'polygons': out['polygons']})['data']
    blob = mask.copy()
    cv2.circle(blob, (270, 30), 6, 0, -1)
    ys, xs = np.nonzero(blob)
    assert props['area'] == pytest.approx(len(xs), rel=0.01)
    assert props['cx'] == pytest.approx(xs.mean(), abs=0.5)
    assert props['cy'] == pytest.approx(ys.mean(), abs=0.5)


def test_order_left_to_right_and_empty():
    mask = np.zeros((100, 300), np.uint8)
    cv2.rectangle(mask, (200, 10), (280, 90), 255, -1)   # larger, right
    cv2.rectangle(mask, (10, 10), (60, 60), 255, -1)     # smaller, left
    out = _run('geom_mask_to_polygon', {'mask': mask}, max_polygons=5, order=1)
    assert out['count'] == 2
    assert out['polygons'][0]['pts'][0][0] < 100
    assert _run('geom_polygon_props', {})['table'] == []
    assert _run('geom_mask_to_polygon', {'mask': None})['count'] == 0
