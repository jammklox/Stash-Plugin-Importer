"""NudeNet labels, default presets and default settings."""

import hashlib
import json

# Order matters: it is the class index order of the NudeNet v3 models.
LABELS = [
    "FEMALE_GENITALIA_COVERED",
    "FACE_FEMALE",
    "BUTTOCKS_EXPOSED",
    "FEMALE_BREAST_EXPOSED",
    "FEMALE_GENITALIA_EXPOSED",
    "MALE_BREAST_EXPOSED",
    "ANUS_EXPOSED",
    "FEET_EXPOSED",
    "BELLY_COVERED",
    "FEET_COVERED",
    "ARMPITS_COVERED",
    "ARMPITS_EXPOSED",
    "FACE_MALE",
    "BELLY_EXPOSED",
    "MALE_GENITALIA_EXPOSED",
    "ANUS_COVERED",
    "FEMALE_BREAST_COVERED",
    "BUTTOCKS_COVERED",
]

EFFECTS = ["none", "blur", "pixelate", "bar"]
SHAPES = ["rect", "ellipse"]
FALLBACKS = ["none", "light", "full"]

EXPLICIT = [
    "FEMALE_GENITALIA_EXPOSED",
    "MALE_GENITALIA_EXPOSED",
    "ANUS_EXPOSED",
    "FEMALE_BREAST_EXPOSED",
    "BUTTOCKS_EXPOSED",
]
COVERED = [
    "FEMALE_GENITALIA_COVERED",
    "FEMALE_BREAST_COVERED",
    "BUTTOCKS_COVERED",
    "ANUS_COVERED",
]


def _rules(labels, **rule):
    return {label: dict(rule) for label in labels}


DEFAULT_PRESETS = {
    "standard": {
        "name": "Standard Blur",
        "shape": "ellipse",
        "fallback": "none",
        "rules": _rules(EXPLICIT, effect="blur", strength=70, padding=0.25, min_score=0.35),
    },
    "strict": {
        "name": "Strict Pixelate",
        "shape": "rect",
        "fallback": "light",
        "rules": dict(
            _rules(EXPLICIT + COVERED, effect="pixelate", strength=80, padding=0.3, min_score=0.25),
            MALE_BREAST_EXPOSED={"effect": "pixelate", "strength": 60, "padding": 0.2, "min_score": 0.4},
        ),
    },
    "bars": {
        "name": "Black Bars",
        "shape": "rect",
        "fallback": "none",
        "rules": _rules(EXPLICIT, effect="bar", strength=100, padding=0.15, min_score=0.35, color="#000000"),
    },
}

DEFAULT_SETTINGS = {
    "active_preset": "standard",
    "preview_uncensored": False,        # animated image previews (hover) uncensored
    "preview_video_uncensored": False,  # scene hover previews / sprites uncensored
    "block_streams": True,              # scene video needs "reveal" click in Beta Safe mode
    "censor_performers": True,
    "censor_galleries": True,
    "censor_groups": True,
    "auto_detect": True,                # poll Stash for new/changed media
    "poll_minutes": 10,
    "workers": 2,                       # CPU worker processes (detection + rendering)
    "pause_from": "",                   # "HH:MM" - no background detection in this window
    "pause_to": "",
    "model": "320n",                    # 320n (fast) or 640m (accurate, slow)
    "full_max_side": 4096,              # full images are rendered at most this large
    "jpeg_quality": 88,
    "cache_max_gb": 10,
}


def clean_preset(data):
    """Validate/normalise a preset coming from the UI."""
    out = {
        "name": str(data.get("name") or "Preset").strip()[:80] or "Preset",
        "shape": data.get("shape") if data.get("shape") in SHAPES else "rect",
        "fallback": data.get("fallback") if data.get("fallback") in FALLBACKS else "none",
        "rules": {},
    }
    for label, rule in (data.get("rules") or {}).items():
        if label not in LABELS or not isinstance(rule, dict):
            continue
        effect = rule.get("effect") if rule.get("effect") in EFFECTS else "none"
        if effect == "none":
            continue
        clean = {
            "effect": effect,
            "strength": max(1, min(100, int(float(rule.get("strength", 70))))),
            "padding": max(0.0, min(1.0, float(rule.get("padding", 0.2)))),
            "min_score": max(0.2, min(0.99, float(rule.get("min_score", 0.35)))),
        }
        if effect == "bar":
            color = str(rule.get("color") or "#000000")
            clean["color"] = color if len(color) == 7 and color.startswith("#") else "#000000"
        out["rules"][label] = clean
    return out


def preset_hash(preset):
    body = json.dumps({k: preset.get(k) for k in ("shape", "fallback", "rules")}, sort_keys=True)
    return hashlib.sha1(body.encode()).hexdigest()[:10]
