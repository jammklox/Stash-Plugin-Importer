"""NudeNet v3 detector on onnxruntime + numpy + Pillow (no OpenCV).

Pre/post-processing follows nudenet/nudenet.py (v3, MIT): the image is padded
to a square at the bottom/right, resized to the model resolution, RGB / 255,
CHW. Output is YOLOv8 style (1, 4 + classes, anchors) with centre boxes.
"""

import numpy as np
from PIL import Image

from .presets import LABELS

STORE_FLOOR = 0.2   # keep every box from this score on; presets filter later
NMS_IOU = 0.45


class Detector:
    def __init__(self, model_path, threads=1):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, int(threads))
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(model_path, sess_options=opts,
                                            providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        size = inp.shape[2] if len(inp.shape) == 4 else None
        self.size = size if isinstance(size, int) and size > 0 else (640 if "640" in model_path else 320)

    def detect(self, img):
        """Return (width, height, [[label, score, x, y, w, h], ...]) with coords in 0..1."""
        img = img.convert("RGB")
        width, height = img.size
        side = max(width, height)
        canvas = Image.new("RGB", (side, side))
        canvas.paste(img, (0, 0))
        canvas = canvas.resize((self.size, self.size), Image.BILINEAR)
        blob = np.asarray(canvas, dtype=np.float32) / 255.0
        blob = np.ascontiguousarray(blob.transpose(2, 0, 1)[None])

        out = self.session.run(None, {self.input_name: blob})[0]
        rows = np.squeeze(out, 0).T                      # anchors x (4 + classes)
        scores_all = rows[:, 4:]
        cls = scores_all.argmax(axis=1)
        scores = scores_all[np.arange(len(cls)), cls]
        keep = scores >= STORE_FLOOR
        if not keep.any():
            return width, height, []
        rows, cls, scores = rows[keep], cls[keep], scores[keep]

        scale = side / float(self.size)
        cx, cy, w, h = rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]
        x1 = (cx - w / 2) * scale
        y1 = (cy - h / 2) * scale
        x2 = (cx + w / 2) * scale
        y2 = (cy + h / 2) * scale
        x1, x2 = np.clip(x1, 0, width), np.clip(x2, 0, width)
        y1, y2 = np.clip(y1, 0, height), np.clip(y2, 0, height)

        dets = []
        for i in _nms(x1, y1, x2, y2, scores, NMS_IOU):
            bw, bh = x2[i] - x1[i], y2[i] - y1[i]
            if bw < 1 or bh < 1 or cls[i] >= len(LABELS):
                continue
            dets.append([LABELS[int(cls[i])], round(float(scores[i]), 3),
                         round(float(x1[i]) / width, 4), round(float(y1[i]) / height, 4),
                         round(float(bw) / width, 4), round(float(bh) / height, 4)])
        return width, height, dets


def _nms(x1, y1, x2, y2, scores, iou):
    """Class-agnostic NMS like cv2.dnn.NMSBoxes (as used by NudeNet)."""
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        overlap = inter / np.maximum(areas[i] + areas[rest] - inter, 1e-6)
        order = rest[overlap <= iou]
    return keep
