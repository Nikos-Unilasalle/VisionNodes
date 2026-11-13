"""Cave Pearls Analysis template, plus the two node changes it relies on:
Circle Verify 'Labels Radius' and Mask Operations accepting a label map."""
import json
import os
import sys

import cv2
import numpy as np
import pytest

_TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(_TESTS))
sys.path.insert(0, _TESTS)

import vn_headless as H  # noqa: E402

H.load_plugins()
from registry import NODE_CLASS_REGISTRY  # noqa: E402

TEMPLATE = os.path.join(REPO, 'public', 'templates', 'cave_pearls_analysis.vn')
SAMPLE = os.path.join(REPO, 'samples', 'cave_pearls.jpg')


def _node(type_id):
    return NODE_CLASS_REGISTRY[type_id]()


def _bead_image():
    img = np.full((200, 200), 210, np.uint8)
    for x in (50, 130):
        cv2.circle(img, (x, 100), 30, 70, 3)
    return img


def test_circle_verify_label_scale_shrinks_labels_only():
    img = _bead_image()
    cand = [{'pts': [[x / 200, 0.5]], 'radius': 30, 'relative': True} for x in (50, 130)]
    full = _node('feat_circle_verify').process({'image': img, 'circles': cand}, {})
    core = _node('feat_circle_verify').process({'image': img, 'circles': cand}, {'label_scale': 0.5})
    assert full['count'] == core['count'] == 2
    assert np.array_equal(full['mask'], core['mask'])              # mask keeps the full radius
    ratio = np.count_nonzero(core['labels_map']) / np.count_nonzero(full['labels_map'])
    assert 0.2 < ratio < 0.3                                       # (0.5 r)² / r²
    assert set(np.unique(core['labels_map'])) == {0, 1, 2}


def test_mask_operations_keeps_every_label_of_a_marker_map():
    labels = np.zeros((20, 20), np.int32)
    labels[2:6, 2:6] = 256          # would wrap to 0 with astype(uint8)
    labels[10:14, 10:14] = 3
    out = _node('mask_operations').process({'mask_a': labels, 'mask_b': None}, {'operation': 0})['mask']
    assert out[3, 3] == 255 and out[11, 11] == 255 and out[0, 0] == 0


@pytest.mark.skipif(not os.path.exists(SAMPLE), reason='sample image missing')
def test_cave_pearls_template_runs_end_to_end():
    with open(TEMPLATE) as fh:
        vn = json.load(fh)
    res = H.run(vn)
    assert not res['stats'].get('__error__')
    stats = res['stats']['out_stats']
    # Sample photo: ~400 pearls of 4-23 mm inside the frame (5 cm between the red marks).
    assert 300 < stats['Pearl count'] < 550
    assert 7 < stats['D50 (median) (mm)'] < 13
    assert stats['Max diameter (mm)'] < 30                         # no sand patch counted as a pearl
    assert 0.7 < stats['Median circularity'] < 0.92
    # Pearl outlines come from the mask: Watershed must not eat the rims.
    pearls = res['pearl_mask']['main'] > 0
    lost = np.count_nonzero(pearls & (res['clean']['markers_out'] <= 0)) / np.count_nonzero(pearls)
    assert lost < 0.15
    groups = [res['kmeans']['stats'][f'group_{i}'] for i in range(3)]
    assert all(g['count'] > 30 for g in groups)
    assert groups[0]['center'] < groups[1]['center'] < groups[2]['center']
    report = res['report']['report']
    assert 'Sorting σφ (Folk & Ward)' in report and 'Sphere Count' in report


@pytest.mark.skipif(not os.path.exists(SAMPLE), reason='sample image missing')
def test_cave_pearls_template_ignores_camera_resolution(tmp_path):
    # Pixel settings are tuned for a 2000 px wide image; a full-resolution original
    # (here the sample upscaled 3x, like a 6240 px camera file) must give the same pearls.
    big = cv2.resize(cv2.imread(SAMPLE), None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    path = str(tmp_path / 'big.jpg')
    cv2.imwrite(path, big)
    with open(TEMPLATE) as fh:
        vn = json.load(fh)
    ref = H.run(vn)['stats']['out_stats']
    res = H.run(vn, {'src': {'path': path}})['stats']['out_stats']
    assert abs(res['Pearl count'] - ref['Pearl count']) <= 0.1 * ref['Pearl count']
    assert abs(res['D50 (median) (mm)'] - ref['D50 (median) (mm)']) < 1.0
