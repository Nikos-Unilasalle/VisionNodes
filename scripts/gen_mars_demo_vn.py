"""Generate public/templates/mars_surface_exploration.vn — a general VNStudio demo.

Usage:  .venv/bin/python scripts/gen_mars_demo_vn.py

Story: from one orbital mosaic of Mars (samples/mars_fossae.jpg), extract data in
minutes and test an intuition: "is the dark deposit smoother than its surroundings?"
Every edge is validated against the live registry schemas (port ids + colors).
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'engine', 'tests'))
os.chdir(REPO)
import vn_headless as H  # noqa: E402

H.load_plugins()

OUT_PATH = 'public/templates/mars_surface_exploration.vn'
IMAGE_PATH = 'samples/mars_fossae.jpg'
DX, DY = 270, 300
FRAME_GAP = 80

NODES, EDGES, CANVAS = [], [], []

# UI components whose handle id differs from the schema port (engine aliases main→image)
UI_INPUT_ALIASES = {('filter_blur', 'image'): 'main'}
OTSU_INV = 3
STD_DEV = 1
INFERNO = 2
FIT_CIRCLE = 3
CRATER_ROI = '{"x":0.86,"y":0.19,"w":0.14,"h":0.16}'  # large fresh crater, east of the fossae


def frame(fid, title, x, y, cols, rows, color):
    w, h = cols * DX + 60, rows * DY + 90
    CANVAS.append({
        'id': fid, 'type': 'canvas_frame', 'position': {'x': x, 'y': y},
        'style': {'width': w, 'height': h, 'zIndex': -1},
        'data': {'label': 'Frame', 'params': {'title': title, 'color_index': color}},
        'width': w, 'height': h,
    })
    return (x + 30, y + 70, color)


def note(nid, text, x, y, w=420, h=230, bg='#fef3c7', fg='#78350f'):
    CANVAS.append({
        'id': nid, 'type': 'canvas_note', 'position': {'x': x, 'y': y},
        'style': {'width': w, 'height': h},
        'data': {'label': 'Note', 'id': nid,
                 'params': {'text': text, 'bg_color': bg, 'text_color': fg}},
        'width': w, 'height': h,
    })


def node(nid, type_, label, origin, col, row, params=None, **extra):
    sch = H.schema(type_)
    assert sch is not None, f'unknown type {type_}'
    ox, oy, color = origin
    data = {'label': sch['label'], 'params': {**(params or {}), 'color_index': color}}
    if label and label != sch['label']:
        data['userLabel'] = label  # never rename: canonical label stays in data.label
    data.update(extra)
    NODES.append({'id': nid, 'type': type_,
                  'position': {'x': ox + col * DX, 'y': oy + row * DY}, 'data': data})


def _node(nid):
    return next(n for n in NODES if n['id'] == nid)


def _port_color(type_, port, side):
    sch = H.schema(type_)
    for s in sch['inputs' if side == 'in' else 'outputs']:
        if s['id'] == port:
            return s['color']
    return None


def edge(src, sport, tgt, tport):
    sn, tn = _node(src), _node(tgt)
    sc = _port_color(sn['type'], sport, 'out')
    assert sc, f'{src}({sn["type"]}) has no output {sport}'
    tc = _port_color(tn['type'], tport, 'in')
    assert tc, f'{tgt}({tn["type"]}) has no input {tport}'
    assert sc == tc or 'any' in (sc, tc), f'color mismatch {src}.{sport}({sc}) -> {tgt}.{tport}({tc})'
    tport = UI_INPUT_ALIASES.get((tn['type'], tport), tport)
    EDGES.append({'id': f'e{len(EDGES) + 1}', 'source': src, 'target': tgt,
                  'sourceHandle': f'{sc}__{sport}', 'targetHandle': f'{tc}__{tport}'})


def build():
    x = 0
    f1 = frame('frame-1', '1 — Image orbitale', x, 0, 2, 2, 0)
    x += 2 * DX + 60 + FRAME_GAP
    f2 = frame('frame-2', '2 — Dépôt sombre (albédo)', x, 0, 4, 2, 1)
    x += 4 * DX + 60 + FRAME_GAP
    f3 = frame('frame-3', '3 — Rugosité du terrain', x, 0, 4, 2, 2)
    x += 4 * DX + 60 + FRAME_GAP
    f6 = frame('frame-6', '6 — Mesurer un cratère (cercle robuste)', x, 0, 5, 2, 5)
    f4 = frame('frame-4', '4 — Coupe à travers les failles', 2 * DX + 60 + FRAME_GAP, 2 * DY + 170, 3, 2, 3)
    f5 = frame('frame-5', '5 — Intuition : le dépôt sombre est-il plus lisse ?',
               2 * DX + 60 + FRAME_GAP + 3 * DX + 60 + FRAME_GAP, 2 * DY + 170, 5, 2, 4)

    # 1 — source
    node('img', 'input_image', 'Mars mosaic', f1, 0, 0, {'path': IMAGE_PATH})
    node('gray', 'filter_gray', None, f1, 1, 0)

    # 2 — dark deposit: albedo = large-scale brightness, split by Otsu
    node('albedo', 'filter_blur', 'Large-scale albedo', f2, 0, 0, {'method': 0, 'size': 101, 'sigma': 0})
    node('dark_thr', 'feat_threshold_adv', 'Dark = Otsu Inv', f2, 1, 0, {'mode': OTSU_INV})
    node('dark_clean', 'mask_filter_area', 'Keep large patches', f2, 2, 0, {'min_area_pct': 2.0})
    node('dark_tint', 'draw_tint_mask', 'Dark deposit overlay', f2, 3, 0, {'color': '#00c8ff', 'alpha': 0.4})
    node('disp_dark', 'output_display', 'Dark deposit', f2, 3, 1)
    edge('img', 'main', 'gray', 'image')
    edge('gray', 'main', 'albedo', 'image')
    edge('albedo', 'main', 'dark_thr', 'image')
    edge('dark_thr', 'mask', 'dark_clean', 'mask')
    edge('img', 'main', 'dark_tint', 'image')
    edge('dark_clean', 'mask', 'dark_tint', 'mask')
    edge('dark_tint', 'main', 'disp_dark', 'main')

    # 3 — roughness: remove albedo (high-pass), local std = relief texture
    node('denoise', 'filter_blur', 'Remove JPEG blocks', f3, 0, 0, {'method': 0, 'size': 5, 'sigma': 0})
    node('relief', 'filter_high_pass', 'Relief only (no albedo)', f3, 1, 0,
         {'kernel_size': 31, 'gain': 1.0, 'bias': True})
    node('rough', 'filter_local_stats', 'Roughness (local std)', f3, 2, 0,
         {'statistic': STD_DEV, 'window': 41})
    node('rough_cmap', 'sci_colormap', 'Roughness map', f3, 3, 0, {'colormap': INFERNO})
    node('disp_rough', 'output_display', 'Roughness', f3, 3, 1)
    edge('gray', 'main', 'denoise', 'image')
    edge('denoise', 'main', 'relief', 'image')
    edge('relief', 'main', 'rough', 'image')
    edge('rough', 'raw', 'rough_cmap', 'image')
    edge('rough_cmap', 'main', 'disp_rough', 'main')

    # 4 — transect across both fossae (coordinates in % of the image)
    node('profile', 'sci_line_profile', 'Transect across fossae', f4, 0, 0,
         {'x1': 35.0, 'y1': 22.0, 'x2': 72.0, 'y2': 62.0, 'samples': 400, 'line_width': 9})
    node('disp_profile', 'output_display', 'Transect', f4, 1, 0)
    node('disp_chart', 'output_display', 'Brightness profile', f4, 1, 1)
    edge('img', 'main', 'profile', 'image')
    edge('profile', 'main', 'disp_profile', 'main')
    edge('profile', 'chart', 'disp_chart', 'main')
    node('plot_profile', 'df_plot', 'Transect plot', f4, 2, 0,
         {'chart_type': 0, 'x_col': 'distance_px', 'y_cols': 'value',
          'title': 'Brightness along the transect', 'legend': False})
    edge('profile', 'profile', 'plot_profile', 'table')

    # 5 — intuition test: compare the roughness map between the two zones of the mask
    node('intuition', 'sci_zone_sampler', 'Roughness: dark vs surroundings', f5, 0, 0,
         {'zone_names': 'dark_deposit,surroundings', 'samples_per_zone': 20000, 'seed': 0,
          'layout': 'Wide'})
    node('summary', 'data_inspector', 'Key numbers', f5, 1, 1)
    node('plot_box', 'df_plot', 'Roughness by zone (box)', f5, 1, 0,
         {'chart_type': 4, 'y_cols': 'dark_deposit,surroundings', 'title': 'Roughness by zone',
          'colormap': 2})
    node('plot_hist', 'df_plot', 'Roughness distributions', f5, 3, 0,
         {'chart_type': 3, 'y_cols': 'dark_deposit,surroundings', 'bins': 60,
          'title': 'Roughness distribution (equal samples per zone)', 'alpha': 0.6, 'colormap': 2})
    edge('rough', 'raw', 'intuition', 'values')
    edge('dark_clean', 'mask', 'intuition', 'mask')
    edge('intuition', 'table', 'plot_box', 'table')
    edge('intuition', 'table', 'plot_hist', 'table')
    edge('intuition', 'stats', 'summary', 'data')

    # 6 — crater rim: edges are cluttered (central peak, ejecta, shadow) → RANSAC circle
    node('crater_crop', 'geom_crop_rect', 'Crater ROI', f6, 0, 0, {'rect': CRATER_ROI})
    node('crater_blur', 'filter_blur', 'Smooth texture', f6, 1, 0, {'method': 0, 'size': 7, 'sigma': 0})
    node('crater_edges', 'filter_canny', 'Rim edges', f6, 2, 0, {'low': 50, 'high': 120})
    node('crater_edge_mask', 'plugin_image_to_mask', None, f6, 3, 0)
    node('crater_fit', 'geom_fit_curve', 'Rim circle (RANSAC)', f6, 4, 0,
         {'model': FIT_CIRCLE, 'robust': True, 'threshold': 3.0, 'iterations': 800, 'samples': 200})
    node('crater_disp', 'output_display', 'Fitted rim', f6, 4, 1)
    node('crater_numbers', 'data_inspector', 'Circle cx, cy, r (px)', f6, 3, 1)
    edge('img', 'main', 'crater_crop', 'image')
    edge('crater_crop', 'main', 'crater_blur', 'image')
    edge('crater_blur', 'main', 'crater_edges', 'image')
    edge('crater_edges', 'main', 'crater_edge_mask', 'image')
    edge('crater_edge_mask', 'mask', 'crater_fit', 'mask')
    edge('crater_crop', 'main', 'crater_fit', 'image')
    edge('crater_fit', 'main', 'crater_disp', 'main')
    edge('crater_fit', 'coeffs', 'crater_numbers', 'data')
    note('note-crater',
         "Lecture : Canny trouve le rebord… mais aussi le pic central,\n"
         "les éjectas et le bord de l'ombre (points rouges).\n"
         "RANSAC garde le cercle soutenu par le plus de points (cyan).\n\n"
         "À tester : décocher « Robust » → le cercle gonfle (r +4 px)\n"
         "et colle moins au rebord (−25 % de points cyan).\n"
         "Déplacer le recadrage sur un autre cratère.\n"
         "Rayon en pixels : × résolution (m/px) pour un diamètre réel.",
         f6[0], f6[1] + DY, w=3 * DX - 20, h=DY - 40, bg='#dcfce7', fg='#14532d')

    note('note-intro',
         "DÉMO — Explorer une surface martienne\n\n"
         "Une seule image orbitale, aucune ligne de code au départ.\n"
         "1. On isole le dépôt sombre (albédo).\n"
         "2. On cartographie la rugosité du relief.\n"
         "3. On trace une coupe à travers les failles.\n"
         "4. Intuition : le dépôt sombre nappe-t-il le relief ?\n"
         "   → un nœud compare la rugosité dedans / dehors.\n"
         "5. On mesure un cratère : cercle ajusté au rebord,\n"
         "   RANSAC ignore pic central, éjectas et ombre.\n\n"
         "Tout paramètre est modifiable en direct.",
         0, 2 * DY + 170, w=2 * DX + 60, h=2 * DY + 90)
    note('note-intuition',
         "Lecture : rugosité médiane plus faible dans le dépôt sombre\n"
         "→ matériau jeune qui recouvre le relief ?\n\n"
         "Pistes à tester en direct : changer la fenêtre de rugosité,\n"
         "le seuil du masque, ou déplacer la coupe.\n"
         "Histogramme « surroundings » bimodal : plaines lisses + buttes\n"
         "→ prochaine question à creuser.",
         2 * DX + 60 + FRAME_GAP + 3 * DX + 60 + FRAME_GAP + 30, 2 * DY + 170 + DY + 120,
         w=DX - 20, h=DY - 40, bg='#dcfce7', fg='#14532d')

    return {'nodes': CANVAS + NODES, 'edges': EDGES, 'ui': {}}


if __name__ == '__main__':
    vn = build()
    with open(OUT_PATH, 'w', encoding='utf-8') as fh:
        json.dump(vn, fh, ensure_ascii=False, indent=2)
    print(f'wrote {OUT_PATH}: {len(NODES)} nodes, {len(EDGES)} edges')
