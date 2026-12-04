"""
geom_fit_curve.py — fit a curve model to a point set (polynomial, spline, circle, ellipse).

Generic last step of a curve-detection chain: edges / ridge map → threshold →
skeleton (mask) or Curve Trace (points) → Fit Curve. Turns a cloud of pixels
into a smooth analytic curve, optionally with RANSAC so clutter pixels do not
drag the fit away.
"""

import warnings
from typing import Callable, NamedTuple

import cv2
import numpy as np
from registry import NodeProcessor, send_notification, vision_node

_NOTIF = 'geom_fit_curve'
_MAX_POINTS = 3000          # subsample cap for speed
_DENSE_SAMPLES = 2000       # resolution used to measure distance to free-form curves
_SUBSAMPLE_SEED = 0         # deterministic subsampling → stable output between runs

MODEL_POLY_X, MODEL_POLY_Y, MODEL_SPLINE, MODEL_CIRCLE, MODEL_ELLIPSE = range(5)
MODEL_NAMES = ['Polynomial y = f(x)', 'Polynomial x = f(y)', 'B-Spline (free curve)',
               'Circle', 'Ellipse']
MODEL_SHORT_NAMES = ['Poly y(x)', 'Poly x(y)', 'Spline', 'Circle', 'Ellipse']

LABEL_FONT_SCALE = 0.55     # overlay label size, shrunk to fit narrow images
LABEL_MIN_FONT_SCALE = 0.3
LABEL_MARGIN = 8

CURVE_COLOR = (0, 220, 0)
INLIER_COLOR = (255, 200, 0)
OUTLIER_COLOR = (60, 60, 230)


class Model(NamedTuple):
    min_points: int
    fit: Callable[[np.ndarray], object]
    sample: Callable[[object, int, np.ndarray], np.ndarray]     # (params, n, all_pts) → (n, 2)
    residuals: Callable[[object, np.ndarray], np.ndarray]       # (params, pts) → (N,)
    coeffs: Callable[[object], list]


# ── point collection ─────────────────────────────────────────────────────────

def _points_from_list(raw) -> np.ndarray:
    pts = []
    for p in raw or []:
        if isinstance(p, dict) and 'x' in p and 'y' in p:
            pts.append((float(p['x']), float(p['y'])))
        elif isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append((float(p[0]), float(p[1])))
    return np.asarray(pts, dtype=np.float64).reshape(-1, 2)


def _points_from_mask(mask) -> np.ndarray:
    if not isinstance(mask, np.ndarray):
        return np.empty((0, 2))
    gray = cv2.cvtColor(mask, cv2.COLOR_BGR2GRAY) if mask.ndim == 3 else mask
    ys, xs = np.nonzero(gray > 0)
    return np.column_stack([xs, ys]).astype(np.float64)


def collect_points(inputs: dict) -> np.ndarray:
    pts = np.vstack([_points_from_mask(inputs.get('mask')),
                     _points_from_list(inputs.get('points'))])
    pts = np.unique(pts, axis=0) if len(pts) else pts
    if len(pts) > _MAX_POINTS:
        rng = np.random.default_rng(_SUBSAMPLE_SEED)
        pts = pts[np.sort(rng.choice(len(pts), _MAX_POINTS, replace=False))]
    return pts


# ── generic geometry helpers ─────────────────────────────────────────────────

def polyline_distance(curve: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Distance from each point to a densely sampled open polyline (nearest segment)."""
    from scipy.spatial import cKDTree
    _, idx = cKDTree(curve).query(pts)
    best = np.full(len(pts), np.inf)
    for a_off, b_off in ((-1, 0), (0, 1)):
        a = curve[np.clip(idx + a_off, 0, len(curve) - 1)]
        b = curve[np.clip(idx + b_off, 0, len(curve) - 1)]
        ab = b - a
        denom = np.maximum((ab ** 2).sum(axis=1), 1e-12)
        t = np.clip(((pts - a) * ab).sum(axis=1) / denom, 0.0, 1.0)
        proj = a + ab * t[:, None]
        best = np.minimum(best, np.hypot(*(pts - proj).T))
    return best


def order_points(pts: np.ndarray) -> np.ndarray:
    """Greedy nearest-neighbour chain starting at the point farthest from the centroid."""
    remaining = np.ones(len(pts), dtype=bool)
    current = int(np.argmax(((pts - pts.mean(axis=0)) ** 2).sum(axis=1)))
    order = [current]
    remaining[current] = False
    for _ in range(len(pts) - 1):
        cand = np.flatnonzero(remaining)
        d = ((pts[cand] - pts[current]) ** 2).sum(axis=1)
        current = int(cand[np.argmin(d)])
        order.append(current)
        remaining[current] = False
    return pts[order]


# ── models ───────────────────────────────────────────────────────────────────

def _poly_model(degree: int, swap: bool) -> Model:
    """swap=False: y = f(x); swap=True: x = f(y)."""
    def split(pts):
        return (pts[:, 1], pts[:, 0]) if swap else (pts[:, 0], pts[:, 1])

    def fit(pts):
        u, v = split(pts)
        with warnings.catch_warnings():
            # RANSAC minimal samples are often ill-conditioned; the consensus vote handles it
            warnings.simplefilter('ignore', np.exceptions.RankWarning)
            return np.polyfit(u, v, degree)

    def sample(c, n, all_pts):
        u_all, _ = split(all_pts)
        u = np.linspace(u_all.min(), u_all.max(), n)
        v = np.polyval(c, u)
        return np.column_stack([v, u] if swap else [u, v])

    def residuals(c, pts):
        u, v = split(pts)
        return np.abs(v - np.polyval(c, u))

    return Model(degree + 1, fit, sample, residuals, lambda c: [float(x) for x in c])


def _circle_fit(pts):
    # Kåsa algebraic fit: x² + y² + Dx + Ey + F = 0
    a = np.column_stack([pts[:, 0], pts[:, 1], np.ones(len(pts))])
    b = -(pts ** 2).sum(axis=1)
    d, e, f = np.linalg.lstsq(a, b, rcond=None)[0]
    cx, cy = -d / 2, -e / 2
    return cx, cy, float(np.sqrt(max(cx ** 2 + cy ** 2 - f, 0.0)))


def _circle_sample(c, n, _all_pts):
    t = np.linspace(0, 2 * np.pi, n)
    return np.column_stack([c[0] + c[2] * np.cos(t), c[1] + c[2] * np.sin(t)])


def _circle_residuals(c, pts):
    return np.abs(np.hypot(pts[:, 0] - c[0], pts[:, 1] - c[1]) - c[2])


def _ellipse_fit(pts):
    (cx, cy), (w, h), angle = cv2.fitEllipse(pts.astype(np.float32))
    if not np.all(np.isfinite([cx, cy, w, h])) or min(w, h) <= 0:
        raise ValueError('degenerate ellipse')
    if w < h:   # normalise: first axis = major axis
        w, h, angle = h, w, angle + 90.0
    return float(cx), float(cy), float(w), float(h), float(angle % 180.0)


def _ellipse_sample(c, n, _all_pts):
    cx, cy, major, minor, angle = c
    t = np.linspace(0, 2 * np.pi, n)
    th = np.radians(angle)
    x, y = major / 2 * np.cos(t), minor / 2 * np.sin(t)
    return np.column_stack([cx + x * np.cos(th) - y * np.sin(th),
                            cy + x * np.sin(th) + y * np.cos(th)])


def _ellipse_residuals(c, pts):
    return polyline_distance(_ellipse_sample(c, _DENSE_SAMPLES, pts), pts)


def _spline_model(smoothing: float) -> Model:
    def fit(pts):
        from scipy.interpolate import splprep
        ordered = order_points(pts)
        tck, _ = splprep(ordered.T, s=smoothing ** 2 * len(ordered), k=3)
        return tck

    def sample(tck, n, _all_pts):
        from scipy.interpolate import splev
        return np.column_stack(splev(np.linspace(0, 1, n), tck))

    def residuals(tck, pts):
        return polyline_distance(sample(tck, _DENSE_SAMPLES, pts), pts)

    return Model(4, fit, sample, residuals, lambda _tck: [])


def build_model(model_id: int, degree: int, smoothing: float) -> Model:
    if model_id == MODEL_POLY_Y:
        return _poly_model(degree, swap=True)
    if model_id == MODEL_SPLINE:
        return _spline_model(smoothing)
    if model_id == MODEL_CIRCLE:
        return Model(3, _circle_fit, _circle_sample, _circle_residuals, lambda c: [float(x) for x in c])
    if model_id == MODEL_ELLIPSE:
        return Model(5, _ellipse_fit, _ellipse_sample, _ellipse_residuals, lambda c: list(c))
    return _poly_model(degree, swap=False)


# ── estimation ───────────────────────────────────────────────────────────────

def fit_ransac(model: Model, pts: np.ndarray, threshold: float, iterations: int):
    """Returns (params, inlier mask). Refits on the best consensus set."""
    rng = np.random.default_rng(_SUBSAMPLE_SEED)
    best_mask, best_count = None, -1
    for _ in range(iterations):
        subset = pts[rng.choice(len(pts), model.min_points, replace=False)]
        try:
            params = model.fit(subset)
            mask = model.residuals(params, pts) < threshold
        except (ValueError, np.linalg.LinAlgError, cv2.error):
            continue
        count = int(mask.sum())
        if count > best_count:
            best_mask, best_count = mask, count
    if best_mask is None or best_count < model.min_points:
        params = model.fit(pts)
        return params, model.residuals(params, pts) < threshold
    params = model.fit(pts[best_mask])
    return params, model.residuals(params, pts) < threshold


def fit_curve(model: Model, pts: np.ndarray, robust: bool, threshold: float, iterations: int):
    if robust and model.min_points < len(pts):
        return fit_ransac(model, pts, threshold, iterations)
    params = model.fit(pts)
    return params, model.residuals(params, pts) < threshold


# ── rendering ────────────────────────────────────────────────────────────────

def _base_canvas(inputs: dict, pts: np.ndarray) -> np.ndarray:
    for key in ('image', 'mask'):
        src = inputs.get(key)
        if isinstance(src, np.ndarray):
            if src.ndim == 2:
                return cv2.cvtColor(src.astype(np.uint8), cv2.COLOR_GRAY2BGR)
            return src.copy()
    w, h = (pts.max(axis=0) + 10).astype(int) if len(pts) else (100, 100)
    return np.zeros((max(h, 1), max(w, 1), 3), np.uint8)


def draw_overlay(canvas, pts, inliers, curve, label, show_outliers):
    out = canvas.copy()
    h, w = out.shape[:2]
    ip = np.round(pts).astype(int)
    inside = (ip[:, 0] >= 0) & (ip[:, 0] < w) & (ip[:, 1] >= 0) & (ip[:, 1] < h)
    for sel, color in ((inside & inliers, INLIER_COLOR), (inside & ~inliers, OUTLIER_COLOR)):
        if color == OUTLIER_COLOR and not show_outliers:
            continue
        out[ip[sel, 1], ip[sel, 0]] = color
    if len(curve) >= 2:
        poly = np.round(curve).astype(np.int32).reshape(-1, 1, 2)
        cv2.polylines(out, [poly], False, CURVE_COLOR, 2, cv2.LINE_AA)
    _draw_label(out, label)
    return out


def _draw_label(out, label):
    font = cv2.FONT_HERSHEY_SIMPLEX
    text_w = cv2.getTextSize(label, font, LABEL_FONT_SCALE, 1)[0][0]
    room = max(out.shape[1] - 2 * LABEL_MARGIN, 1)
    scale = max(LABEL_MIN_FONT_SCALE, LABEL_FONT_SCALE * min(1.0, room / max(text_w, 1)))
    org = (LABEL_MARGIN, LABEL_MARGIN + int(28 * scale))
    cv2.putText(out, label, org, font, scale, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(out, label, org, font, scale, CURVE_COLOR, 1, cv2.LINE_AA)


# ── node ─────────────────────────────────────────────────────────────────────

def _empty(main=None):
    return {'main': main, 'curve': [], 'coeffs': [], 'rmse': 0.0, 'inliers': 0}


@vision_node(
    type_id='geom_fit_curve',
    label='Fit Curve',
    category='geometry',
    icon='Spline',
    description=(
        "Fits a curve model to the white pixels of a mask (skeleton, edges) and/or a point list: "
        "polynomial y=f(x) or x=f(y), smoothing B-spline (free curve, points auto-ordered), circle "
        "or ellipse. Robust mode uses RANSAC to ignore clutter (not applied to B-spline). "
        "Outputs the sampled curve, the model coefficients (poly: highest degree first; circle: "
        "cx, cy, r; ellipse: cx, cy, major, minor, angle), RMSE and inlier count."
    ),
    inputs=[
        {'id': 'mask',   'label': 'Mask',   'color': 'mask'},
        {'id': 'points', 'label': 'Points', 'color': 'points'},
        {'id': 'image',  'label': 'Background', 'color': 'image'},
    ],
    outputs=[
        {'id': 'main',    'label': 'Overlay', 'color': 'image'},
        {'id': 'curve',   'label': 'Curve',   'color': 'points'},
        {'id': 'coeffs',  'label': 'Coefficients', 'color': 'list'},
        {'id': 'rmse',    'label': 'RMSE (px)', 'color': 'scalar'},
        {'id': 'inliers', 'label': 'Inliers', 'color': 'scalar'},
    ],
    params=[
        {'id': 'model', 'label': 'Model', 'type': 'enum', 'options': MODEL_NAMES, 'default': 0},
        {'id': 'degree', 'label': 'Poly Degree', 'type': 'int', 'default': 2, 'min': 1, 'max': 6},
        {'id': 'smoothing', 'label': 'Spline Smoothing (px)', 'type': 'float', 'default': 1.0,
         'min': 0.0, 'max': 20.0, 'step': 0.1, 'show_if': {'param': 'model', 'value': MODEL_SPLINE}},
        {'id': 'robust', 'label': 'Robust (RANSAC)', 'type': 'boolean', 'default': False},
        {'id': 'threshold', 'label': 'Inlier Dist (px)', 'type': 'float', 'default': 2.0,
         'min': 0.5, 'max': 30.0, 'step': 0.5},
        {'id': 'iterations', 'label': 'RANSAC Iterations', 'type': 'int', 'default': 300,
         'min': 10, 'max': 5000, 'show_if': {'param': 'robust', 'value': True}},
        {'id': 'samples', 'label': 'Curve Samples', 'type': 'int', 'default': 200, 'min': 10, 'max': 5000},
    ]
)
class FitCurveNode(NodeProcessor):

    def process(self, inputs, params):
        if all(inputs.get(k) is None for k in ('mask', 'points')):
            send_notification('Fit Curve: connect a mask or a point list', level='warning', notif_id=_NOTIF)
            return _empty()

        pts = collect_points(inputs)
        model_id = int(params.get('model', MODEL_POLY_X))
        model = build_model(model_id, int(params.get('degree', 2)), float(params.get('smoothing', 1.0)))
        canvas = _base_canvas(inputs, pts)

        if len(pts) < model.min_points:
            send_notification(f'Fit Curve: need at least {model.min_points} points, got {len(pts)}',
                              level='warning', notif_id=_NOTIF)
            return _empty(canvas)

        robust = bool(params.get('robust', False)) and model_id != MODEL_SPLINE
        threshold = float(params.get('threshold', 2.0))
        try:
            fitted, inliers = fit_curve(model, pts, robust, threshold, int(params.get('iterations', 300)))
        except (ValueError, TypeError, np.linalg.LinAlgError, cv2.error) as exc:
            send_notification(f'Fit Curve: fit failed ({exc})', level='error', notif_id=_NOTIF)
            return _empty(canvas)

        curve = model.sample(fitted, int(params.get('samples', 200)), pts)
        res = model.residuals(fitted, pts[inliers]) if inliers.any() else model.residuals(fitted, pts)
        rmse = float(np.sqrt(np.mean(res ** 2)))
        label = f'{MODEL_SHORT_NAMES[model_id]}  rmse {rmse:.2f}px  {int(inliers.sum())}/{len(pts)} pts'

        return {
            'main': draw_overlay(canvas, pts, inliers, curve, label, robust),
            'curve': [{'x': float(x), 'y': float(y)} for x, y in curve],
            'coeffs': model.coeffs(fitted),
            'rmse': round(rmse, 4),
            'inliers': int(inliers.sum()),
        }
