"""Generate public/templates/cave_pearls_analysis.vn (cave pearls in a counting frame).

Usage:  .venv/bin/python scripts/gen_cave_pearls_vn.py

Counting frame found by colour (Channel Formula → Keep Largest → Fill Holes − frame) → Grayscale → Adaptive Threshold → Blob Filter, Hough Circles in three radius bands checked by Circle
Verify, Watershed from the circle cores, Region Properties, population statistics in mm,
K-Means size classes, cluster map and final report. Generic nodes only; every edge is
checked against the live registry schemas (port ids + colors).
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'engine', 'tests'))
os.chdir(REPO)
import vn_headless as H  # noqa: E402

H.load_plugins()

NODES, EDGES, FRAMES = [], [], []
DX, DY = 250, 270
DYNAMIC = ('output_display', 'util_csv_export', 'util_dict_merge', 'logic_python')
UI_INPUT_ALIASES = {('filter_blur', 'image'): 'main'}


def frame(fid, title, x, y, cols, rows, color):
    w, h = cols * DX + 60, rows * DY + 90
    FRAMES.append({
        'id': fid, 'type': 'canvas_frame', 'position': {'x': x, 'y': y},
        'style': {'width': w, 'height': h, 'zIndex': -1},
        'data': {'label': 'Frame', 'params': {'title': title, 'color_index': color}},
        'width': w, 'height': h,
    })
    return (x + 30, y + 70, color)


def node(nid, type_, origin, col, row, params=None, note=None, **data):
    # The node keeps its registry label (students recognise nodes by it); context goes in the note.
    sch = H.schema(type_)
    assert sch is not None, f'unknown type {type_}'
    ox, oy, color = origin
    p = dict(params or {})
    p['color_index'] = color
    if note:
        p['node_note'] = note
    NODES.append({'id': nid, 'type': type_, 'position': {'x': ox + col * DX, 'y': oy + row * DY},
                  'data': {'label': sch['label'], 'params': p, **data}})


def _port_color(type_, port, side):
    specs = H.schema(type_)['inputs' if side == 'in' else 'outputs']
    return next((s['color'] for s in specs if s['id'] == port), None)


def _node(nid):
    return next(n for n in NODES if n['id'] == nid)


def edge(src, sport, tgt, tport):
    sn, tn = _node(src), _node(tgt)
    st, tt = sn['type'], tn['type']
    out_ports = {p['id'].split('__', 1)[1]: p['color'] for p in sn['data'].get('outPorts', [])}
    sc = out_ports.get(sport) or _port_color(st, sport, 'out')
    assert sc, f'{src}({st}) has no output {sport}'
    tc = _port_color(tt, tport, 'in')
    if tc is None:  # dynamic input port
        assert tt in DYNAMIC, f'{tgt}({tt}) has no input {tport}'
        tc = 'any' if tt == 'logic_python' else sc
        ports = tn['data'].setdefault('ports', [])
        pid = f'{tc}__{tport}'
        if not any(p['id'] == pid for p in ports):
            ports.append({'id': pid, 'color': tc, 'label': tport})
    else:
        list_ok = tc == 'list' and sc in ('points', 'contours', 'regions', 'vectors')  # App.tsx listCompatible
        mask_ok = {sc, tc} == {'mask', 'markers'}  # App.tsx: mask <-> markers
        assert sc == tc or list_ok or mask_ok or 'any' in (sc, tc), f"color mismatch {src}.{sport}({sc}) -> {tgt}.{tport}({tc})"
    tport = UI_INPUT_ALIASES.get((tt, tport), tport)
    EDGES.append({'id': f'e{len(EDGES) + 1}', 'source': src, 'target': tgt,
                  'sourceHandle': f'{sc}__{sport}', 'targetHandle': f'{tc}__{tport}'})


# ── Enum indices (see schemas) ───────────────────────────────────────────────
OPEN, CLOSE, DILATE, ERODE = 0, 1, 5, 6
RECT, ELLIPSE = 0, 2
OTSU = 2
OR, SUB, AND = 0, 1, 2
BINARY = 0
GAUSSIAN = 0
GRAY_OUT = 4
COLORIZED = 1
VIRIDIS, COOL = 0, 5

# Working image: 2000 px wide (Resize), whatever the camera resolution.
WIDTH = 1
WORK_WIDTH = 2000
# samples/cave_pearls.jpg is 2000 × 1333 px (frame of reference of the scale line).
W, H_ = 2000, 1333
# Wood of the counting frame: yellow-ochre and saturated (OpenCV HSV, H on 0-180).
WOOD_EXPR = '255 * ((H > 12) & (H < 40) & (S > 90))'
# Red marks on the right bar of the frame, 3 intervals apart.
SCALE_LINE = [(1562, 287), (1636, 850)]


def rel(pts):
    return json.dumps([{'x': round(x / W, 5), 'y': round(y / H_, 5)} for x, y in pts])


FRAME_GAP = 60
x = 0
F = {}
for fid, title, cols, rows in [('frame-1', 'Step 1: Input, Working Size, Counting Frame (auto) & Scale', 4, 3),
                               ('frame-2', 'Step 2: Adaptive Threshold & Blob Filter', 3, 3),
                               ('frame-3', 'Step 3: Hough Circles (3 radius bands) & Circle Verify', 2, 2),
                               ('frame-4', 'Step 4: Seeds, Watershed & Shape Measurement', 4, 3),
                               ('frame-5', 'Step 5: Physical Stats, Size Classes & Final Report', 4, 3)]:
    F[fid] = frame(fid, title, x, 0, cols, rows, len(FRAMES) % 8)
    x += cols * DX + 60 + FRAME_GAP

# ── Step 1 ───────────────────────────────────────────────────────────────────
f = F['frame-1']
node('src', 'input_image', f, 0, 0, {'path': 'samples/cave_pearls.jpg'},
     'Cave pearls under water, photographed from above inside a wooden counting frame.')
node('work', 'geom_resize', f, 1, 1, {'mode': WIDTH, 'width': WORK_WIDTH, 'interpolation': 0},
     'Every size in pixels below (Hough radii, threshold window, areas) is tuned for a photo '
     f'{WORK_WIDTH} px wide: the original (e.g. 6240 px) is brought to that width first. '
     'The calibration is drawn on this image, so the mm values stay right.')
node('wood_px', 'sci_channel_expr', f, 1, 0,
     {'expression': WOOD_EXPR, 'normalize': False, 'colormap': 0},
     'Finds the wooden counting frame by its colour: yellow-ochre hue (H 12-40 on the OpenCV '
     '0-180 scale) and strong saturation (S > 90). Pearls, water and calcite are grey-white '
     '(low S) and drop out. If the lamp changes the colour of the wood, adjust H and S here.')
node('wood_mask', 'plugin_image_to_mask', f, 1, 1)
node('wood_close', 'feat_morphology_adv', f, 1, 2,
     {'operation': CLOSE, 'shape': ELLIPSE, 'size': 25, 'iterations': 1},
     'Bridges the white glints on the wet wood, which would otherwise cut the frame open.')
node('wood', 'mask_keep_largest', f, 2, 0, {'count': 1, 'connectivity': 0},
     'The largest yellow object is the frame; small yellowish specks elsewhere are dropped.')
node('wood_filled', 'fill_holes', f, 2, 1, {'method': 0},
     'Fills everything the frame encloses.')
node('enclosed', 'mask_operations', f, 2, 2, {'operation': SUB},
     'Filled frame − frame = what lies inside the wood (plus small gaps between bars).')
node('inside', 'mask_keep_largest', f, 3, 0, {'count': 1, 'connectivity': 0},
     'The largest enclosed area is the inside of the counting frame.')
node('straight', 'feat_morphology_adv', f, 3, 1,
     {'operation': OPEN, 'shape': RECT, 'size': 61, 'iterations': 1},
     'Straightens the edges: cuts the notches (< 61 px wide) that bite into the inner face of '
     'the bars, where the wood is shaded and loses its colour. A square kernel keeps the corners.')
node('roi', 'feat_morphology_adv', f, 3, 2,
     {'operation': ERODE, 'shape': ELLIPSE, 'size': 11, 'iterations': 1},
     'COUNTING-FRAME MASK, found automatically on every photo. Shrunk by 5 px: pearls half '
     'hidden under the inner edge of the bars (seen in perspective) are left out.')
node('calib', 'sci_interactive_calibration', f, 0, 2,
     {'points': rel(SCALE_LINE), 'real_len': 150.0, 'unit': 'mm'},
     'Line drawn over 3 intervals of the red marks on the right bar of the frame (5 cm apart: '
     '150 mm). The bar stands above the water, the pearls lie lower: for an exact scale, put a '
     'ruler on the floor of the pool.')
edge('src', 'main', 'work', 'image')
edge('work', 'main', 'wood_px', 'image')
edge('wood_px', 'visualized', 'wood_mask', 'image')
edge('wood_mask', 'mask', 'wood_close', 'mask')
edge('wood_close', 'mask', 'wood', 'mask')
edge('wood', 'mask', 'wood_filled', 'mask')
edge('wood_filled', 'main', 'enclosed', 'mask_a')
edge('wood', 'mask', 'enclosed', 'mask_b')
edge('enclosed', 'mask', 'inside', 'mask')
edge('inside', 'mask', 'straight', 'mask')
edge('straight', 'mask', 'roi', 'mask')
edge('work', 'main', 'calib', 'image')

# ── Step 2 ───────────────────────────────────────────────────────────────────
f = F['frame-2']
node('gray', 'filter_gray', f, 0, 0)
node('blur', 'filter_blur', f, 0, 1, {'method': GAUSSIAN, 'size': 5, 'sigma': 2.0},
     'Smooths the surface texture of the pearls: Hough and the threshold only see the outlines.')
node('adapt', 'cv_adaptive_threshold', f, 1, 0, {'block_size': 51, 'c': 3, 'adaptive_method': 1, 'invert': True},
     'Local threshold (51 px window ≈ one large pearl): a pixel is pearl if brighter than its '
     'neighbourhood − 3. The dark gaps between touching pearls stay black, even where the '
     'lighting is uneven (where a global Otsu merges the pearls of the darker centre).')
node('in_frame', 'mask_operations', f, 1, 1, {'operation': AND}, 'Keep the counting frame only.')
node('fill', 'fill_holes', f, 2, 0, {'method': 2, 'max_hole_px': 400},
     'Fills the small dark specks of the pearl surface (holes < 400 px²).')
node('open', 'feat_morphology_adv', f, 2, 1, {'operation': OPEN, 'shape': ELLIPSE, 'size': 7, 'iterations': 2},
     'Cuts the thin bridges where two pearls touch.')
node('pearl_mask', 'filter_blob_filter', f, 2, 2,
     {'min_area': 120, 'max_area': 0, 'circ_min': 0.2, 'circ_max': 0.0, 'elong_min': 1.0,
      'elong_max': 0.0, 'threshold': 127, 'connectivity': 8},
     'Drops specks (< 120 px²) and the jagged gap fragments between pearls (circularity < 0.2; '
     'two pearls still joined stay, Watershed splits them). '
     'PEARL MASK.')
edge('work', 'main', 'gray', 'image')
edge('gray', 'main', 'blur', 'image')
edge('blur', 'main', 'adapt', 'image')
edge('adapt', 'main', 'in_frame', 'mask_a')
edge('roi', 'mask', 'in_frame', 'mask_b')
edge('in_frame', 'mask', 'fill', 'mask')
edge('fill', 'main', 'open', 'mask')
edge('open', 'mask', 'pearl_mask', 'mask')

# ── Step 3 ───────────────────────────────────────────────────────────────────
f = F['frame-3']
HOUGH = {'dp': 1.2, 'param1': 60.0, 'param2': 14.0, 'viz_color': '#00FF00', 'thickness': 1}
node('hough_s', 'feat_hough_circles', f, 0, 0, {**HOUGH, 'min_dist': 8.0, 'min_r': 8, 'max_r': 20},
     'Small pearls, r 8-20 px. Hough is deliberately LOOSE (Threshold 14): it must propose a '
     'circle on every pearl. Circle Verify throws away the bad ones.')
node('hough_m', 'feat_hough_circles', f, 0, 1, {**HOUGH, 'min_dist': 18.0, 'min_r': 18, 'max_r': 35},
     'Medium pearls, r 18-35 px. One band per size class: a single wide band lets big circles '
     'swallow small pearls.')
node('hough_l', 'feat_hough_circles', f, 1, 1, {**HOUGH, 'min_dist': 32.0, 'min_r': 32, 'max_r': 55},
     'Large pearls, r 32-55 px. Raise Max Radius if bigger pearls appear on other photos.')
node('verify', 'feat_circle_verify', f, 1, 0,
     {'polarity': 0, 'min_contrast': 2.0, 'min_coverage': 0.35, 'rim_tolerance': 0.22,
      'spacing': 0.8, 'high_score': 1.2, 'label_scale': 0.55, 'thickness': 2},
     'Keeps a candidate only if a dark gap surrounds a bright interior, and only one circle per '
     'pearl (best score first). Centre must lie on the pearl mask. Labels are the inner 55 % of '
     'each circle: seeds for Watershed. Red = high confidence, orange = weaker.')
for h in ('hough_s', 'hough_m', 'hough_l'):
    edge('blur', 'main', h, 'image')
    edge('roi', 'mask', h, 'mask')
edge('work', 'main', 'verify', 'image')
edge('hough_s', 'circles_list', 'verify', 'circles')
edge('hough_m', 'circles_list', 'verify', 'circles_2')
edge('hough_l', 'circles_list', 'verify', 'circles_3')
edge('pearl_mask', 'mask', 'verify', 'mask')

# ── Step 4 ───────────────────────────────────────────────────────────────────
f = F['frame-4']
node('covered', 'feat_morphology_adv', f, 0, 0, {'operation': DILATE, 'shape': ELLIPSE, 'size': 21, 'iterations': 1},
     'Verified circles widened by 10 px: the area Hough already explains.')
node('missed', 'mask_operations', f, 0, 1, {'operation': SUB},
     'Pearl mask − verified circles: what is left are the pearls Hough missed (plus thin crescents).')
node('missed_open', 'feat_morphology_adv', f, 1, 2, {'operation': OPEN, 'shape': ELLIPSE, 'size': 9, 'iterations': 1},
     'Removes the crescents left around verified circles.')
node('missed_pearls', 'filter_blob_filter', f, 2, 2,
     {'min_area': 250, 'max_area': 0, 'circ_min': 0.65, 'circ_max': 0.0, 'elong_min': 1.0,
      'elong_max': 0.0, 'threshold': 127, 'connectivity': 8},
     'Keeps only round leftovers (circularity ≥ 0.65, ≥ 250 px²): whole pearls Hough missed.')
node('missed_cores', 'feat_morphology_adv', f, 3, 2, {'operation': ERODE, 'shape': ELLIPSE, 'size': 7, 'iterations': 1},
     'Their cores, so that Watershed draws their outline as for the others.')
node('seeds_mask', 'mask_operations', f, 1, 0, {'operation': OR},
     'Hough seeds (inner 55 % of each verified circle; they never touch, Circle Verify keeps '
     'circles 0.8 × (r1 + r2) apart) + cores of the missed pearls.')
node('seeds', 'feat_connected_components', f, 1, 1, None,
     'One label per seed: Hough cores + missed pearls.')
node('relief', 'plugin_mask_to_image', f, 3, 1, None,
     'Watershed floods the pearl mask itself (flat inside, a cliff at the edge): it only splits '
     'pearls that touch, and never eats their rim. Flooding the photo instead let the background '
     'take the darker rim of each sphere (a quarter of the pearl area lost).')
node('ws', 'feat_watershed', f, 2, 0,
     {'visualization': COLORIZED, 'rescue_unseeded': 1, 'rescue_min_area': 150,
      'boundary_color': '#FF0000', 'boundary_thickness': 2, 'region_alpha': 0.35},
     'Splits the pearl mask between the seeds; outside the mask is background. Rescue gives a '
     'seed to any isolated pearl still without one.')
node('clean', 'feat_marker_filter', f, 2, 1, {'min_area': 150, 'max_area': 12000, 'area_unit': 0, 'remap_ids': 1},
     'Drops the background basin, patches of sand (> 12000 px², i.e. wider than the largest pearl, r ≈ 55 px) and slivers (< 150 px²).')
node('props', 'sci_region_props', f, 3, 0, {'intensity': True, 'show_ids': False, 'show_ellipse': False},
     'Per pearl, in pixels: equivalent diameter, Feret max/min, circularity 4πA/P², roundness, '
     'aspect ratio, solidity, grey level. Converted to mm in Step 5.')
edge('verify', 'mask', 'covered', 'mask')
edge('pearl_mask', 'mask', 'missed', 'mask_a')
edge('covered', 'mask', 'missed', 'mask_b')
edge('missed', 'mask', 'missed_open', 'mask')
edge('missed_open', 'mask', 'missed_pearls', 'mask')
edge('missed_pearls', 'mask', 'missed_cores', 'mask')
edge('verify', 'labels_map', 'seeds_mask', 'mask_a')
edge('missed_cores', 'mask', 'seeds_mask', 'mask_b')
edge('seeds_mask', 'mask', 'seeds', 'mask')
edge('pearl_mask', 'mask', 'relief', 'mask')
edge('relief', 'main', 'ws', 'image')
edge('seeds', 'markers', 'ws', 'markers')
edge('pearl_mask', 'mask', 'ws', 'mask')
edge('ws', 'markers_out', 'clean', 'markers')
edge('work', 'main', 'clean', 'image')
edge('clean', 'markers_out', 'props', 'labels_map')
edge('gray', 'main', 'props', 'image')

# ── Step 5 ───────────────────────────────────────────────────────────────────
STATS_CODE = r'''# a = Region Properties (px), b = px/mm (Visual Calibration), c = counting-frame mask
regions = [r for r in (a or []) if isinstance(r, dict)]
k = float(b) if b else 1.0
unit = 'mm' if b else 'px'
roi_mm2 = float(np.count_nonzero(c)) / k ** 2 if c is not None else 0.0

LEN = ('perimeter', 'equivalent_diameter', 'feret_max', 'feret_min')
out_regions = []
for r in regions:
    q = dict(r)
    for key in LEN:
        q[key] = round(float(r[key]) / k, 3)
    q['area'] = round(float(r['area']) / k ** 2, 3)
    q['length_unit'], q['area_unit'] = unit, unit + '²'
    fmax, fmin = float(r['feret_max']), float(r['feret_min'])
    q['sphericity'] = round(fmin / fmax, 4) if fmax > 0 else 0.0   # width / length
    # Volume of a prolate ellipsoid L x W x W, calcite 2.71 g/cm3
    q['volume_mm3'] = round(np.pi / 6 * q['feret_max'] * q['feret_min'] ** 2, 2)
    out_regions.append(q)

out_stats = {}
n = len(out_regions)
if n:
    d = np.array([q['equivalent_diameter'] for q in out_regions])
    circ = np.array([q['circularity'] for q in out_regions])
    rnd = np.array([q['roundness'] for q in out_regions])
    sph = np.array([q['sphericity'] for q in out_regions])
    sol = np.array([q['solidity'] for q in out_regions])
    ar = np.array([q['aspect_ratio'] for q in out_regions])
    vol = np.array([q['volume_mm3'] for q in out_regions])
    area = np.array([q['area'] for q in out_regions])
    p = lambda v, x: float(np.percentile(v, x))
    # Folk & Ward (1957) graphic measures in phi = -log2(D mm); the phi percentile x is
    # read at the (100 - x) diameter percentile. Count-weighted, not mass-weighted.
    phi = lambda x: -np.log2(p(d, 100 - x)) if unit == 'mm' else 0.0
    f5, f16, f50, f84, f95 = (phi(x) for x in (5, 16, 50, 84, 95))
    sorting = (f84 - f16) / 4 + (f95 - f5) / 6.6
    skew = ((f16 + f84 - 2 * f50) / (2 * (f84 - f16) or 1)
            + (f5 + f95 - 2 * f50) / (2 * (f95 - f5) or 1))
    rank = lambda v: np.argsort(np.argsort(v)).astype(float)
    rho = float(np.corrcoef(rank(d), rank(circ))[0, 1]) if n > 2 else 0.0
    U = ' (' + unit + ')'
    out_stats = {
        'Pearl count': n,
        'Frame area (dm²)': round(roi_mm2 / 1e4, 3),
        'Density (pearls/dm²)': round(n / (roi_mm2 / 1e4), 1) if roi_mm2 else 0.0,
        'Surface cover (%)': round(100 * area.sum() / roi_mm2, 1) if roi_mm2 else 0.0,
        'Mean diameter' + U: round(float(d.mean()), 2),
        'SD diameter' + U: round(float(d.std(ddof=1)), 2) if n > 1 else 0.0,
        'CV diameter (%)': round(100 * float(d.std(ddof=1) / d.mean()), 1) if n > 1 else 0.0,
        'D10' + U: round(p(d, 10), 2),
        'D50 (median)' + U: round(p(d, 50), 2),
        'D90' + U: round(p(d, 90), 2),
        'Min diameter' + U: round(float(d.min()), 2),
        'Max diameter' + U: round(float(d.max()), 2),
        'Uniformity D60/D10': round(p(d, 60) / p(d, 10), 3),
        'Sorting σφ (Folk & Ward)': round(sorting, 3),
        'Skewness Skφ (Folk & Ward)': round(skew, 3),
        'Mean circularity': round(float(circ.mean()), 4),
        'Median circularity': round(float(np.median(circ)), 4),
        'SD circularity': round(float(circ.std(ddof=1)), 4) if n > 1 else 0.0,
        'Pearls circularity ≥ 0.85 (%)': round(100 * float((circ >= 0.85).mean()), 1),
        'Mean roundness': round(float(rnd.mean()), 4),
        'Mean sphericity (W/L)': round(float(sph.mean()), 4),
        'Mean aspect ratio': round(float(ar.mean()), 4),
        'Mean solidity': round(float(sol.mean()), 4),
        'Spearman ρ diameter-circularity': round(rho, 3),
        'Total volume (cm³)': round(float(vol.sum()) / 1000, 2),
        'Calcite mass (g)': round(float(vol.sum()) / 1000 * 2.71, 1),
    }
'''
f = F['frame-5']
node('stats', 'logic_python', f, 0, 0, {'code': STATS_CODE},
     'Population statistics in mm: count, density, surface cover, D10/D50/D90, Folk & Ward '
     'sorting and skewness (count-weighted), circularity, roundness, sphericity (Feret width / '
     'length), solidity, Spearman ρ diameter vs circularity, volume and calcite mass (ellipsoid, '
     '2.71 g/cm³; visible part only, an estimate).',
     outPorts=[{'id': 'list__out_regions', 'color': 'list', 'label': 'regions (mm)'},
               {'id': 'dict__out_stats', 'color': 'dict', 'label': 'stats'}])
edge('props', 'regions', 'stats', 'a')
edge('calib', 'factor', 'stats', 'b')
edge('roi', 'mask', 'stats', 'c')

node('agg', 'feat_list_aggregator', f, 0, 1,
     {'key': 'equivalent_diameter', 'prefix': 'Sphere', 'unit': 'mm', 'is_area': False},
     'Equivalent diameter of the pearls, converted with the calibration.')
edge('props', 'regions', 'agg', 'items')
edge('calib', 'factor', 'agg', 'px_per_unit')

node('kmeans', 'sci_kmeans_list', f, 1, 0, {'k': 3, 'key': 'equivalent_diameter'},
     'Three size classes from the diameters in mm: 0 = small, 1 = medium, 2 = large. '
     'Centres in mm in the report.')
edge('stats', 'out_regions', 'kmeans', 'items')

node('cluster_map', 'sci_cluster_heatmap', f, 1, 1,
     {'feature': 'cluster_id', 'colormap': COOL, 'alpha': 0.85, 'bg_alpha': 0.45,
      'show_values': True, 'colorbar': True},
     'CLUSTER MAP: each pearl coloured by its size class (cyan = small, violet = medium, magenta = large).')
edge('clean', 'markers_out', 'cluster_map', 'labels_map')
edge('kmeans', 'items', 'cluster_map', 'regions')
edge('work', 'main', 'cluster_map', 'image')

node('circ_map', 'sci_cluster_heatmap', f, 1, 2,
     {'feature': 'circularity', 'colormap': VIRIDIS, 'alpha': 0.85, 'bg_alpha': 0.45,
      'show_values': False, 'colorbar': True},
     'Each pearl coloured by its circularity: shows where the irregular pearls lie.')
edge('clean', 'markers_out', 'circ_map', 'labels_map')
edge('stats', 'out_regions', 'circ_map', 'regions')
edge('work', 'main', 'circ_map', 'image')

node('hist', 'geo_grain_histogram', f, 2, 0, {'bins': 25, 'metric': 0},
     'Diameter distribution (mm) with cumulative curve and D10 / D50 / D90.')
edge('stats', 'out_regions', 'hist', 'regions')

node('merge', 'util_dict_merge', f, 2, 1)
edge('stats', 'out_stats', 'merge', '0_stats')
edge('agg', 'stats', 'merge', '1_diameter')
edge('kmeans', 'stats', 'merge', '2_classes')

node('report', 'sci_analysis_report', f, 3, 0, {'title': 'Sphere Final Report'})
edge('merge', 'main', 'report', 'data')

node('csv', 'util_csv_export', f, 3, 1, {'filename': 'cave_pearls', 'path': 'exports', 'auto_timestamp': True},
     'Click Snapshot: one row per photo with every statistic of the report.')
edge('merge', 'main', 'csv', 'report')

node('display', 'output_display', f, 2, 2)
edge('props', 'main', 'display', 'main')
edge('verify', 'main', 'display', 'hough')
edge('cluster_map', 'main', 'display', 'clusters')

vn = {'nodes': FRAMES + NODES, 'edges': EDGES,
      'ui': {'previewSize': {'w': 1200, 'h': 400}, 'previewPos': {'x': 60, 'y': -40},
             'visualizedNodeId': 'display'}}

if __name__ == '__main__':
    out = os.path.join(REPO, 'public', 'templates', 'cave_pearls_analysis.vn')
    with open(out, 'w') as fh:
        json.dump(vn, fh, indent=2, ensure_ascii=False)
    print(f'{len(NODES)} nodes, {len(EDGES)} edges, {len(FRAMES)} frames -> {out}')
