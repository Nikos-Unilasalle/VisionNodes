import cv2
import numpy as np
import base64
import os
from registry import vision_node, NodeProcessor, resolve_resource_path, send_notification

def _load_image_robust(path):
    """Load any image file to uint8 BGR. Tries cv2 then PIL fallback."""
    img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    try:
        from PIL import Image as _PILImage
        _PIL_AVAILABLE = True
    except ImportError:
        _PIL_AVAILABLE = False
        
    if img is None and _PIL_AVAILABLE:
        try:
            pil = _PILImage.open(path)
            img = np.array(pil)
        except Exception:
            return None
    if img is None: return None
    if img.dtype != np.uint8:
        flat = img[:, :, 0] if img.ndim == 3 else img
        lo, hi = float(np.nanmin(flat)), float(np.nanmax(flat))
        span = hi - lo if hi != lo else 1.0
        img = np.clip((img.astype(np.float32) - lo) / span, 0.0, 1.0)
        img = (img * 255).astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 1:
        img = cv2.cvtColor(img[:, :, 0], cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return img

@vision_node(
    type_id="input_webcam",
    label="Webcam",
    category='input',
    icon="Camera",
    description="Captures live video feed from your system camera.",
    inputs=[],
    outputs=[
        {"id": "main", "color": "image"},
        {"id": "width", "color": "scalar"},
        {"id": "height", "color": "scalar"},
        {"id": "fps", "color": "scalar"}
    ],
    params=[
        {"id": "device_index", "label": "Device Index", "type": "int", "default": 0},
        {"id": "width", "label": "Width", "type": "int", "default": 0},
        {"id": "height", "label": "Height", "type": "int", "default": 0},
        {"id": "fps", "label": "FPS", "type": "int", "default": 0}
    ]
)
class WebcamInput(NodeProcessor):
    def __init__(self, engine=None):
        self.engine = engine
        self._applied = {}

    def process(self, inputs, params):
        idx = int(params.get('device_index', 0))
        if self.engine and self.engine.current_cap_index != idx:
            self.engine.switch_camera(idx)
            self._applied = {}
        cap = self.engine.cap if self.engine else None
        if cap:
            for prop, key in ((cv2.CAP_PROP_FRAME_WIDTH, 'width'), (cv2.CAP_PROP_FRAME_HEIGHT, 'height'), (cv2.CAP_PROP_FPS, 'fps')):
                val = int(params.get(key, 0))
                if val > 0 and self._applied.get(key) != val:
                    cap.set(prop, val)
                    self._applied[key] = val
            aw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            ah = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            af = cap.get(cv2.CAP_PROP_FPS)
            return {"main": inputs.get('raw_frame'), "width": aw, "height": ah, "fps": round(af, 1)}
        return {"main": None, "width": 0, "height": 0, "fps": 0}

@vision_node(
    type_id="input_image",
    label="Image File",
    category='input',
    icon="Image",
    description="Loads a static image from your local drive.",
    inputs=[],
    outputs=[
        {"id": "main", "color": "image"},
        {"id": "width", "color": "scalar"},
        {"id": "height", "color": "scalar"}
    ],
    params=[{"id": "path", "label": "File Path", "type": "string", "default": "samples/car.jpg"}]
)
class ImageInput(NodeProcessor):
    def __init__(self, engine=None):
        self.last_path = ""
        self.cached_img = None
        self._warned_missing = ""
    def process(self, inputs, params):
        path = params.get('path', '')
        if not path: return {"main": None}
        full_path = resolve_resource_path(path)
        if full_path != self.last_path:
            img = _load_image_robust(full_path)
            if img is not None:
                self.cached_img = img
                self.last_path = full_path
                self._warned_missing = ""
            elif not os.path.exists(full_path) and self._warned_missing != path:
                self._warned_missing = path
                send_notification(f"Image not found: {path}", level="warning", notif_id="input_image_missing")
        if self.cached_img is not None:
             h, w = self.cached_img.shape[:2]
             out = {"main": self.cached_img, "width": w, "height": h}
             try:
                sc = 120 / h
                preview_img = cv2.resize(self.cached_img, (int(w * sc), 120))
                _, buf = cv2.imencode('.jpg', preview_img, [cv2.IMWRITE_JPEG_QUALITY, 50])
                out["preview"] = base64.b64encode(buf).decode('utf-8')
             except Exception: pass
             return out
        return {"main": None}

@vision_node(
    type_id="input_movie",
    label="Movie File",
    category='input',
    icon="Film",
    description="Plays a video file with playback and scrubbing controls.",
    inputs=[],
    outputs=[
        {"id": "main", "color": "image"},
        {"id": "frame", "color": "scalar"},
        {"id": "total_frames", "color": "scalar"},
        {"id": "fps", "color": "scalar"},
        {"id": "time_s", "color": "scalar"},
        {"id": "ended", "color": "boolean"},
    ],
    params=[
        {"id": "path", "label": "File Path", "type": "string", "default": "samples/face.mp4"},
        {"id": "playing", "label": "Playing", "type": "bool", "default": False},
        {"id": "loop", "label": "Loop", "type": "bool", "default": False},
        # Plage de lecture. end_frame = 0 signifie « jusqu'a la fin » : sans cette
        # convention, la valeur par defaut d'un parametre entier interdirait de lire
        # le fichier entier tant qu'on n'a pas ouvert l'inspecteur.
        {"id": "start_frame", "label": "Start Frame", "type": "int", "default": 0},
        {"id": "end_frame", "label": "End Frame (0 = fin)", "type": "int", "default": 0},
        {"id": "scrub_index", "label": "Frame", "type": "int", "default": 0}
    ]
)
class MovieInput(NodeProcessor):
    def __init__(self, engine=None):
        self.last_path = ""
        self.cap = None
        self.total_frames = 0
        self.fps = 0.0
        self._finished = False
        self._warned_missing = ""

    def _empty_out(self):
        return {
            "main": None,
            "frame": 0,
            "total_frames": 0,
            "fps": 0.0,
            "time_s": 0.0,
            "ended": False,
        }

    def process(self, inputs, params):
        path = params.get('path', '')
        if not path:
            return self._empty_out()
        full_path = resolve_resource_path(path)
        if full_path != self.last_path:
            if self.cap:
                self.cap.release()
            self.cap = cv2.VideoCapture(full_path)
            if self.cap.isOpened():
                self.last_path = full_path
                self.total_frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
                raw_fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 0.0)
                self.fps = raw_fps if (raw_fps > 0.0 and np.isfinite(raw_fps)) else 0.0
                self._finished = False
                self._warned_missing = ""
            elif not os.path.exists(full_path) and self._warned_missing != path:
                self._warned_missing = path
                send_notification(f"Movie not found: {path}", level="warning", notif_id="input_movie_missing")
        if not self.cap or not self.cap.isOpened():
            return self._empty_out()
        playing = params.get('playing', False)
        command = None

        # Plage utile, ramenee dans les bornes du fichier.
        debut = max(0, min(int(params.get('start_frame', 0)), max(0, self.total_frames - 1)))
        fin_param = int(params.get('end_frame', 0))
        fin = (self.total_frames - 1) if fin_param <= 0 else min(fin_param, self.total_frames - 1)
        if fin < debut:
            fin = self.total_frames - 1

        if playing:
            # Avant de lire : si la tete est AVANT la plage — au demarrage, ou parce
            # que l'utilisateur vient de deplacer Start — on la ramene au debut.
            # Surtout ne pas traiter de la meme facon le depassement de la fin : ce
            # cas doit tomber dans la logique de fin ci-dessous, sinon la lecture
            # reboucle en silence et l'option Loop ne sert plus a rien.
            pos = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
            if pos < debut:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, debut)
                pos = debut
            if pos > fin:
                ret, frame = False, None
            else:
                ret, frame = self.cap.read()
                if ret:
                    self._finished = False
            if not ret:
                # Fin du fichier. Reboucler sans le dire est dangereux pour tout ce qui
                # accumule en aval — un Collect ou un Plotter Pro repartirait pour un
                # second passage et melangerait les deux dans ses statistiques, sans
                # qu'aucun signal ne l'indique. Par defaut on s'arrete donc sur la
                # derniere image, en decochant Playing.
                if bool(int(params.get('loop', 0))):
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, debut)
                    ret, frame = self.cap.read()
                    self._finished = False
                else:
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, fin)
                    ret, frame = self.cap.read()
                    self._finished = True
                    command = {"type": "set_param", "node_id": "__self__",
                               "params": {"playing": False, "scrub_index": fin}}
        else:
            cible = max(debut, min(int(params.get('scrub_index', 0)), fin))
            if cible < fin:
                self._finished = False
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, cible)
            ret, frame = self.cap.read()
        cur = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
        frame_idx = max(0, cur - 1)
        if self.fps > 0.0:
            time_s = round(frame_idx / self.fps, 4)
            duration = round(self.total_frames / self.fps, 2)
        else:
            pos_msec = float(self.cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
            time_s = round(pos_msec / 1000.0, 4) if (pos_msec > 0.0 and np.isfinite(pos_msec)) else 0.0
            duration = 0.0
        out = {
            "main": frame if ret else None,
            "frame": cur,
            "total_frames": self.total_frames,
            "fps": round(self.fps, 3),
            "time_s": time_s,
            "ended": bool(self._finished),
            "duration": duration,
        }
        if command:
            out["_command"] = command
        return out

@vision_node(
    type_id="input_solid_color",
    label="Solid Color",
    category='input',
    icon="Palette",
    description="Generates an image of a custom solid color.",
    inputs=[],
    outputs=[{"id": "main", "color": "image"}],
    params=[
        {"id": "color", "label": "Color", "type": "color", "default": "#ff0000"},
        {"id": "width", "label": "Width", "type": "int", "default": 640},
        {"id": "height", "label": "Height", "type": "int", "default": 480}
    ]
)
class SolidColorNode(NodeProcessor):
    def process(self, inputs, params):
        hex_color = str(params.get('color', '#ff0000')).lstrip('#')
        try:
            r = int(hex_color[0:2], 16)
            g = int(hex_color[2:4], 16)
            b = int(hex_color[4:6], 16)
        except (ValueError, IndexError):
            r, g, b = 255, 0, 0
        w, h = int(params.get('width', 640)), int(params.get('height', 480))
        img = np.full((h, w, 3), (b, g, r), dtype=np.uint8)
        return {"main": img}
