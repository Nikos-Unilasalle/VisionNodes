"""Generic Text / Subtitle File Reader node for VNStudio.

Loads .srt, .vtt, .txt, .md, or .json files. Outputs full text, a DataFrame
of lines or timed segments, and (when `time_s` is connected) the active
subtitle/event segment at that timestamp.
"""
from bisect import bisect_right
import json
import os
import re

from registry import NodeProcessor, resolve_resource_path, send_notification, vision_node

_NOTIF_ID = 'input_text_file'
_ENCODINGS = ['utf-8-sig', 'utf-8', 'latin-1', 'cp1252']

try:
    import pandas as pd
    _PD_OK = True
except ImportError:
    pd = None  # type: ignore[assignment]
    _PD_OK = False

_TS_RE = re.compile(
    r'(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})'
)
_HTML_TAG_RE = re.compile(r'<[^>]+>')


def _parse_ts(h, m, s, ms) -> float:
    hours = int(h) if h is not None else 0
    mins = int(m)
    secs = int(s)
    millis = int(ms.ljust(3, '0')[:3])
    return round(hours * 3600.0 + mins * 60.0 + secs + millis / 1000.0, 4)


def _clean_text(text: str, strip_html: bool) -> str:
    if strip_html:
        text = _HTML_TAG_RE.sub('', text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return ' '.join(lines)


def parse_timed_subtitles(raw: str, strip_html: bool = True) -> list[dict]:
    """Parse SRT or WebVTT content into sorted segment dicts."""
    blocks = re.split(r'\r?\n\s*\r?\n', raw.strip())
    segments: list[dict] = []
    auto_id = 1
    for block in blocks:
        lines = [ln.rstrip('\r') for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        head = lines[0].strip()
        if head.startswith('WEBVTT') or head.startswith('NOTE') or head.startswith('STYLE'):
            continue

        ts_idx = -1
        ts_match = None
        for idx, ln in enumerate(lines[:3]):
            m = _TS_RE.search(ln)
            if m:
                ts_idx = idx
                ts_match = m
                break
        if ts_match is None:
            continue

        seg_id = auto_id
        if ts_idx > 0 and lines[0].strip().isdigit():
            seg_id = int(lines[0].strip())

        start_s = _parse_ts(*ts_match.group(1, 2, 3, 4))
        end_s = _parse_ts(*ts_match.group(5, 6, 7, 8))
        body = _clean_text('\n'.join(lines[ts_idx + 1:]), strip_html)
        segments.append({
            'segment_id': seg_id,
            'start_s': start_s,
            'end_s': end_s,
            'duration_s': round(max(0.0, end_s - start_s), 4),
            'text': body,
        })
        auto_id = max(auto_id + 1, seg_id + 1)

    segments.sort(key=lambda s: (s['start_s'], s['segment_id']))
    return segments


def _df_meta(df) -> dict:
    r, c = df.shape
    return {
        'shape': [r, c],
        'columns': [str(col) for col in df.columns],
        'dtypes': {str(col): str(df[col].dtype) for col in df.columns},
        'nulls': {str(col): int(df[col].isna().sum()) for col in df.columns},
        'head': [
            {str(k): (None if (isinstance(v, float) and v != v) else v) for k, v in row.items()}
            for _, row in df.head(8).iterrows()
        ],
    }


@vision_node(
    type_id='input_text_file',
    label='Text / Subtitle File',
    category='input',
    icon='FileText',
    description=(
        "Loads a text or timed-subtitle file (.srt, .vtt, .txt, .md, .json). "
        "Outputs full text, a DataFrame of lines or timed segments, and—when "
        "`time_s` is connected—the active segment at the current timestamp."
    ),
    inputs=[
        {'id': 'time_s', 'color': 'scalar', 'label': 'Time (s) (optional)'},
    ],
    outputs=[
        {'id': 'active_text', 'color': 'string', 'label': 'Active / Full Text'},
        {'id': 'segment_id',  'color': 'scalar', 'label': 'Segment ID'},
        {'id': 'is_active',   'color': 'boolean', 'label': 'Is Active'},
        {'id': 'table',       'color': 'data',   'label': 'Segments DataFrame'},
        {'id': 'full_text',   'color': 'string', 'label': 'Full Text'},
        {'id': 'count',       'color': 'scalar', 'label': 'Segment Count'},
    ],
    params=[
        {
            'id': 'path',
            'label': 'File Path',
            'type': 'file_open',
            'default': '',
            'filters': [{'name': 'Text / Subtitles', 'extensions': ['srt', 'vtt', 'txt', 'md', 'json']}],
        },
        {'id': 'encoding',    'label': 'Encoding',         'type': 'enum',  'options': _ENCODINGS, 'default': 0},
        {'id': 'time_offset', 'label': 'Time Offset (s)',  'type': 'float', 'default': 0.0, 'min': -3600.0, 'max': 3600.0, 'step': 0.1},
        {'id': 'strip_html',  'label': 'Strip HTML Tags',  'type': 'bool',  'default': True},
        {'id': 'reload',      'label': 'Reload',           'type': 'trigger', 'default': 0},
    ],
    resizable=True,
)
class TextFileInputNode(NodeProcessor):
    def __init__(self):
        super().__init__()
        self._cache_key = None
        self._segments: list[dict] = []
        self._starts: list[float] = []
        self._full_text: str = ''
        self._df = None
        self._warned_path: str = ''

    def _empty(self) -> dict:
        empty_df = pd.DataFrame() if _PD_OK else None
        return {
            'active_text': '',
            'segment_id': -1,
            'is_active': False,
            'table': empty_df,
            'full_text': '',
            'count': 0.0,
        }

    def _resolve_path(self, raw_path: str) -> str:
        p = os.path.expanduser(raw_path.strip())
        if os.path.isfile(p):
            return p
        return resolve_resource_path(p)

    def _load(self, path: str, encoding: str, strip_html: bool) -> bool:
        full_path = self._resolve_path(path)
        if not os.path.isfile(full_path):
            if self._warned_path != path:
                self._warned_path = path
                send_notification(f'Text / Subtitle file not found: {path}', level='warning', notif_id=_NOTIF_ID)
            return False

        self._warned_path = ''
        with open(full_path, 'r', encoding=encoding, errors='replace') as f:
            raw = f.read()

        ext = os.path.splitext(full_path)[1].lower()
        segments: list[dict] = []
        df = None

        if ext in ('.srt', '.vtt') or _TS_RE.search(raw[:4096]):
            segments = parse_timed_subtitles(raw, strip_html=strip_html)
            self._full_text = '\n'.join(
                f"[{s['start_s']:.2f}s - {s['end_s']:.2f}s] {s['text']}" for s in segments
            )
            if _PD_OK:
                df = pd.DataFrame(segments, columns=['segment_id', 'start_s', 'end_s', 'duration_s', 'text'])
        elif ext == '.json':
            self._full_text = raw
            if _PD_OK:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, list):
                        df = pd.DataFrame(parsed)
                    elif isinstance(parsed, dict):
                        df = pd.DataFrame([parsed])
                except Exception:
                    df = pd.DataFrame([{'line_num': 1, 'text': raw}])
        else:
            self._full_text = raw
            if _PD_OK:
                lines = [{'line_num': i + 1, 'text': ln} for i, ln in enumerate(raw.splitlines())]
                df = pd.DataFrame(lines, columns=['line_num', 'text'])

        self._segments = segments
        self._starts = [s['start_s'] for s in segments]
        self._df = df
        count = len(segments) if segments else (len(df) if df is not None else len(raw.splitlines()))
        send_notification(f'Loaded {os.path.basename(full_path)} ({count} entries)', notif_id=_NOTIF_ID)
        return True

    def _lookup_segment(self, t: float) -> dict | None:
        if not self._segments:
            return None
        idx = bisect_right(self._starts, t) - 1
        # Scan backward slightly in case of overlapping cues
        for k in range(max(0, idx), max(-1, idx - 5), -1):
            seg = self._segments[k]
            if seg['start_s'] <= t <= seg['end_s']:
                return seg
        return None

    def process(self, inputs, params):
        raw_path = str(params.get('path', '') or '').strip()
        if not raw_path:
            return self._empty()

        enc_val = params.get('encoding', 0)
        if isinstance(enc_val, str) and enc_val in _ENCODINGS:
            encoding = enc_val
        else:
            enc_idx = int(enc_val or 0)
            encoding = _ENCODINGS[min(max(enc_idx, 0), len(_ENCODINGS) - 1)]

        strip_html = bool(params.get('strip_html', True))
        reload_trig = bool(int(params.get('reload', 0) or 0))
        mtime = None
        resolved = self._resolve_path(raw_path)
        if os.path.isfile(resolved):
            try:
                mtime = os.path.getmtime(resolved)
            except OSError:
                mtime = None

        key = (raw_path, encoding, strip_html, mtime)
        if key != self._cache_key or reload_trig:
            if not self._load(raw_path, encoding, strip_html):
                return self._empty()
            self._cache_key = key

        time_in = inputs.get('time_s')
        if time_in is not None and self._segments:
            t = float(time_in) + float(params.get('time_offset', 0.0) or 0.0)
            seg = self._lookup_segment(t)
            if seg is not None:
                active_text = seg['text']
                segment_id = int(seg['segment_id'])
                is_active = True
            else:
                active_text = ''
                segment_id = -1
                is_active = False
        else:
            active_text = self._full_text
            segment_id = 0
            is_active = bool(self._full_text)

        count = float(len(self._segments) if self._segments else (len(self._df) if self._df is not None else 0))
        out = {
            'active_text': active_text,
            'segment_id': segment_id,
            'is_active': is_active,
            'table': self._df,
            'full_text': self._full_text,
            'count': count,
        }
        if _PD_OK and isinstance(self._df, pd.DataFrame):
            out['df_meta'] = _df_meta(self._df)
        return out
