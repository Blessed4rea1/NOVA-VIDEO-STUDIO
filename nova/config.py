"""Project paths, brand settings and secret handling.

Secrets (API keys) are only ever read from the environment / .env file.
They are never printed, logged or written into output files.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent

ASSETS = ROOT / "assets"
FOOTAGE_DIR = ASSETS / "footage"
MUSIC_DIR = ASSETS / "music"
IMAGES_DIR = ASSETS / "images"
FONTS_DIR = ASSETS / "fonts"
GENERATED_DIR = ASSETS / "generated"
AI_CLIPS_DIR = GENERATED_DIR / "ai_clips"
VOICES_DIR = ROOT / "voices"
OUTPUT_DIR = ROOT / "output"
WORK_DIR = OUTPUT_DIR / "_work"
TEMPLATES_DIR = ROOT / "templates"
STYLES_DIR = TEMPLATES_DIR / "styles"
CONFIG_DIR = ROOT / "config"
BATCHES_DIR = ROOT / "batches"

FOOTAGE_CATEGORIES = ["business", "technology", "lifestyle", "cinematic", "marketing"]

# Brand colours - the only colours used in graphics and captions.
NAVY = "#0B1730"
GOLD = "#D4AF37"
WHITE = "#FFFFFF"

DEFAULT_BRAND: Dict[str, Any] = {
    "name": "NOVA LINKS",
    "tagline": "Premium influencer marketing",
    "website": "novalinksmedia.com",
    "handle": "",
    "logo": "assets/images/logo.png",
    "colours": {"navy": NAVY, "gold": GOLD, "white": WHITE},
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "video": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "crf": 20,
        "preset": "veryfast",
        "audio_bitrate": "192k",
        "lead_in": 0.35,
        "tail": 0.7,
        "end_card_seconds": 3.0,
        "title_card_seconds": 3.0,
        "loudness_lufs": -14,
    },
    "tts": {
        "engines": ["edge", "sapi"],
        "default_voice": "en-GB-SoniaNeural",
    },
    "footage": {
        "auto_download": True,
        "clips_per_download": 6,
        "max_file_mb": 30,
        "preferred_sizes": ["large", "medium"],
        "min_height": 720,
        # Pixabay clips carrying any of these tags are never downloaded or used:
        # third-party logos/platforms do not belong in branded videos.
        "blocked_tags": ["facebook", "instagram", "youtube", "tiktok", "twitter", "whatsapp", "snapchat",
                         "linkedin", "google", "apple", "iphone", "samsung", "microsoft", "amazon", "netflix",
                         "logo", "logos", "trademark", "makeup", "cosmetics", "halloween", "christmas"],
    },
    "music": {"default_volume": 0.18},
    "verify": {"full_decode": True},
    "ai_video": {
        "enabled": False,
        "provider": "none",
        "allow_paid_usage": False,
        "max_clips_per_video": 1,
        "clip_seconds": 5,
        "replicate": {"model": "", "input": {"prompt": "{prompt}"}},
        "fal": {"model": "", "input": {"prompt": "{prompt}"}},
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise RuntimeError("Could not read %s: %s" % (path, exc))


def load_settings() -> Dict[str, Any]:
    return _deep_merge(DEFAULT_SETTINGS, _load_json(CONFIG_DIR / "settings.json"))


def load_brand() -> Dict[str, Any]:
    return _deep_merge(DEFAULT_BRAND, _load_json(CONFIG_DIR / "brand.json"))


_ENV_LOADED = False


def load_env() -> None:
    """Load .env once (python-dotenv if present, otherwise a tiny parser)."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(env_path, override=False)
        return
    except ImportError:
        pass
    with open(env_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def get_secret(*names: str) -> Optional[str]:
    """Return the first non-empty environment value among names. Never print it."""
    load_env()
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def pixabay_key() -> Optional[str]:
    return get_secret("PIXABAY_API_KEY", "PIXABAY_KEY", "PIXABAY_API")


def mask(value: Optional[str]) -> str:
    """Safe description of a secret for logs: never reveals characters."""
    return "set" if value else "not set"


def ensure_dirs() -> None:
    for d in [OUTPUT_DIR, WORK_DIR, GENERATED_DIR, AI_CLIPS_DIR, VOICES_DIR, MUSIC_DIR, IMAGES_DIR]:
        d.mkdir(parents=True, exist_ok=True)
    for cat in FOOTAGE_CATEGORIES:
        (FOOTAGE_DIR / cat).mkdir(parents=True, exist_ok=True)


def rel(path: Path) -> str:
    """Path relative to the project root, for display."""
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)
