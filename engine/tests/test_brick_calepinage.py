"""Brick calepinage: Shape Gate 'Classes' output and Stone Calepinage 'Hide'
for unclassified objects, plus the Brick Calepinage template end to end."""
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

SAMPLE = os.path.join(REPO, 'samples', 'stone_brick_wall.jpg')
sys.path.insert(0, os.path.join(REPO, 'scripts'))
import gen_brick_calepinage_vn as GEN  # noqa: E402


def _node(type_id):
    return NODE_CLASS_REGISTRY[type_id]()


def _rect(x, y, w, h):
    return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], np.int32).reshape(-1, 1, 2)


def _scene():
    """Three objects: a red brick-shaped rectangle, a red triangle (fragment),
    a grey rectangle (stone, not pre-selected by the red reference mask)."""
    img = np.full((100, 200, 3), 200, np.uint8)
    brick = _rect(10, 10, 60, 20)
    frag = np.array([[100, 10], [140, 10], [100, 50]], np.int32).reshape(-1, 1, 2)
    stone = _rect(10, 60, 60, 20)
    ref = np.zeros((100, 200), np.uint8)
    cv2.fillPoly(ref, [brick, frag], 255)
    # SAM emits contours as nested lists, which is what Stone Calepinage expects
    return img, [c.reshape(-1, 2).tolist() for c in (brick, frag, stone)], ref


def _gate_params():
    return {'use_circularity': False, 'use_rectangularity': True, 'min_rectangularity': 0.85,
            'use_aspect': True, 'min_aspect': 1.6, 'max_aspect': 4.5, 'min_size': 50,
            'class_name': 'Whole brick', 'others_class_name': 'Not whole'}


def test_shape_gate_class_and_others_split_every_object():
    img, contours, ref = _scene()
    out = _node('feat_shape_gate').process(
        {'image': img, 'contours': contours, 'ref_mask': ref}, _gate_params())
    assert out['class'] == {'Whole brick': [0]}
    # Others = everything but the class: fragment 1 (shape) and stone 2 (not pre-selected)
    assert out['others'] == {'Not whole': [1, 2]}


def test_shape_gate_class_defaults_to_kept_only():
    img, contours, ref = _scene()
    params = {k: v for k, v in _gate_params().items() if not k.endswith('class_name')}
    out = _node('feat_shape_gate').process(
        {'image': img, 'contours': contours, 'ref_mask': ref}, params)
    assert out['class'] == {'Kept': [0]}
    assert out['others'] == {'Others': [1, 2]}


def test_shape_gate_class_uses_the_user_name():
    img, contours, ref = _scene()
    params = {**_gate_params(), 'class_name': '  Brick ', 'others_class_name': ''}
    out = _node('feat_shape_gate').process(
        {'image': img, 'contours': contours, 'ref_mask': ref}, params)
    assert out['class'] == {'Brick': [0]}
    assert out['others'] == {'Others': [1, 2]}       # empty name falls back to the default


def test_shape_gate_class_is_none_without_contours():
    mask = np.zeros((50, 50), np.uint8)
    mask[10:20, 10:40] = 255
    out = _node('feat_shape_gate').process({'mask': mask}, {'use_circularity': False})
    assert out['class'] is None and out['others'] is None


def test_calepinage_hide_drops_unclassified_objects():
    img, contours, _ = _scene()
    classes = {'Whole brick': [0], 'Fragment': [1]}
    hide = _node('stone_calepinage').process(
        {'image': img, 'contours': contours, 'classes': classes},
        {'others_mode': 0, 'show_ids': False, 'show_legend': False, 'outline': 0})
    grey = _node('stone_calepinage').process(
        {'image': img, 'contours': contours, 'classes': classes},
        {'others_mode': 1, 'show_ids': False, 'show_legend': False, 'outline': 0})
    stone_px = (70, 40)   # (y, x) inside the stone
    assert tuple(hide['diagram'][stone_px]) == (245, 245, 245)        # background
    assert tuple(grey['diagram'][stone_px]) == (150, 150, 150)         # unknown grey
    assert hide['legend'] == {'Whole brick': 1, 'Fragment': 1}


def test_template_wires_gate_classes_into_calepinage():
    vn = GEN.build()
    types = {n['id']: n['type'] for n in vn['nodes']}
    links = {(types[e['source']], e['sourceHandle'], types[e['target']], e['targetHandle'])
             for e in vn['edges']}
    assert ('feat_shape_gate', 'dict__class', 'stone_calepinage', 'any__classes') in links
    assert ('sam_segmenter', 'list__contours', 'stone_calepinage', 'list__contours') in links


def test_calepinage_legend_box_fits_long_class_names():
    img, contours, _ = _scene()
    name = 'A rather long brick fragment class name'
    out = _node('stone_calepinage').process(
        {'image': np.full((300, 600, 3), 200, np.uint8), 'contours': contours,
         'classes': {name: [0, 1]}},
        {'others_mode': 0, 'show_ids': False, 'outline': 0, 'font_scale': 0.6})
    row = out['diagram'][20:60, :, :]
    dark_cols = np.where((row < 60).all(axis=2).any(axis=0))[0]
    frame_right = dark_cols.max()           # legend frame is drawn in (40, 40, 40)
    assert frame_right > 330                 # wider than the old fixed 240 px box


def test_template_keeps_every_red_object_as_one_brick_class():
    vn = GEN.build()
    params = {n['id']: n['data']['params'] for n in vn['nodes']}
    gate, calep = params['gate'], params['calep']
    assert 'A_lab' in params['red']['expression']
    assert not any(v for k, v in gate.items() if k.startswith('use_'))
    assert gate['class_name'] == calep['cls_name_0'] == 'Brick'
