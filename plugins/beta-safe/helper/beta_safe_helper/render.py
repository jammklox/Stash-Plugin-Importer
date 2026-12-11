"""Pillow renderer: applies a preset to an image using stored detections.

All sizes are relative to the box / image, so a thumbnail and the full image
look the same.
"""

import io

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
