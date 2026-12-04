import cv2
import numpy as np
from registry import vision_node, NodeProcessor

CHANNELS = ['Luminance', 'Red', 'Green', 'Blue']
_BGR_INDEX = {'Blue': 0, 'Green': 1, 'Red': 2}
CHART_BG, CHART_GRID, CHART_LINE, CHART_TEXT = 18, (40, 40, 40), (0, 255, 100), (160, 160, 160)
CHART_PAD = 12


@vision_node(
    type_id='sci_line_profile',
    label='Line Profile',
    category='measure',
    icon='Activity',
    description=(
        "Extract the intensity profile along a line segment (microscopy, spectroscopy, materials, "
        "terrain transects). Works on images (chosen channel) and on float maps, whose values are "
        "kept as-is. Profile Values = DataFrame with one row per sample: sample, distance_px "
        "(from the start point), x, y (pixel coordinates) and value."
    ),
    inputs=[{'id': 'image', 'color': 'any'}],
    outputs=[
        {'id': 'main',    'color': 'image', 'label': 'Image + Line'},
        {'id': 'chart',   'color': 'image', 'label': 'Profile Chart'},
        {'id': 'profile', 'color': 'data',  'label': 'Profile Values'},
    ],
    params=[
        {'id': '_sec_geometry', 'label': 'Line Geometry', 'type': 'section'},
        {'id': 'x1',         'label': 'X1 (%)',         'type': 'float', 'default': 10.0, 'min': 0.0, 'max': 100.0},
        {'id': 'y1',         'label': 'Y1 (%)',         'type': 'float', 'default': 50.0, 'min': 0.0, 'max': 100.0},
        {'id': 'x2',         'label': 'X2 (%)',         'type': 'float', 'default': 90.0, 'min': 0.0, 'max': 100.0},
        {'id': 'y2',         'label': 'Y2 (%)',         'type': 'float', 'default': 50.0, 'min': 0.0, 'max': 100.0},
        {'id': '_sec_sampling', 'label': 'Sampling', 'type': 'section'},
        {'id': 'samples',    'label': 'Samples',        'type': 'int',   'default': 256,  'min': 16,  'max': 1024},
        {'id': 'line_width', 'label': 'Avg Width (px)', 'type': 'int',   'default': 1,    'min': 1,   'max': 21},
        {'id': 'channel',    'label': 'Channel',        'type': 'enum',  'options': CHANNELS, 'default': 0},
    ],
    resizable=True, min_width=250, min_height=150
)
class LineProfileNode(NodeProcessor):
    def process(self, inputs, params):
        img = inputs.get('image')
        if not isinstance(img, np.ndarray):
            return {'main': None, 'chart': None, 'profile': None}

        ih, iw = img.shape[:2]
        p1 = _to_px(params.get('x1', 10.0), params.get('y1', 50.0), iw, ih)
        p2 = _to_px(params.get('x2', 90.0), params.get('y2', 50.0), iw, ih)
        n = max(2, int(params.get('samples', 256)))
        lw = max(1, int(params.get('line_width', 1)))

        values_map = _channel(img, _resolve_channel(params.get('channel', 0)))
        xs = np.linspace(p1[0], p2[0], n, dtype=np.float32)
        ys = np.linspace(p1[1], p2[1], n, dtype=np.float32)
        profile = _sample(values_map, xs, ys, p1, p2, lw)

        return {
            'main': _draw_line(_display_u8(img), p1, p2),
            'chart': _draw_chart(profile, int(params.get('width', 400)), int(params.get('height', 200))),
            'profile': _to_table(xs, ys, profile, p1),
        }


def _resolve_channel(value) -> str:
    if isinstance(value, str) and value in CHANNELS:
        return value
    try:
        idx = int(value)
    except (TypeError, ValueError):
        return CHANNELS[0]
    return CHANNELS[idx] if 0 <= idx < len(CHANNELS) else CHANNELS[0]


def _to_px(x_pct, y_pct, iw, ih):
    """Percent → pixel centre, 100 % = last pixel (not one past the edge)."""
    return (int(round(float(x_pct) / 100.0 * (iw - 1))), int(round(float(y_pct) / 100.0 * (ih - 1))))


def _channel(img: np.ndarray, channel: str) -> np.ndarray:
    """Float32 2-D map of the measured values (no clipping: float maps keep their units)."""
    if img.ndim == 2 or (img.ndim == 3 and img.shape[2] == 1):
        return img.reshape(img.shape[:2]).astype(np.float32)
    bgr = img[..., :3].astype(np.float32)
    if channel == 'Luminance':
        return 0.114 * bgr[..., 0] + 0.587 * bgr[..., 1] + 0.299 * bgr[..., 2]
    return bgr[..., _BGR_INDEX[channel]]


def _sample(values_map, xs, ys, p1, p2, lw) -> np.ndarray:
    if lw <= 1:
        return cv2.remap(values_map, xs.reshape(1, -1), ys.reshape(1, -1), cv2.INTER_LINEAR)[0].astype(float)
    dx, dy = float(p2[0] - p1[0]), float(p2[1] - p1[1])
    length = max(np.hypot(dx, dy), 1e-6)
    nx, ny = -dy / length, dx / length
    strips = [
        cv2.remap(values_map, (xs + nx * off).reshape(1, -1).astype(np.float32),
                  (ys + ny * off).reshape(1, -1).astype(np.float32), cv2.INTER_LINEAR)[0]
        for off in np.linspace(-(lw - 1) / 2.0, (lw - 1) / 2.0, lw)
    ]
    return np.mean(strips, axis=0).astype(float)


def _to_table(xs, ys, profile, p1):
    import pandas as pd
    return pd.DataFrame({
        'sample': np.arange(len(profile)),
        'distance_px': np.round(np.hypot(xs - p1[0], ys - p1[1]).astype(float), 3),
        'x': np.round(xs.astype(float), 3),
        'y': np.round(ys.astype(float), 3),
        'value': profile,
    })


def _display_u8(img: np.ndarray) -> np.ndarray:
    """8-bit BGR copy for drawing only (data is sampled from the original values)."""
    if img.dtype == np.uint8:
        out = img
    elif float(np.nanmax(img)) <= 1.1:
        out = (np.nan_to_num(img) * 255).clip(0, 255).astype(np.uint8)
    else:
        out = np.nan_to_num(img).clip(0, 255).astype(np.uint8)
    if out.ndim == 2 or out.shape[2] == 1:
        return cv2.cvtColor(out.reshape(out.shape[:2]), cv2.COLOR_GRAY2BGR)
    return out[..., :3].copy()


def _draw_line(out, p1, p2):
    cv2.line(out, p1, p2, (0, 255, 100), 1, cv2.LINE_AA)
    cv2.circle(out, p1, 4, (0, 200, 255), -1)
    cv2.circle(out, p2, 4, (255, 100, 0), -1)
    return out


def _draw_chart(profile, cw, ch):
    chart = np.full((ch, cw, 3), CHART_BG, dtype=np.uint8)
    for i in range(1, 4):
        cv2.line(chart, (int(cw * i / 4), 0), (int(cw * i / 4), ch), CHART_GRID, 1)
        cv2.line(chart, (0, int(ch * i / 4)), (cw, int(ch * i / 4)), CHART_GRID, 1)
    finite = profile[np.isfinite(profile)]
    if finite.size == 0:
        return chart
    p_min, p_max = float(finite.min()), float(finite.max())
    if p_max <= p_min:
        p_max = p_min + 1.0
    norm_p = ((np.nan_to_num(profile, nan=p_min) - p_min) / (p_max - p_min) * (ch - 2 * CHART_PAD)).astype(int)
    pts = np.array([[int(i / len(norm_p) * cw), ch - CHART_PAD - v] for i, v in enumerate(norm_p)], dtype=np.int32)
    cv2.polylines(chart, [pts], False, CHART_LINE, 1, cv2.LINE_AA)
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(chart, f"{p_max:.1f}", (4, 14), font, 0.38, CHART_TEXT, 1)
    cv2.putText(chart, f"{p_min:.1f}", (4, ch - 4), font, 0.38, CHART_TEXT, 1)
    return chart
