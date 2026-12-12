import json
import re

import cv2
import numpy as np
from registry import vision_node, NodeProcessor

ORIGINS = ['As given', 'Bottom-left of each polygon']


def _as_point(p):
    if isinstance(p, dict):
        if 'x' in p and 'y' in p:
            return float(p['x']), float(p['y'])
        return None
    if isinstance(p, (list, tuple)) and len(p) >= 2 and not isinstance(p[0], (list, tuple, dict)):
        return float(p[0]), float(p[1])
    return None


def _parse_vertices(text):
    """'x,y; x,y; ...' or a JSON list of [x, y] / {x, y}. Several polygons: separate with '|'."""
    text = (text or '').strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        return _collect(data)
    except (ValueError, TypeError):
        pass
    polys = []
    for chunk in text.split('|'):
        pts = []
        for pair in re.split(r'[;\n]+', chunk):
            nums = re.findall(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', pair)
            if len(nums) >= 2:
                pts.append((float(nums[0]), float(nums[1])))
        if len(pts) >= 3:
            polys.append({'label': f'P{len(polys) + 1}', 'pts': pts})
    return polys


def _collect(data):
    """Normalises the accepted inputs into [{'label', 'pts'}]."""
    if data is None:
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, (list, tuple)) or not data:
        return []
    # A bare list of points is one polygon.
    if _as_point(data[0]) is not None:
        pts = [q for q in (_as_point(p) for p in data) if q is not None]
        return [{'label': 'P1', 'pts': pts}] if len(pts) >= 3 else []
    polys = []
    for i, item in enumerate(data):
        if isinstance(item, dict) and 'pts' in item:
            raw, label = item['pts'], item.get('label', f'P{i + 1}')
        elif isinstance(item, (list, tuple)):
            raw, label = item, f'P{i + 1}'
        else:
            continue
        pts = [q for q in (_as_point(p) for p in raw) if q is not None]
        if len(pts) >= 3:
            polys.append({'label': str(label), 'pts': pts})
    return polys


def polygon_properties(pts):
    """Exact properties of a simple polygon (shoelace / Green's theorem).
    Returns area, perimeter, centroid and second moments about the centroid."""
    p = np.asarray(pts, dtype=np.float64)
    x, y = p[:, 0], p[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cross = x * y1 - x1 * y
    a_signed = 0.5 * cross.sum()
    if abs(a_signed) < 1e-12:
        return None
    cx = ((x + x1) * cross).sum() / (6.0 * a_signed)
    cy = ((y + y1) * cross).sum() / (6.0 * a_signed)
    # Second moments about the origin, then parallel-axis theorem.
    ixx_o = ((y * y + y * y1 + y1 * y1) * cross).sum() / 12.0
    iyy_o = ((x * x + x * x1 + x1 * x1) * cross).sum() / 12.0
    ixy_o = ((x * y1 + 2 * x * y + 2 * x1 * y1 + x1 * y) * cross).sum() / 24.0
    s = 1.0 if a_signed > 0 else -1.0
    area = abs(a_signed)
    ixx = s * ixx_o - area * cy * cy
    iyy = s * iyy_o - area * cx * cx
    ixy = s * ixy_o - area * cx * cy
    perimeter = float(np.hypot(x1 - x, y1 - y).sum())
    return {
        'area': float(area), 'perimeter': perimeter,
        'cx': float(cx), 'cy': float(cy),
        'ixx': float(ixx), 'iyy': float(iyy), 'ixy': float(ixy),
        'xmin': float(x.min()), 'xmax': float(x.max()),
        'ymin': float(y.min()), 'ymax': float(y.max()),
    }


@vision_node(
    type_id='geom_polygon_props',
    label='Polygon Properties',
    category='measure',
    icon='Ruler',
    description=(
        "Exact area, perimeter, centroid (centre of gravity) and second moments of area "
        "of polygons, computed from their vertices (shoelace formula), not by counting pixels. "
        "Input: polygons from Mask to Polygon, a list of points, or vertices typed in the "
        "Vertices field ('x,y; x,y; …', polygons separated by '|'), e.g. a profile drawn "
        "from its dimensions. Px/Unit converts pixel coordinates to real units (1 = keep as is). "
        "Origin 'Bottom-left' measures the centroid from the lowest-left corner of each "
        "polygon's bounding box with y pointing up."
    ),
    inputs=[
        {'id': 'polygons', 'color': 'list', 'label': 'Polygons / Points'},
        {'id': 'px_per_unit', 'color': 'scalar', 'label': 'Px/Unit'},
        {'id': 'image', 'color': 'image', 'label': 'Image (preview, optional)'},
    ],
    outputs=[
        {'id': 'table', 'color': 'list', 'label': 'Table'},
        {'id': 'data', 'color': 'dict', 'label': 'First Polygon'},
        {'id': 'area', 'color': 'scalar', 'label': 'Area'},
        {'id': 'cx', 'color': 'scalar', 'label': 'Centroid X'},
        {'id': 'cy', 'color': 'scalar', 'label': 'Centroid Y'},
        {'id': 'polygons', 'color': 'list', 'label': 'Polygons'},
        {'id': 'main', 'color': 'image', 'label': 'Preview'},
    ],
    params=[
        {'id': 'vertices', 'label': 'Vertices', 'type': 'string', 'default': ''},
        {'id': 'px_per_unit', 'label': 'Px/Unit', 'type': 'float', 'default': 1.0, 'min': 1e-9, 'max': 1e9},
        {'id': 'unit', 'label': 'Unit Name', 'type': 'string', 'default': 'px'},
        {'id': 'y_up', 'label': 'Input Y Points Up', 'type': 'bool', 'default': False},
        {'id': 'origin', 'label': 'Origin', 'type': 'enum', 'options': ORIGINS, 'default': 0},
    ],
)
class PolygonPropertiesNode(NodeProcessor):
    def process(self, inputs, params):
        image = inputs.get('image')
        polys = _collect(inputs.get('polygons')) or _parse_vertices(params.get('vertices', ''))
        empty = {'table': [], 'data': {}, 'area': 0.0, 'cx': 0.0, 'cy': 0.0,
                 'polygons': [], 'main': image}
        if not polys:
            return empty

        f_in = inputs.get('px_per_unit')
        factor = float(f_in) if f_in is not None else float(params.get('px_per_unit', 1.0))
        if not np.isfinite(factor) or factor <= 0:
            factor = 1.0
        unit = str(params.get('unit', 'px') or 'px')
        y_up = bool(params.get('y_up', False))
        bottom_left = int(params.get('origin', 0)) == 1

        table = []
        for poly in polys:
            raw = np.asarray(poly['pts'], dtype=np.float64)
            pts = raw / factor
            if bottom_left:
                x0 = pts[:, 0].min()
                if y_up:
                    pts = np.stack([pts[:, 0] - x0, pts[:, 1] - pts[:, 1].min()], axis=1)
                else:
                    pts = np.stack([pts[:, 0] - x0, pts[:, 1].max() - pts[:, 1]], axis=1)
            props = polygon_properties(pts)
            if props is None:
                continue
            raw_c = polygon_properties(raw)
            table.append({
                'label': poly['label'],
                'area': props['area'],
                'perimeter': props['perimeter'],
                'cx': props['cx'], 'cy': props['cy'],
                'width': props['xmax'] - props['xmin'],
                'height': props['ymax'] - props['ymin'],
                'ixx': props['ixx'], 'iyy': props['iyy'], 'ixy': props['ixy'],
                'n_vertices': int(len(pts)),
                'unit': unit,
                'cx_px': raw_c['cx'], 'cy_px': raw_c['cy'],
            })

        if not table:
            return empty
        first = table[0]
        return {'table': table, 'data': first, 'area': first['area'],
                'cx': first['cx'], 'cy': first['cy'],
                # Same polygons, input coordinates: lets typed vertices feed other nodes.
                'polygons': [{'label': p['label'], 'pts': [list(map(float, q)) for q in p['pts']]}
                             for p in polys],
                'main': self._preview(polys, table, image, y_up, unit)}

    @staticmethod
    def _preview(polys, table, image, y_up, unit):
        if image is not None:
            canvas = image.copy()
            if canvas.ndim == 2:
                canvas = cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)

            def to_px(p):
                return np.asarray(p, dtype=np.float64)
        else:
            allp = np.concatenate([np.asarray(p['pts'], dtype=np.float64) for p in polys])
            lo, hi = allp.min(axis=0), allp.max(axis=0)
            span = max(float((hi - lo).max()), 1e-9)
            size, margin = 480, 30
            k = (size - 2 * margin) / span
            w = int((hi[0] - lo[0]) * k) + 2 * margin
            h = int((hi[1] - lo[1]) * k) + 2 * margin
            canvas = np.full((max(h, 60), max(w, 60), 3), 255, np.uint8)

            def to_px(p):
                p = (np.asarray(p, dtype=np.float64) - lo) * k + margin
                if y_up:
                    p[..., 1] = canvas.shape[0] - p[..., 1]
                return p

        for poly, row in zip(polys, table):
            pts = np.round(to_px(poly['pts'])).astype(np.int32)
            cv2.polylines(canvas, [pts], True, (255, 0, 0), 1, cv2.LINE_AA)
            c = np.round(to_px([[row['cx_px'], row['cy_px']]])[0]).astype(int)
            cx, cy = int(c[0]), int(c[1])
            cv2.drawMarker(canvas, (cx, cy), (0, 0, 220), cv2.MARKER_CROSS, 14, 2)
            txt = f"{row['label']}  A={row['area']:.4g} {unit}2"
            cv2.putText(canvas, txt, (cx + 8, cy - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                        (0, 0, 0), 1, cv2.LINE_AA)
        return canvas
