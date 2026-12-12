"""Pillow renderer: applies a preset to an image using stored detections.

All sizes are relative to the box / image, so a thumbnail and the full image
look the same.
"""

import io
import math
import random

from PIL import Image, ImageDraw, ImageFilter, ImageOps

Image.MAX_IMAGE_PIXELS = 300_000_000


def open_image(data):
    img = Image.open(io.BytesIO(data))
    try:
        img.seek(0)
    except EOFError:
        pass
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        background = Image.new("RGB", img.size, (0, 0, 0))
        rgba = img.convert("RGBA")
        background.paste(rgba, mask=rgba.split()[-1])
        img = background
    return img.convert("RGB")


def limit(img, max_side):
    if max_side and max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


def encode(img, quality=88):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=int(quality), optimize=False, progressive=True)
    return buf.getvalue()


def _pixelate(region, strength):
    blocks = max(3, round(34 - 0.31 * strength))      # blocks along the long side
    w, h = region.size
    if w >= h:
        bw, bh = blocks, max(1, round(blocks * h / w))
    else:
        bw, bh = max(1, round(blocks * w / h)), blocks
    small = region.resize((bw, bh), Image.BOX)
    return small.resize((w, h), Image.NEAREST)


def _blur(region, strength):
    radius = max(2.0, (strength / 100.0) * 0.18 * max(region.size))
    # blur twice at half radius: stronger smoothing, no visible block edges
    return region.filter(ImageFilter.GaussianBlur(radius / 2)).filter(ImageFilter.GaussianBlur(radius / 2))


def _effect(region, rule):
    effect = rule.get("effect")
    strength = rule.get("strength", 70)
    if effect == "pixelate":
        return _pixelate(region, strength)
    if effect == "bar":
        return Image.new("RGB", region.size, rule.get("color") or "#000000")
    return _blur(region, strength)


def _mask(size, shape):
    w, h = size
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    if shape == "ellipse":
        draw.ellipse((0, 0, w - 1, h - 1), fill=255)
        feather = max(1, round(min(w, h) * 0.06))
        mask = mask.filter(ImageFilter.GaussianBlur(feather))
    else:
        draw.rectangle((0, 0, w - 1, h - 1), fill=255)
    return mask


def censor(img, dets, preset):
    """Return (image, applied_count). dets: [[label, score, x, y, w, h], ...] normalised."""
    rules = preset.get("rules") or {}
    shape = preset.get("shape") or "rect"
    width, height = img.size
    img = img.copy()
    applied = 0
    # big boxes first so small, more specific boxes end up on top
    for label, score, x, y, w, h in sorted(dets or [], key=lambda d: -(d[4] * d[5])):
        rule = rules.get(label)
        if not rule or rule.get("effect", "none") == "none" or score < rule.get("min_score", 0.35):
            continue
        pad = rule.get("padding", 0.2)
        x0 = max(0, int((x - w * pad / 2) * width))
        y0 = max(0, int((y - h * pad / 2) * height))
        x1 = min(width, int(round((x + w + w * pad / 2) * width)))
        y1 = min(height, int(round((y + h + h * pad / 2) * height)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        region = img.crop((x0, y0, x1, y1))
        img.paste(_effect(region, rule), (x0, y0), _mask(region.size, shape))
        applied += 1
    if not applied:
        fallback = preset.get("fallback") or "none"
        if fallback == "light":
            img = img.filter(ImageFilter.GaussianBlur(max(2, max(img.size) * 0.012)))
        elif fallback == "full":
            img = obscure(img)
    return img, applied


def obscure(img):
    """Unrecognisable version of the whole image (placeholder / blocked previews)."""
    pixelated = _pixelate(img, 100)
    return pixelated.filter(ImageFilter.GaussianBlur(max(2, max(img.size) * 0.02)))


# ------------------------------------------------------------------ Body Quiz
GAME_SHAPES = ["tight", "rect", "rounded", "ellipse", "circle", "soft", "heart", "star", "keyhole"]
GAME_BG = (11, 11, 11)


def _heart(w, h):
    pts = []
    for i in range(120):
        t = math.pi * 2 * i / 120
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append(((x + 17) / 34 * w, (13.5 - y) / 30 * h))
    return pts


def _star(w, h, points=5):
    pts = []
    for i in range(points * 2):
        r = 0.5 if i % 2 == 0 else 0.22
        a = math.pi * i / points - math.pi / 2
        pts.append(((0.5 + r * math.cos(a)) * w, (0.53 + r * math.sin(a)) * h))
    return pts


def shape_mask(size, shape, feather=30):
    """L-mode mask of a cutout shape filling `size`."""
    w, h = size
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    if shape in ("rect", "tight"):
        d.rectangle((0, 0, w - 1, h - 1), fill=255)
        return mask
    if shape == "rounded":
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=max(2, int(min(w, h) * 0.18)), fill=255)
    elif shape in ("ellipse", "circle"):
        d.ellipse((0, 0, w - 1, h - 1), fill=255)
    elif shape == "soft":
        inset = int(min(w, h) * 0.08)
        d.ellipse((inset, inset, w - 1 - inset, h - 1 - inset), fill=255)
        radius = max(1.0, min(w, h) * (0.04 + 0.16 * max(0, min(100, feather)) / 100.0))
        return mask.filter(ImageFilter.GaussianBlur(radius))
    elif shape == "heart":
        d.polygon(_heart(w, h), fill=255)
    elif shape == "star":
        d.polygon(_star(w, h), fill=255)
    elif shape == "keyhole":
        r = min(w, h * 0.55) / 2
        cx = w / 2
        d.ellipse((cx - r, 0, cx + r, 2 * r), fill=255)
        d.polygon([(cx - r * 0.45, r), (cx + r * 0.45, r), (cx + r * 0.9, h - 1), (cx - r * 0.9, h - 1)], fill=255)
    else:
        d.rectangle((0, 0, w - 1, h - 1), fill=255)
    return mask.filter(ImageFilter.GaussianBlur(max(1, min(w, h) * 0.01)))


def _region(box, W, H, context, shape, rng=None):
    """Pixel region around a normalised box, enlarged by `context` percent (100 = double size)."""
    x, y, bw, bh = box[0] * W, box[1] * H, box[2] * W, box[3] * H
    if shape == "tight":
        context = 0
    cx, cy = x + bw / 2, y + bh / 2
    if rng is not None:
        context = max(0, context * rng.uniform(0.85, 1.15))
        cx += bw * rng.uniform(-0.08, 0.08)
        cy += bh * rng.uniform(-0.08, 0.08)
    rw = bw * (1 + context / 100.0)
    rh = bh * (1 + context / 100.0)
    if shape in ("circle", "heart", "star"):
        rw = rh = max(rw, rh)
    elif shape == "keyhole":
        rw, rh = max(rw, rh * 0.75), max(rh, rw * 1.3)
    x0, y0 = max(0, int(cx - rw / 2)), max(0, int(cy - rh / 2))
    x1, y1 = min(W, int(round(cx + rw / 2))), min(H, int(round(cy + rh / 2)))
    return x0, y0, max(x0 + 2, x1), max(y0 + 2, y1)


def _cutout(img, region, shape, feather):
    crop = img.crop(region)
    if shape in ("rect", "tight"):
        return crop
    out = Image.new("RGB", crop.size, GAME_BG)
    out.paste(crop, (0, 0), shape_mask(crop.size, shape, feather))
    return out


def _fit(img, min_side=360, max_side=1400, max_up=2.0):
    w, h = img.size
    scale = 1.0
    if min(w, h) < min_side:
        scale = min(max_up, min_side / float(min(w, h)))
    if max(w, h) * scale > max_side:
        scale = max_side / float(max(w, h))
    if abs(scale - 1.0) > 0.01:
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    return img


def _pick_boxes(boxes, multi, W, H):
    """'union' -> one box around all, 'largest' -> the biggest, 'composite' -> all, 'auto' -> decide."""
    from .quiz_index import union_box, use_union

    if len(boxes) < 2:
        return boxes, False
    if multi == "largest":
        return [max(boxes, key=lambda b: b[2] * b[3])], False
    if multi == "union" or (multi == "auto" and use_union(boxes, W, H)):
        return [union_box(boxes)], False
    return boxes, True


def render_part(img, boxes, opts):
    """Only the body part, cut out with the chosen shape and some context around it."""
    W, H = img.size
    rng = random.Random(opts.get("seed")) if opts.get("jitter") else None
    context = float(opts.get("context", 40))
    shape = opts.get("shape", "rect")
    feather = opts.get("feather", 30)
    chosen, composite = _pick_boxes(boxes, opts.get("multi", "auto"), W, H)
    pieces = [_cutout(img, _region(b, W, H, context, shape, rng), shape, feather) for b in chosen]
    if composite and len(pieces) > 1:
        height = min(900, max(p.size[1] for p in pieces))
        scaled = [p.resize((max(1, int(p.size[0] * height / p.size[1])), height), Image.LANCZOS) for p in pieces]
        gap = 10
        out = Image.new("RGB", (sum(p.size[0] for p in scaled) + gap * (len(scaled) - 1), height), GAME_BG)
        x = 0
        for p in scaled:
            out.paste(p, (x, 0))
            x += p.size[0] + gap
    else:
        out = pieces[0]
    if opts.get("mirror"):
        out = ImageOps.mirror(out)
    return _fit(out)


def render_spotlight(img, boxes, opts, faces=()):
    """The whole picture censored except the body part (a window in the chosen shape).
    Faces are always hidden, they would give the answer away."""
    img = limit(img, 1600)
    W, H = img.size
    rng = random.Random(opts.get("seed")) if opts.get("jitter") else None
    effect = opts.get("full_effect", "blur")
    strength = max(1, min(100, int(opts.get("full_strength", 80))))
    if effect == "black":
        base = Image.new("RGB", img.size, GAME_BG)
    elif effect == "pixelate":
        blocks = max(4, int(round(60 - 0.5 * strength)))
        small = img.resize((blocks, max(1, int(blocks * H / W))), Image.BOX)
        base = small.resize(img.size, Image.NEAREST)
    else:
        radius = max(3, max(W, H) * (0.01 + 0.05 * strength / 100.0))
        base = img.filter(ImageFilter.GaussianBlur(radius / 2)).filter(ImageFilter.GaussianBlur(radius / 2))
    shape = opts.get("shape", "rect")
    context = float(opts.get("context", 40))
    feather = opts.get("feather", 30)
    for b in boxes:
        region = _region(b, W, H, context, shape, rng)
        crop = img.crop(region)
        base.paste(crop, region[:2], shape_mask(crop.size, shape, feather))
    for f in faces:
        fx0, fy0 = int(f[0] * W), int(f[1] * H)
        fx1, fy1 = int((f[0] + f[2]) * W), int((f[1] + f[3]) * H)
        pad = int(0.15 * max(fx1 - fx0, fy1 - fy0))
        region = (max(0, fx0 - pad), max(0, fy0 - pad), min(W, fx1 + pad), min(H, fy1 + pad))
        if region[2] - region[0] < 2 or region[3] - region[1] < 2:
            continue
        crop = obscure(img.crop(region)) if effect != "black" else Image.new("RGB", (region[2] - region[0],
                                                                                    region[3] - region[1]), GAME_BG)
        base.paste(crop, region[:2], _mask(crop.size, "ellipse"))
    if opts.get("mirror"):
        base = ImageOps.mirror(base)
    return base


def render_game(img, spec):
    """Entry point for the game: spec = {view, boxes, faces, opts}."""
    opts = dict(spec.get("opts") or {})
    if spec.get("zoom"):
        opts["context"] = float(opts.get("context", 0)) + 45 * int(spec["zoom"])
    if spec.get("view") == "full":
        return render_spotlight(img, spec["boxes"], opts, spec.get("faces") or ())
    return render_part(img, spec["boxes"], opts)
