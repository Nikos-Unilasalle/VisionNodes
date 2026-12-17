"""Generate the UniLaSalle demo template brick_wall_calepinage.vn (brick layout of a mixed wall).

Usage:  .venv/bin/python scripts/gen_brick_calepinage_vn.py [OUT_DIR]

Written to ~/Desktop/Demo_UniLaSalle/02_Petrographie/ by default; the image path is
absolute, like the other demo templates (demo machine layout).

SAM (automatic) segments every object of the wall; Channel Formula marks brick-red
pixels on the Lab a* channel; Shape Gate keeps only the objects that are mostly red
(bricks and brick pieces, whatever their shape); its Class output (class name "Brick") drives Stone
Calepinage, which draws the brick layout with stones hidden.
Generic nodes only; every edge is checked against the live registry schemas.
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'engine', 'tests'))
os.chdir(REPO)
import vn_headless as H  # noqa: E402

H.load_plugins()

DEMO_DIR = os.path.expanduser('~/Desktop/Demo_UniLaSalle/02_Petrographie')
FILE_NAME = 'brick_wall_calepinage.vn'
# Same image as samples/stone_brick_wall.jpg, at the demo machine's absolute path.
DEMO_IMAGE = '/home/colonel/Desktop/Demo_UniLaSalle/images/mixed-wall.jpg'

NODES, EDGES, FRAMES = [], [], []
DX, DY = 340, 200
FRAME_GAP = 40
DYNAMIC = ('output_display',)

BRICK, BRICK_HEX = 'Brick', '#c0442a'
# Brick-red pixels: Lab a* (green-red axis, stored +128 by OpenCV) above 12.
# Stones and mortar sit at a* < 8, even the pale pink bricks reach a* > 12.
RED_A_MIN = 140
RED_EXPR = f'255 * (A_lab > {RED_A_MIN})'
MIN_RED_COVERAGE = 40
SAM_AUTO, SAM_MODEL, HIDE = 2, 2, 0


def frame(fid: str, title: str, x: int, cols: int, rows: int, color: int) -> tuple:
    w, h = cols * DX + 40, rows * DY + 80
    FRAMES.append({
        'id': fid, 'type': 'canvas_frame', 'position': {'x': x, 'y': 0},
        'style': {'width': w, 'height': h, 'zIndex': -1},
        'data': {'label': 'Frame', 'params': {'title': title, 'color_index': color}},
        'width': w, 'height': h,
    })
    return x + 40, 60, color, x + w + FRAME_GAP


def node(nid: str, type_: str, origin: tuple, col: int, row: int,
         params: dict | None = None, note: str | None = None) -> None:
    sch = H.schema(type_)
    assert sch is not None, f'unknown type {type_}'
    ox, oy, color, _ = origin
    p = {**(params or {}), 'color_index': color}
    if note:
        p['node_note'] = note
    NODES.append({'id': nid, 'type': type_, 'position': {'x': ox + col * DX, 'y': oy + row * DY},
                  'data': {'label': sch['label'], 'params': p}})


def _port_color(type_: str, port: str, side: str) -> str | None:
    specs = H.schema(type_)['inputs' if side == 'in' else 'outputs']
    return next((s['color'] for s in specs if s['id'] == port), None)


def edge(src: str, sport: str, tgt: str, tport: str) -> None:
    types = {n['id']: n['type'] for n in NODES}
    st, tt = types[src], types[tgt]
    sc = _port_color(st, sport, 'out')
    assert sc, f'{src}({st}) has no output {sport}'
    tc = _port_color(tt, tport, 'in')
    if tc is None:   # dynamic input (Display)
        assert tt in DYNAMIC, f'{tgt}({tt}) has no input {tport}'
        tc = sc
        tn = next(n for n in NODES if n['id'] == tgt)
        ports = tn['data'].setdefault('ports', [])
        pid = f'{tc}__{tport}'
        if not any(p['id'] == pid for p in ports):
            ports.append({'id': pid, 'color': tc, 'label': tport})
    else:
        assert sc == tc or 'any' in (sc, tc), f'color mismatch {src}.{sport}({sc}) -> {tgt}.{tport}({tc})'
    EDGES.append({'id': f'e{len(EDGES) + 1}', 'source': src, 'target': tgt,
                  'sourceHandle': f'{sc}__{sport}', 'targetHandle': f'{tc}__{tport}'})


def build(image_path: str = DEMO_IMAGE) -> dict:
    f1 = frame('f1', 'Step 1: Wall photo', 0, 1, 2, 0)
    f2 = frame('f2', 'Step 2: Segment every object (SAM, automatic)', f1[3], 1, 3, 1)
    f3 = frame('f3', 'Step 3: Keep the brick objects (colour)', f2[3], 2, 3, 2)
    f4 = frame('f4', 'Step 4: Brick layout (calepinage)', f3[3], 2, 3, 3)

    node('src', 'input_image', f1, 0, 0, {'path': image_path},
         'Rubble wall: river stones and brick pieces bedded in lime mortar.')
    node('sam', 'sam_segmenter', f2, 0, 0, {
        'hf_token': '', 'model': SAM_MODEL, 'prompt_mode': SAM_AUTO, 'points_per_side': 48,
        'points_per_batch': 16, 'pred_iou_thresh': 0.8, 'stability_score_thresh': 0.9,
        'box_nms_thresh': 0.7, 'crop_n_layers': 0, 'min_mask_region_area': 100,
        'multimask': False, 'overlay_opacity': 50},
        'Automatic grid: 48×48 seed points so that small brick pieces get a point too. '
        'Points per batch 16 keeps an 8 GB GPU safe; lower it if memory runs out. '
        'Click Segment to run.')
    node('red', 'sci_channel_expr', f3, 0, 0,
         {'expression': RED_EXPR, 'normalize': False, 'colormap': 0},
         f'Brick-red pixels on the Lab a* channel (green → red axis, 128 = neutral): '
         f'A_lab > {RED_A_MIN}, i.e. a* > {RED_A_MIN - 128}. Stones and mortar stay below '
         'a* ≈ 8; pale pink bricks still pass. Very dark, weathered bricks are as neutral '
         'as the stones and are missed.')
    node('red_mask', 'plugin_image_to_mask', f3, 0, 2, note='The red pixels as a mask.')
    node('gate', 'feat_shape_gate', f3, 1, 0, {
        'min_size': 100, 'min_ref_coverage': MIN_RED_COVERAGE, 'use_circularity': False,
        'use_convexity': False, 'use_roundness': False, 'use_solidity': False,
        'use_rectangularity': False, 'use_aspect': False, 'use_eccentricity': False,
        'class_name': BRICK},
        f'A SAM object is brick when at least {MIN_RED_COVERAGE} % of its pixels are red. '
        'No shape filter: whole bricks and broken pieces are kept alike. '
        f'Class Name "{BRICK}" names them on the Class output; stones are in no class.')
    node('calep', 'stone_calepinage', f4, 0, 0, {
        'opacity': 70, 'outline': 1, 'show_ids': False, 'show_legend': True,
        'font_scale': 0.6, 'bg_gray': 245, 'class_filter': '', 'others_mode': HIDE,
        'cls_name_0': BRICK, 'cls_color_0': BRICK_HEX},
        'Each brick filled in brick red; stones are hidden. '
        'Diagram = layout on a plain background, Overlay = on the photo.')
    node('n_brick', 'data_inspector', f4, 1, 0, note='Number of brick objects.')
    node('n_area', 'data_inspector', f4, 1, 1, note='Brick area, % of the wall photo.')
    node('display', 'output_display', f4, 0, 2)

    edge('src', 'main', 'sam', 'image')
    edge('src', 'main', 'red', 'image')
    edge('red', 'visualized', 'red_mask', 'image')
    edge('src', 'main', 'gate', 'image')
    edge('sam', 'mask', 'gate', 'mask')
    edge('sam', 'contours', 'gate', 'contours')
    edge('red_mask', 'mask', 'gate', 'ref_mask')
    edge('src', 'main', 'calep', 'image')
    edge('sam', 'contours', 'calep', 'contours')
    edge('gate', 'class', 'calep', 'classes')
    edge('gate', 'count', 'n_brick', 'data')
    edge('gate', 'kept_area_pct', 'n_area', 'data')
    edge('calep', 'diagram', 'display', 'main')
    edge('calep', 'overlay', 'display', 'overlay')

    note_w = f4[3] - FRAME_GAP
    note = {
        'id': 'note', 'type': 'canvas_note', 'position': {'x': 0, 'y': -190},
        'style': {'width': note_w, 'height': 170}, 'width': note_w, 'height': 170,
        'data': {'label': 'Note', 'params': {'color_index': 4, 'text': (
            '**Brick layout (calepinage) of a mixed masonry wall** — SAM segments every '
            'object of the wall with no prompt. Channel Formula marks brick-red pixels '
            '(Lab a* channel) and Shape Gate keeps the objects that are at least '
            f'{MIN_RED_COVERAGE} % red: the bricks, whole or broken. Stone Calepinage draws '
            'them with the stones hidden.\n\n'
            '**Reading the result:** the Diagram is the brick layout on a plain background; '
            'the Overlay shows it on the photo; the inspectors give the number of bricks and '
            'the share of the wall they cover.')}},
    }
    return {'nodes': [note, *FRAMES, *NODES], 'edges': EDGES,
            'ui': {'previewSize': {'w': 1200, 'h': 400}, 'previewPos': {'x': 60, 'y': -40},
                   'visualizedNodeId': 'display'}}


if __name__ == '__main__':
    out = os.path.join(sys.argv[1] if len(sys.argv) > 1 else DEMO_DIR, FILE_NAME)
    with open(out, 'w', encoding='utf-8') as fh:
        json.dump(build(), fh, ensure_ascii=False, indent=2)
    print(f'wrote {out}')
