import cv2
import numpy as np
from registry import vision_node, NodeProcessor


def _binary(mask):
    m = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY) if mask.ndim == 3 else mask
    return (m > 0).astype(np.uint8)


def signed_area(pts):
    x, y = pts[:, 0], pts[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def offset_polygon(pts, d, miter_limit=4.0):
    """Moves every edge of a simple polygon outward by d (inward if d < 0),
    keeping sharp corners (miter joins, clamped at miter_limit * |d|)."""
    pts = np.asarray(pts, dtype=np.float64)
    if d == 0 or len(pts) < 3:
        return pts
    sign = 1.0 if signed_area(pts) > 0 else -1.0
    edges = np.roll(pts, -1, axis=0) - pts
    lengths = np.linalg.norm(edges, axis=1)
    lengths[lengths == 0] = 1.0
    # Outward unit normal of each edge (orientation-independent thanks to sign).
    normals = sign * np.stack([edges[:, 1], -edges[:, 0]], axis=1) / lengths[:, None]
    n_prev = np.roll(normals, 1, axis=0)
    bis = n_prev + normals
    denom = 1.0 + np.sum(n_prev * normals, axis=1)
    denom = np.maximum(denom, 2.0 / (miter_limit ** 2))
    return pts + d * bis / denom[:, None]


@vision_node(
    type_id='geom_mask_to_polygon',
    label='Mask to Polygon',
    category='geometry',
    icon='Shapes',
    description=(
        "Turns the blobs of a binary mask into straight-sided polygons in pixel coordinates. "
        "The outer contour is simplified with Ramer-Douglas-Peucker (tolerance in px), so "
        "corners rounded by morphology become sharp again. Offset moves every edge outward "
        "(or inward if negative) with sharp corners: 0.5 px makes the polygon follow the "
        "pixel edges (its area matches the pixel count); add half a line width to include "
        "a drawn outline. Holes are ignored (use Fill Holes upstream). "
        "Feed the result to Polygon Properties."
    ),
    inputs=[
        {'id': 'mask', 'color': 'mask'},
        {'id': 'image', 'color': 'image', 'label': 'Image (preview, optional)'},
    ],
    outputs=[
        {'id': 'polygons', 'color': 'list', 'label': 'Polygons'},
        {'id': 'count', 'color': 'scalar', 'label': 'Count'},
        {'id': 'main', 'color': 'image', 'label': 'Preview'},
    ],
    params=[
        {'id': 'max_polygons', 'label': 'Max Polygons', 'type': 'int', 'default': 1, 'min': 1, 'max': 500},
        {'id': 'min_area', 'label': 'Min Area (px)', 'type': 'float', 'default': 100.0, 'min': 0.0, 'max': 1e9},
        {'id': 'epsilon', 'label': 'Tolerance (px)', 'type': 'float', 'default': 2.0, 'min': 0.0, 'max': 50.0},
        {'id': 'offset', 'label': 'Offset (px)', 'type': 'float', 'default': 0.5, 'min': -50.0, 'max': 50.0},
        {'id': 'order', 'label': 'Order', 'type': 'enum',
         'options': ['Largest first', 'Left to right', 'Top to bottom'], 'default': 0},
    ],
)
class MaskToPolygonNode(NodeProcessor):
    def process(self, inputs, params):
        mask = inputs.get('mask')
        image = inputs.get('image')
        if mask is None:
            return {'polygons': [], 'count': 0, 'main': image}

        binary = _binary(mask)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        min_area = float(params.get('min_area', 100.0))
        contours = [c for c in contours if cv2.contourArea(c) >= min_area]
        contours.sort(key=cv2.contourArea, reverse=True)
        contours = contours[:max(1, int(params.get('max_polygons', 1)))]

        order = int(params.get('order', 0))
        if order == 1:
            contours.sort(key=lambda c: float(c[:, 0, 0].mean()))
        elif order == 2:
            contours.sort(key=lambda c: float(c[:, 0, 1].mean()))

        eps = float(params.get('epsilon', 2.0))
        offset = float(params.get('offset', 0.5))
        polygons = []
        for i, c in enumerate(contours):
            approx = cv2.approxPolyDP(c, eps, True) if eps > 0 else c
            pts = approx.reshape(-1, 2).astype(np.float64)
            if len(pts) < 3:
                continue
            pts = offset_polygon(pts, offset)
            polygons.append({
                'id': i + 1,
                'label': f'P{i + 1}',
                'pts': [[round(float(x), 3), round(float(y), 3)] for x, y in pts],
                'relative': False,
                'n_vertices': int(len(pts)),
            })

        return {'polygons': polygons, 'count': len(polygons),
                'main': self._preview(binary, image, polygons)}

    @staticmethod
    def _preview(binary, image, polygons):
        if image is not None:
            canvas = image.copy()
            if canvas.ndim == 2:
                canvas = cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)
        else:
            canvas = cv2.cvtColor(binary * 120, cv2.COLOR_GRAY2BGR)
        for p in polygons:
            pts = np.round(np.array(p['pts'])).astype(np.int32)
            cv2.polylines(canvas, [pts], True, (255, 0, 0), 1, cv2.LINE_AA)
            for q in pts:
                cv2.circle(canvas, (int(q[0]), int(q[1])), 3, (0, 170, 0), -1, cv2.LINE_AA)
        return canvas
