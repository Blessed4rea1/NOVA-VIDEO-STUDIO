from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Optional

from ..config import AI_CLIPS_DIR, get_secret
from ..utils import LOG


class AIProviderError(RuntimeError):
    pass


class AIVideoProvider:
    """Interface for hosted text-to-video services."""

    name = "base"
    env_keys: tuple = ()
    notes = ""

    def __init__(self, cfg: dict, allow_paid: bool = False):
        self.cfg = cfg or {}
        self.model = str(self.cfg.get("model", "")).strip()
        self.allow_paid = allow_paid
        self.input_template = self.cfg.get("input", {"prompt": "{prompt}"})
        self.timeout = float(self.cfg.get("timeout_seconds", 600))

    def api_key(self) -> Optional[str]:
        return get_secret(*self.env_keys)

    def _redact(self, text: str) -> str:
        key = self.api_key()
        return text.replace(key, "***") if key else text

    def check_ready(self) -> None:
        if not self.allow_paid:
            raise AIProviderError("AI video is disabled: set ai_video.allow_paid_usage=true in "
                                  "config/settings.json only after checking the provider's pricing.")
        if not self.api_key():
            raise AIProviderError("%s API key not found in .env (%s)" % (self.name, " or ".join(self.env_keys)))
        if not self.model:
            raise AIProviderError("No model configured for %s in config/settings.json" % self.name)

    def build_input(self, prompt: str, seconds: float, aspect: str) -> dict:
        def fill(v):
            if isinstance(v, str):
                return (v.replace("{prompt}", prompt).replace("{aspect_ratio}", aspect)
                        .replace("{seconds}", str(int(round(seconds)))))
            if isinstance(v, dict):
                return {k: fill(x) for k, x in v.items()}
            if isinstance(v, list):
                return [fill(x) for x in v]
            return v
        data = fill(self.input_template)
        # numeric placeholders written as strings become numbers again
        for k, v in list(data.items()):
            if isinstance(v, str) and v.isdigit():
                data[k] = int(v)
        return data

    def cache_path(self, prompt: str, seconds: float, aspect: str) -> Path:
        h = hashlib.sha1(json.dumps([self.name, self.model, prompt, seconds, aspect]).encode()).hexdigest()[:16]
        return AI_CLIPS_DIR / ("%s_%s.mp4" % (self.name, h))

    def generate(self, prompt: str, seconds: float = 5, aspect: str = "9:16") -> Path:
        """Return a local MP4 path; uses a cache so the same prompt is never paid for twice."""
        out = self.cache_path(prompt, seconds, aspect)
        if out.exists() and out.stat().st_size > 10_000:
            LOG.info("  AI clip cache hit: %s", out.name)
            return out
        self.check_ready()
        AI_CLIPS_DIR.mkdir(parents=True, exist_ok=True)
        LOG.info("  Requesting AI video from %s (%s) - this may use paid credits", self.name, self.model)
        url = self._run(self.build_input(prompt, seconds, aspect))
        self._download(url, out)
        meta = {"provider": self.name, "model": self.model, "prompt": prompt, "ai_generated": True,
                "created": time.strftime("%Y-%m-%d %H:%M:%S"), "source_url_host": url.split("/")[2] if "//" in url else ""}
        out.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return out

    def _run(self, model_input: dict) -> str:  # pragma: no cover - provider specific
        raise NotImplementedError

    def _download(self, url: str, dest: Path) -> None:
        import requests

        tmp = dest.with_suffix(".part")
        with requests.get(url, stream=True, timeout=120) as r:
            if r.status_code != 200:
                raise AIProviderError("Download of generated clip failed (HTTP %d)" % r.status_code)
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 16):
                    fh.write(chunk)
        tmp.replace(dest)
