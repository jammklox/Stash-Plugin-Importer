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


def render_game(data, spec, quality):
    img = render.open_image(data)
    return render.encode(render.render_game(img, spec), quality)


def render_original(data, max_side, quality):
    img = render.limit(render.open_image(data), max_side)
    return render.encode(img, quality)


def make_sticker(data, max_side=256):
    """Uploaded sticker -> PNG with alpha, at most max_side."""
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(data))
    img.seek(0)
    img = img.convert("RGBA")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def render_obscured(data, max_side, quality):
    img = render.limit(render.open_image(data), max_side)
    return render.encode(render.obscure(img), quality)
