"""Generic Text / Report Export node for VNStudio.

Writes incoming text, dict, list, or DataFrame to a .txt, .md, or .json file
on Save button press or rising-edge wireable Trigger.
"""
import json
import os
import time

from registry import NodeProcessor, send_notification, vision_node

_NOTIF_ID = 'output_text_export'
_EXTS = ['.txt', '.md', '.json']


def _to_bool(val) -> bool:
    if val is None:
        return False
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val) > 0.5
    return bool(val)


def _format_payload(data, ext: str) -> str:
    if data is None:
        return ''
    if isinstance(data, str):
        return data
    # pandas DataFrame support without hard dependency
    if hasattr(data, 'to_markdown') and ext == '.md':
        try:
            return data.to_markdown(index=False)
        except Exception:
            pass
    if hasattr(data, 'to_json') and ext == '.json':
        try:
            return data.to_json(orient='records', indent=2, force_ascii=False)
        except Exception:
            pass
    if hasattr(data, 'to_csv'):
        try:
            return data.to_csv(index=False)
        except Exception:
            pass
    if isinstance(data, (dict, list)):
        try:
            return json.dumps(data, ensure_ascii=False, indent=2)
        except Exception:
            return str(data)
    return str(data)


@vision_node(
    type_id='output_text_export',
    label='Text Export',
    category='output',
    icon='FileDown',
    description=(
        "Saves text, dict, list, or DataFrame to a .txt, .md, or .json file "
        "on Save button press or rising-edge Trigger."
    ),
    inputs=[
        {'id': 'text',     'color': 'any',    'label': 'Text / Data'},
        {'id': 'trigger',  'color': 'any',    'label': 'Trigger (bool / 0-1)'},
        {'id': 'filename', 'color': 'string', 'label': 'Filename (optional)'},
    ],
    outputs=[
        {'id': 'saved_path', 'color': 'string', 'label': 'Saved Path'},
    ],
    params=[
        {'id': 'save',           'label': 'Save Now',       'type': 'trigger', 'default': 0},
        {'id': 'path',           'label': 'Folder',         'type': 'string',  'default': 'exports'},
        {'id': 'filename',       'label': 'Filename',       'type': 'string',  'default': 'report'},
        {'id': 'format',         'label': 'Format',         'type': 'enum',    'options': ['.txt', '.md', '.json'], 'default': 1},
        {'id': 'auto_timestamp', 'label': 'Auto Timestamp', 'type': 'bool',    'default': True},
        {'id': 'append',         'label': 'Append Mode',    'type': 'bool',    'default': False},
    ],
)
class TextExportNode(NodeProcessor):
    def __init__(self):
        super().__init__()
        self._prev_save = False
        self._prev_trigger = False
        self._last_path = ''

    def _build_path(self, inputs: dict, params: dict) -> str:
        folder = str(params.get('path', 'exports') or 'exports').strip()
        name_override = inputs.get('filename')
        raw_name = str(name_override).strip() if name_override else str(params.get('filename', 'report') or 'report').strip()
        base = os.path.splitext(os.path.basename(raw_name))[0] or 'report'

        fmt_raw = params.get('format', 1)
        if isinstance(fmt_raw, str) and fmt_raw in _EXTS:
            ext = fmt_raw
        else:
            ext = _EXTS[min(max(int(fmt_raw or 0), 0), len(_EXTS) - 1)]

        auto_ts = bool(params.get('auto_timestamp', True))
        append = bool(params.get('append', False))
        ts = f"_{int(time.time())}" if (auto_ts and not append) else ''
        if folder:
            os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, f"{base}{ts}{ext}"), ext

    def process(self, inputs, params):
        save_now = _to_bool(params.get('save', 0))
        save_edge = save_now and not self._prev_save
        self._prev_save = save_now

        trig_now = _to_bool(inputs.get('trigger'))
        trig_edge = trig_now and not self._prev_trigger
        self._prev_trigger = trig_now

        if not (save_edge or trig_edge):
            return {'saved_path': self._last_path}

        data = inputs.get('text')
        if data is None:
            send_notification('Text Export: no input connected', level='warning', notif_id=_NOTIF_ID)
            return {'saved_path': self._last_path}

        out_path, ext = self._build_path(inputs, params)
        content = _format_payload(data, ext)
        append = bool(params.get('append', False))
        mode = 'a' if append else 'w'
        try:
            with open(out_path, mode, encoding='utf-8') as f:
                if append and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                    f.write('\n')
                f.write(content)
            self._last_path = out_path
            send_notification(f"Text Export: saved → {os.path.basename(out_path)}", notif_id=_NOTIF_ID)
        except Exception as e:
            send_notification(f"Text Export error: {e}", level='error', notif_id=_NOTIF_ID)

        return {'saved_path': self._last_path}
