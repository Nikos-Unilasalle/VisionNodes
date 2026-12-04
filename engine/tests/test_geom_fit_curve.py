import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import importlib.util
import cv2
import numpy as np
from registry import NODE_CLASS_REGISTRY

_plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'plugins', 'geom_fit_curve.py')
_spec = importlib.util.spec_from_file_location('plugins.geom_fit_curve', _plugin_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

FitCurveNode = NODE_CLASS_REGISTRY['geom_fit_curve']

MODEL_POLY_X, MODEL_POLY_Y, MODEL_SPLINE, MODEL_CIRCLE, MODEL_ELLIPSE = range(5)


def _params(**overrides):
    base = {'model': MODEL_POLY_X, 'degree': 2, 'robust': False,
            'threshold': 2.0, 'iterations': 300, 'smoothing': 1.0, 'samples': 200}
    return {**base, **overrides}


def _parabola_points(n=80, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    xs = np.linspace(10, 190, n)
    ys = 0.01 * (xs - 100) ** 2 + 20 + rng.normal(0, noise, n)
    return [{'x': float(x), 'y': float(y)} for x, y in zip(xs, ys)]


def test_polynomial_recovers_parabola_coefficients():
    res = FitCurveNode().process({'points': _parabola_points()}, _params())

    a, b, c = res['coeffs']
    assert abs(a - 0.01) < 1e-6
    assert abs(b - (-2.0)) < 1e-4
    assert abs(c - 120.0) < 1e-2
    assert res['rmse'] < 1e-6
    assert res['inliers'] == 80


def test_ransac_ignores_outliers_where_least_squares_fails():
    pts = _parabola_points(n=100)
    outliers = [{'x': float(x), 'y': 110.0} for x in np.linspace(70, 130, 30)]
    data = {'points': pts + outliers}

    l2 = FitCurveNode().process(data, _params(robust=False))
    robust = FitCurveNode().process(data, _params(robust=True))

    assert abs(robust['coeffs'][0] - 0.01) < 1e-3
    assert abs(l2['coeffs'][0] - 0.01) > 2e-3
    assert robust['inliers'] >= 100


def test_polynomial_x_of_y_fits_vertical_curve():
    ys = np.linspace(0, 100, 50)
    pts = [{'x': float(0.5 * y + 3), 'y': float(y)} for y in ys]

    res = FitCurveNode().process({'points': pts}, _params(model=MODEL_POLY_Y, degree=1))

    assert abs(res['coeffs'][0] - 0.5) < 1e-6
    assert abs(res['coeffs'][1] - 3.0) < 1e-4


def test_circle_from_mask_outline():
    mask = np.zeros((200, 200), np.uint8)
    cv2.circle(mask, (90, 110), 60, 255, 1)

    res = FitCurveNode().process({'mask': mask}, _params(model=MODEL_CIRCLE))

    cx, cy, r = res['coeffs']
    assert abs(cx - 90) < 1.0 and abs(cy - 110) < 1.0 and abs(r - 60) < 1.0
    assert res['rmse'] < 1.0


def test_ellipse_from_mask_outline():
    mask = np.zeros((240, 240), np.uint8)
    cv2.ellipse(mask, (120, 120), (80, 40), 30, 0, 360, 255, 1)

    res = FitCurveNode().process({'mask': mask}, _params(model=MODEL_ELLIPSE))

    cx, cy, major, minor, _angle = res['coeffs']
    assert abs(cx - 120) < 1.5 and abs(cy - 120) < 1.5
    assert abs(major - 160) < 3 and abs(minor - 80) < 3


def test_spline_follows_s_curve_from_skeleton_mask():
    mask = np.zeros((200, 200), np.uint8)
    t = np.linspace(0, 2 * np.pi, 400)
    xs = (20 + t * 25).astype(int)
    ys = (100 + 50 * np.sin(t)).astype(int)
    mask[ys, xs] = 255

    res = FitCurveNode().process({'mask': mask}, _params(model=MODEL_SPLINE))

    assert len(res['curve']) == 200
    assert res['rmse'] < 1.5
    ends = {round(res['curve'][0]['x']), round(res['curve'][-1]['x'])}
    assert min(ends) <= 22 and max(ends) >= 175


def test_curve_output_and_overlay_shapes():
    img = np.zeros((100, 220, 3), np.uint8)
    res = FitCurveNode().process({'points': _parabola_points(), 'image': img}, _params(samples=50))

    assert len(res['curve']) == 50
    assert set(res['curve'][0]) == {'x', 'y'}
    assert res['main'].shape == img.shape
    assert res['main'].any()
    assert not img.any()  # input untouched


def test_too_few_points_returns_empty_result():
    res = FitCurveNode().process({'points': [{'x': 1, 'y': 2}]}, _params(degree=3))

    assert res['curve'] == []
    assert res['coeffs'] == []
    assert res['inliers'] == 0


def test_no_input_returns_empty_result():
    res = FitCurveNode().process({}, _params())

    assert res['main'] is None
    assert res['curve'] == []


def test_ransac_polynomial_emits_no_rank_warning():
    import warnings
    pts = _parabola_points(n=60) + [{'x': 100.0, 'y': 100.0}, {'x': 100.0, 'y': 101.0}]

    with warnings.catch_warnings():
        warnings.simplefilter('error')
        res = FitCurveNode().process({'points': pts}, _params(robust=True, degree=3))

    assert len(res['coeffs']) == 4


def test_overlay_label_fits_narrow_image():
    mask = np.zeros((60, 60), np.uint8)
    cv2.circle(mask, (30, 30), 20, 255, 1)

    res = FitCurveNode().process({'mask': mask}, _params(model=MODEL_CIRCLE))

    assert res['main'].shape == (60, 60, 3)
    assert abs(res['coeffs'][2] - 20) < 1.0
