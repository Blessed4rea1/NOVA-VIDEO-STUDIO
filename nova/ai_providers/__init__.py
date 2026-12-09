"""Optional hosted AI video generation providers.

Disabled by default. Nothing is called, and no money can be spent, unless ALL of these are true:
  * config/settings.json -> ai_video.enabled = true
  * config/settings.json -> ai_video.allow_paid_usage = true   (explicit cost acknowledgement)
  * a provider is selected and its API key is in .env
  * a model id is configured for that provider

Generated clips are stored in assets/generated/ai_clips and are always labelled
"ai_generated": true in the video metadata - stock footage is never described as AI.
"""
from __future__ import annotations

from typing import Dict, Optional

from .base import AIVideoProvider, AIProviderError
from .replicate import ReplicateProvider
from .fal import FalProvider

PROVIDERS: Dict[str, type] = {"replicate": ReplicateProvider, "fal": FalProvider}


def get_provider(settings: dict) -> Optional[AIVideoProvider]:
    cfg = settings.get("ai_video", {})
    name = str(cfg.get("provider", "none")).lower()
    if not cfg.get("enabled") or name in ("", "none"):
        return None
    if name not in PROVIDERS:
        raise AIProviderError("Unknown AI video provider '%s' (available: %s)" % (name, ", ".join(PROVIDERS)))
    return PROVIDERS[name](cfg.get(name, {}), allow_paid=bool(cfg.get("allow_paid_usage")))


def provider_status(settings: dict) -> list:
    cfg = settings.get("ai_video", {})
    rows = []
    for name, cls in PROVIDERS.items():
        p = cls(cfg.get(name, {}), allow_paid=bool(cfg.get("allow_paid_usage")))
        rows.append({"provider": name, "key": "set" if p.api_key() else "not set",
                     "model": p.model or "(not configured)", "selected": cfg.get("provider") == name,
                     "enabled": bool(cfg.get("enabled")), "allow_paid_usage": bool(cfg.get("allow_paid_usage")),
                     "notes": p.notes})
    return rows
