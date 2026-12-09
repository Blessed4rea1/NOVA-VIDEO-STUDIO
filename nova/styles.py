"""Reusable video style templates (templates/styles/*.json)."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from .config import STYLES_DIR

BASE_STYLE: Dict[str, Any] = {
    "id": "default",
    "name": "Default",
    "description": "",
    "voice": "en-GB-SoniaNeural",
    "rate": "+0%",
    "pitch": "+0Hz",
    "categories": ["business", "cinematic", "marketing", "lifestyle", "technology"],
    "keywords": [],
    "search_terms": [],
    "music_mood": "",
    "music_volume": 0.18,
    "transitions": ["fade"],
    "transition_duration": 0.6,
    "motion": "slow",
    "zoom_every": 3,
    "grade": {"contrast": 1.05, "saturation": 0.95, "brightness": -0.02, "vignette": True},
    "captions": {"mode": "karaoke", "max_words": 3, "max_chars": 20, "uppercase": True,
                 "font": "Montserrat ExtraBold", "font_size": 86, "margin_v": 540},
    "title": {"enabled": True, "eyebrow": "NOVA LINKS", "serif": True, "seconds": 3.0},
    "end_card": {"cta": "Follow NOVA LINKS", "sub": "", "seconds": 3.0},
    "scene": {"min": 2.4, "max": 5.5},
    "topic_script": [
        "{Topic}.",
        "Here is what most people miss about {topic}.",
        "The brands that win treat it as a long-term strategy, not a one-off campaign.",
        "Start small, measure everything, and double down on what works.",
        "Follow for more insights like this.",
    ],
}


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def list_styles() -> List[Dict[str, Any]]:
    styles = []
    for path in sorted(STYLES_DIR.glob("*.json")):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            data.setdefault("id", path.stem)
            styles.append(_merge(BASE_STYLE, data))
        except (OSError, ValueError) as exc:
            print("Warning: style %s could not be read (%s)" % (path.name, exc))
    return styles


def get_style(style_id: str) -> Dict[str, Any]:
    style_id = (style_id or "luxury_business").strip().lower().replace(" ", "_").replace("-", "_")
    for style in list_styles():
        if style["id"] == style_id or style["name"].lower().replace(" ", "_") == style_id:
            return style
    available = ", ".join(s["id"] for s in list_styles()) or "(none found)"
    raise ValueError("Unknown style '%s'. Available: %s" % (style_id, available))


def script_from_topic(topic: str, style: Dict[str, Any], variant: int = 0) -> str:
    """Template-based script when only a topic is supplied (no AI writer involved).

    For best results supply your own script; this gives a clean, on-brand starting point.
    """
    topic = topic.strip().rstrip(".")
    lines = style.get("topic_script") or BASE_STYLE["topic_script"]
    if isinstance(lines[0], list):  # several variants supplied
        lines = lines[variant % len(lines)]
    out = []
    for line in lines:
        out.append(line.replace("{Topic}", topic[:1].upper() + topic[1:]).replace("{topic}", topic.lower()))
    return " ".join(out)
