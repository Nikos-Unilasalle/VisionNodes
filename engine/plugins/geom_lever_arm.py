import cv2
import numpy as np
from registry import vision_node, NodeProcessor

PIVOTS = ['Bottom-left vertex', 'Bottom-right vertex', 'Fixed point']


def _points(raw):
    pts = []
    for p in raw or []:
        if isinstance(p, dict) and 'x' in p and 'y' in p:
            pts.append((float(p['x']), float(p['y'])))
        elif isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append((float(p[0]), float(p[1])))
    return np.asarray(pts, dtype=np.float64)


def _collect(data):
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, (list, tuple)):
        return []
    polys = []
    for i, item in enumerate(data):
        if isinstance(item, dict) and 'pts' in item:
            pts, label = _points(item['pts']), str(item.get('label', f'P{i + 1}'))
        else:
            continue
        if len(pts) >= 3:
            polys.append((label, pts))
    return polys


def _area_centroid(p):
    x, y = p[:, 0], p[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cross = x * y1 - x1 * y
    a = 0.5 * cross.sum()
    if abs(a) < 1e-12:
        return None
    return abs(a), ((x + x1) * cross).sum() / (6 * a), ((y + y1) * cross).sum() / (6 * a)


def pick_pivot(pts, mode, band_pct, y_up):
    """Bottom corner on the left or right: among the vertices in the bottom band
    (band_pct % of the polygon height above the lowest vertex), the leftmost
    (mode 0) or rightmost (mode 1). A band rather than a single level tolerates
    a slightly tilted base (skewed scan) and small notches at the corners."""
    ys = pts[:, 1]
    low = ys.min() if y_up else ys.max()
    tol = (ys.max() - ys.min()) * band_pct / 100.0
    near = pts[np.abs(ys - low) <= tol + 1e-9]
    i = int(np.argmin(near[:, 0])) if mode == 0 else int(np.argmax(near[:, 0]))
    return near[i]


@vision_node(
    type_id='geom_lever_arm',
    label='Lever Arm',
    category='measure',
    icon='Scale',
    description=(
        "Horizontal distance from the centroid (centre of gravity) of each polygon to a pivot, "
        "and the resulting moment M = γ · A · d. The pivot is a vertex of the polygon itself "
        "(leftmost or rightmost vertex of the bottom band, a % of the polygon height) or a fixed point, so a "
        "few stray pixels on the bounding box cannot move it. Signed dx = x_G − x_pivot "
        "(> 0: centroid to the right of the pivot). Typical use: overturning check of a wall "
        "section, tipping of a block, balance of a shape. Feed polygons from Mask to Polygon "
        "or Polygon Properties."
    ),
    inputs=[
        {'id': 'polygons', 'color': 'list', 'label': 'Polygons'},
        {'id': 'px_per_unit', 'color': 'scalar', 'label': 'Px/Unit'},
        {'id': 'image', 'color': 'image', 'label': 'Image (preview, optional)'},
    ],
    outputs=[
        {'id': 'table', 'color': 'list', 'label': 'Table'},
        {'id': 'lever_arm', 'color': 'scalar', 'label': 'Lever Arm (first)'},
        {'id': 'moment', 'color': 'scalar', 'label': 'Moment (first)'},
        {'id': 'main', 'color': 'image', 'label': 'Preview'},
    ],
    params=[
        {'id': 'pivot', 'label': 'Pivot', 'type': 'enum', 'options': PIVOTS, 'default': 1},
        {'id': 'band_pct', 'label': 'Bottom Band (% height)', 'type': 'float',
         'default': 5.0, 'min': 0.0, 'max': 100.0},
        {'id': 'pivot_x', 'label': 'Fixed Pivot X (input units)', 'type': 'float', 'default': 0.0,
         'min': -1e9, 'max': 1e9},
        {'id': 'pivot_y', 'label': 'Fixed Pivot Y (input units)', 'type': 'float', 'default': 0.0,
         'min': -1e9, 'max': 1e9},
        {'id': 'y_up', 'label': 'Input Y Points Up', 'type': 'bool', 'default': False},
        {'id': 'px_per_unit', 'label': 'Px/Unit', 'type': 'float', 'default': 1.0, 'min': 1e-9, 'max': 1e9},
        {'id': 'unit', 'label': 'Unit Name', 'type': 'string', 'default': 'px'},
        {'id': 'gamma', 'label': 'Unit Weight γ', 'type': 'float', 'default': 1.0, 'min': 0.0, 'max': 1e9},
    ],
)
class LeverArmNode(NodeProcessor):
    def process(self, inputs, params):
        image = inputs.get('image')
        polys = _collect(inputs.get('polygons'))
        empty = {'table': [], 'lever_arm': 0.0, 'moment': 0.0, 'main': image}
        if not polys:
            return empty

        f_in = inputs.get('px_per_unit')
        factor = float(f_in) if f_in is not None else float(params.get('px_per_unit', 1.0))
        if not np.isfinite(factor) or factor <= 0:
            factor = 1.0
        mode = int(params.get('pivot', 1))
        band = float(params.get('band_pct', 5.0))
        y_up = bool(params.get('y_up', False))
        gamma = float(params.get('gamma', 1.0))
        unit = str(params.get('unit', 'px') or 'px')

        table, marks = [], []
        for label, pts in polys:
            ac = _area_centroid(pts)
            if ac is None:
                continue
            area_px, gx, gy = ac
            if mode == 2:
                piv = np.array([float(params.get('pivot_x', 0.0)), float(params.get('pivot_y', 0.0))])
            else:
                piv = pick_pivot(pts, mode, band, y_up)
            dx = (gx - piv[0]) / factor
            area = area_px / factor ** 2
            table.append({
                'label': label,
                'area': area,
                'lever_arm': abs(dx),
                'dx': dx,
                'moment': gamma * area * abs(dx),
                'pivot_x': piv[0] / factor, 'pivot_y': piv[1] / factor,
                'cx': gx / factor, 'cy': gy / factor,
                'unit': unit,
            })
            marks.append((pts, piv, (gx, gy)))

        if not table:
            return empty
        return {'table': table, 'lever_arm': table[0]['lever_arm'], 'moment': table[0]['moment'],
                'main': self._preview(image, marks, table, unit) if image is not None else None}

    @staticmethod
    def _preview(image, marks, table, unit):
        canvas = image.copy()
        if canvas.ndim == 2:
            canvas = cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)
        for (pts, piv, g), row in zip(marks, table):
            cv2.polylines(canvas, [np.round(pts).astype(np.int32)], True, (255, 0, 0), 1, cv2.LINE_AA)
            P = (int(round(piv[0])), int(round(piv[1])))
            G = (int(round(g[0])), int(round(g[1])))
            cv2.drawMarker(canvas, G, (0, 0, 220), cv2.MARKER_CROSS, 12, 2)
            cv2.circle(canvas, P, 4, (0, 140, 255), -1, cv2.LINE_AA)
            # Vertical through G down to the pivot level, then the lever arm along it.
            cv2.line(canvas, G, (G[0], P[1]), (0, 0, 220), 1, cv2.LINE_AA)
            cv2.arrowedLine(canvas, P, (G[0], P[1]), (0, 140, 255), 1, cv2.LINE_AA, tipLength=0.15)
            cv2.putText(canvas, f"d={row['lever_arm']:.3g} {unit}", (min(P[0], G[0]), P[1] + 14),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 0, 0), 1, cv2.LINE_AA)
        return canvas
