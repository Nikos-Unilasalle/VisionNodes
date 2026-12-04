import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import importlib.util
import time
import cv2
import numpy as np
from registry import NODE_CLASS_REGISTRY

_plugin_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'plugins', 'cv_features.py')
_spec = importlib.util.spec_from_file_location('plugins.cv_features', _plugin_path)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

HoughCirclesNode = NODE_CLASS_REGISTRY['feat_hough_circles']

METHOD_CLASSIC, METHOD_FAST = 0, 1
N_CIRCLES = 30


def _params(**overrides):
    base = {'dp': 1.2, 'min_dist': 40.0, 'param1': 100.0, 'param2': 30.0, 'min_r': 0, 'max_r': 0,
            'viz_color': '#00FF00', 'thickness': 2}
    return {**base, **overrides}


def _discs(noise_sigma=0.0):
    img = np.full((540, 960), 40, np.uint8)
    for i in range(N_CIRCLES):
        cv2.circle(img, (60 + (i % 10) * 90, 100 + (i // 10) * 150), 25, 220, -1)
    if noise_sigma:
        rng = np.random.default_rng(0)
        img = np.clip(img + rng.normal(0, noise_sigma, img.shape), 0, 255).astype(np.uint8)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def test_classic_method_is_default_and_matches_opencv():
    img = _discs()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    expected = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1.2, 40.0, param1=100.0, param2=30.0,
                                minRadius=0, maxRadius=0)

    res = HoughCirclesNode().process({'image': img}, _params())

    assert res['count'] == len(expected[0])


def test_fast_method_finds_every_disc():
    res = HoughCirclesNode().process({'image': _discs()}, _params(method=METHOD_FAST, circularity=0.8))

    assert res['count'] == N_CIRCLES
    assert all(abs(c['radius'] - 25) <= 2 for c in res['circles_list'])


def test_fast_method_stays_fast_on_noisy_image():
    img = _discs(noise_sigma=25)

    t0 = time.perf_counter()
    res = HoughCirclesNode().process({'image': img}, _params(method=METHOD_FAST, pre_blur=5))
    elapsed = time.perf_counter() - t0

    assert elapsed < 3.0
    assert res['count'] >= N_CIRCLES * 0.8


def test_pre_blur_zero_leaves_classic_input_unchanged():
    img = _discs(noise_sigma=10)

    plain = HoughCirclesNode().process({'image': img}, _params(max_r=40))
    explicit = HoughCirclesNode().process({'image': img}, _params(max_r=40, pre_blur=0))

    assert plain['count'] == explicit['count']


def test_mask_border_does_not_create_circles():
    img = np.full((300, 300, 3), 128, np.uint8)  # flat image: no real circle
    mask = np.zeros((300, 300), np.uint8)
    cv2.circle(mask, (150, 150), 100, 255, -1)

    res = HoughCirclesNode().process({'image': img, 'mask': mask}, _params(param2=20))

    assert res['count'] == 0


def test_circles_centred_outside_mask_are_dropped():
    img = _discs()
    mask = np.zeros(img.shape[:2], np.uint8)
    mask[:, :480] = 255  # keep left half only

    res = HoughCirclesNode().process({'image': img, 'mask': mask}, _params(method=METHOD_FAST))

    w = img.shape[1]
    assert res['count'] > 0
    assert all(c['pts'][0][0] * w < 480 for c in res['circles_list'])


def test_boolean_and_unit_masks_are_accepted():
    img = _discs()
    for mask in (np.ones(img.shape[:2], bool), np.ones(img.shape[:2], np.uint8)):
        res = HoughCirclesNode().process({'image': img, 'mask': mask}, _params(method=METHOD_FAST))
        assert res['count'] == N_CIRCLES


def test_invalid_color_falls_back_instead_of_crashing():
    res = HoughCirclesNode().process({'image': _discs()}, _params(viz_color='#FFF', method=METHOD_FAST))

    assert res['count'] == N_CIRCLES


def test_no_input_returns_every_output_key():
    res = HoughCirclesNode().process({}, _params())

    assert set(res) == {'main', 'mask', 'labels_map', 'circles_list', 'count'}
    assert res['count'] == 0
