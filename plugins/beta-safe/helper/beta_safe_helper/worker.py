"""Functions executed in the CPU worker processes (ProcessPoolExecutor)."""

import os

from . import render

_detectors = {}


def init_worker(nice):
    try:
        os.nice(int(nice))
    except (OSError, AttributeError):
        pass


def _detector(model_path):
    det = _detectors.get(model_path)
    if det is None:
        from .detector import Detector

        _detectors.clear()
        det = _detectors[model_path] = Detector(model_path, threads=1)
    return det


def detect(model_path, data):
    img = render.open_image(data)
    return _detector(model_path).detect(img)


def render_censored(data, dets, preset, max_side, quality):
    img = render.limit(render.open_image(data), max_side)
    img, _ = render.censor(img, dets, preset)
    return render.encode(img, quality)


def detect_and_render(model_path, data, preset, max_side, quality):
    img = render.open_image(data)
    width, height, dets = _detector(model_path).detect(img)
    out, _ = render.censor(render.limit(img, max_side), dets, preset)
    return width, height, dets, render.encode(out, quality)


def render_obscured(data, max_side, quality):
    img = render.limit(render.open_image(data), max_side)
    return render.encode(render.obscure(img), quality)
