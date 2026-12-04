import cv2
import numpy as np

from registry import vision_node, NodeProcessor

LAYOUTS = ['Wide', 'Long']
CHANNELS = ['Luma', 'Red', 'Green', 'Blue', 'Mean']
DEFAULT_SAMPLES = 20000
PERCENTILES = (5, 95)


def _resolve(value, options, default):
    """Enum value arriving as an index (UI) or as the option string (templates/tests)."""
    if isinstance(value, str) and value in options:
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= int(value) < len(options):
        return options[int(value)]
    return default


def _as_2d(values: np.ndarray, channel: str) -> np.ndarray:
    arr = np.asarray(values)
    if arr.ndim == 2:
        return arr.astype(np.float64)
    if arr.ndim != 3:
        raise ValueError(f'values must be a 2-D map or an image, got shape {arr.shape}')
    if arr.shape[2] == 1:
        return arr[..., 0].astype(np.float64)
    bgr = arr[..., :3].astype(np.float64)
    if channel == 'Luma':
        return 0.114 * bgr[..., 0] + 0.587 * bgr[..., 1] + 0.299 * bgr[..., 2]
    if channel == 'Mean':
        return bgr.mean(axis=2)
    return bgr[..., {'Blue': 0, 'Green': 1, 'Red': 2}[channel]]


def _fit(arr: np.ndarray, shape) -> np.ndarray:
    """Nearest-neighbour resize of a mask / label map to the value map shape."""
    a = arr[..., 0] if arr.ndim == 3 else arr
    if a.shape == tuple(shape):
        return a
    resized = cv2.resize(a.astype(np.float32), (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST)
    return resized.astype(a.dtype)


def _parse_names(text: str):
    """'inside,outside' → positional names; '1=plain,2=knobs' → names by label value."""
    by_label, positional = {}, []
    for item in (s.strip() for s in str(text or '').split(',')):
        if not item:
            continue
        key, sep, name = item.partition('=')
        if sep and key.strip().lstrip('-').isdigit():
            by_label[int(key)] = name.strip()
        else:
            positional.append(item)
    return by_label, positional


def _zones(shape, mask, labels, names_text):
    """Returns [(name, boolean selector)] in display order."""
    by_label, positional = _parse_names(names_text)
    if labels is not None:
        lab = _fit(np.asarray(labels), shape).astype(np.int64)
        ids = [int(v) for v in np.unique(lab) if v > 0]
        named = [by_label.get(v, positional[i] if i < len(positional) else f'zone_{v}')
                 for i, v in enumerate(ids)]
        return [(n, lab == v) for n, v in zip(named, ids)]
    if mask is not None:
        inside = _fit(np.asarray(mask), shape) > 0
        first = positional[0] if positional else 'inside'
        second = positional[1] if len(positional) > 1 else 'outside'
        return [(first, inside), (second, ~inside)]
    return [(positional[0] if positional else 'all', np.ones(shape, bool))]


def _zone_stats(name: str, vals: np.ndarray, total_px: int) -> dict:
    if vals.size == 0:
        return {f'{name}_n_px': 0, f'{name}_area_pct': 0.0}
    lo, hi = np.percentile(vals, PERCENTILES)
    return {
        f'{name}_n_px': int(vals.size),
        f'{name}_area_pct': round(100.0 * vals.size / max(total_px, 1), 2),
        f'{name}_mean': round(float(vals.mean()), 4),
        f'{name}_median': round(float(np.median(vals)), 4),
        f'{name}_std': round(float(vals.std()), 4),
        f'{name}_p{PERCENTILES[0]}': round(float(lo), 4),
        f'{name}_p{PERCENTILES[1]}': round(float(hi), 4),
    }


def _median_ratio(samples) -> float:
    if len(samples) < 2:
        return 1.0
    (_, a), (_, b) = samples[0], samples[1]
    if a.size == 0 or b.size == 0:
        return 0.0
    denom = float(np.median(b))
    return round(float(np.median(a)) / denom, 4) if denom != 0 else 0.0


def _table(samples, layout: str):
    import pandas as pd
    if layout == 'Long':
        frames = [pd.DataFrame({'zone': name, 'value': vals}) for name, vals in samples]
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=['zone', 'value'])
    return pd.DataFrame({name: pd.Series(vals) for name, vals in samples})


@vision_node(
    type_id='sci_zone_sampler',
    label='Zone Value Sampler',
    category='measure',
    icon='BoxSelect',
    description=(
        "Compares the values of any map between zones. Values = an image (one channel) or a "
        "float map (roughness, NDVI, temperature, depth…). Zones = a mask (inside vs outside) "
        "or a label map (one zone per label, 0 ignored).\n"
        "- Table: a random sample of pixels per zone, the same size for every zone so their "
        "histograms are comparable (0 = all pixels). Wide = one column per zone (Box / Histogram "
        "plots); Long = zone + value columns.\n"
        "- Stats: per zone pixel count, area %, mean, median, std, P5, P95.\n"
        "- Median Ratio: median of zone 1 / median of zone 2.\n"
        "Zone Names: 'inside,outside' by position, or '1=plain,2=knobs' by label value."
    ),
    inputs=[
        {'id': 'values', 'color': 'any', 'label': 'Values'},
        {'id': 'mask', 'color': 'mask', 'label': 'Mask (in / out)'},
        {'id': 'zones', 'color': 'markers', 'label': 'Zones (labels)'},
    ],
    outputs=[
        {'id': 'table', 'color': 'data'},
        {'id': 'stats', 'color': 'dict'},
        {'id': 'ratio', 'color': 'scalar', 'label': 'Median Ratio'},
    ],
    params=[
        {'id': 'zone_names', 'label': 'Zone Names', 'type': 'string', 'default': ''},
        {'id': 'samples_per_zone', 'label': 'Samples per Zone (0 = all)', 'type': 'int',
         'default': DEFAULT_SAMPLES, 'min': 0},
        {'id': 'seed', 'label': 'Seed', 'type': 'int', 'default': 0, 'min': 0},
        {'id': 'layout', 'label': 'Table Layout', 'type': 'enum', 'options': LAYOUTS, 'default': 'Wide'},
        {'id': 'channel', 'label': 'Channel (color images)', 'type': 'enum', 'options': CHANNELS,
         'default': 'Luma'},
    ],
)
class ZoneValueSamplerNode(NodeProcessor):
    def process(self, inputs, params):
        values = inputs.get('values')
        if not isinstance(values, np.ndarray):
            return {}
        channel = _resolve(params.get('channel'), CHANNELS, 'Luma')
        layout = _resolve(params.get('layout'), LAYOUTS, 'Wide')
        n_max = max(0, int(params.get('samples_per_zone', DEFAULT_SAMPLES)))
        rng = np.random.default_rng(int(params.get('seed', 0)))

        vmap = _as_2d(values, channel)
        finite = np.isfinite(vmap)
        zones = _zones(vmap.shape, inputs.get('mask'), inputs.get('zones'), params.get('zone_names', ''))

        stats, all_vals, samples = {}, [], []
        total_px = int(finite.sum())
        for name, sel in zones:
            vals = vmap[sel & finite]
            stats.update(_zone_stats(name, vals, total_px))
            all_vals.append((name, vals))
            take = vals if n_max == 0 or vals.size <= n_max else rng.choice(vals, size=n_max, replace=False)
            samples.append((name, take))

        ratio = _median_ratio(all_vals)
        stats['median_ratio'] = ratio
        return {'table': _table(samples, layout), 'stats': stats, 'ratio': ratio}
