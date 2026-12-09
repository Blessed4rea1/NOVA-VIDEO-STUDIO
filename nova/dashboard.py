"""Lightweight local dashboard (standard library only).

python studio.py dashboard  ->  http://127.0.0.1:8765
Listens on 127.0.0.1 only, so it is not reachable from other computers.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlparse

from .config import (BATCHES_DIR, FOOTAGE_CATEGORIES, MUSIC_DIR, OUTPUT_DIR, ROOT, load_brand, load_settings,
                     pixabay_key)
from .utils import LOG, list_files, slugify

WEB_DIR = Path(__file__).resolve().parent / "web"
PREVIEW_DIR = OUTPUT_DIR / "_previews"
JOBS: Dict[str, Dict[str, Any]] = {}
JOB_QUEUE: "queue.Queue[str]" = queue.Queue()
LOCK = threading.Lock()
REQUESTS: Dict[str, str] = {}      # request_id -> job id (duplicate-submission protection)

MUSIC_EXTS = [".mp3", ".wav", ".m4a", ".ogg"]
MAX_SCRIPT_CHARS = 20000
VOICE_PREVIEW_TEXT = "Welcome to NOVA LINKS, where influence meets opportunity."

# Platform presets. The engine renders 9:16 vertical video for all of them; a preset chooses
# resolution, quality and a target length, and tags the file name and the video report.
PLATFORMS: Dict[str, Dict[str, Any]] = {
    "tiktok": {"label": "TikTok", "resolution": "1080x1920", "quality": "standard", "target_seconds": 30,
               "note": "9:16 full screen. Put the hook in the first two seconds."},
    "reels": {"label": "Instagram Reels", "resolution": "1080x1920", "quality": "standard", "target_seconds": 30,
              "note": "9:16. Captions sit above the bottom area that Instagram covers with its buttons."},
    "shorts": {"label": "YouTube Shorts", "resolution": "1080x1920", "quality": "standard", "target_seconds": 45,
               "note": "9:16 vertical. A strong first line keeps viewers from swiping."},
    "linkedin": {"label": "LinkedIn", "resolution": "1080x1920", "quality": "high", "target_seconds": 45,
                 "note": "Vertical 9:16 video is supported in the LinkedIn feed. Most people watch muted, "
                         "so burned-in captions carry the message."},
}
DURATION_PRESETS = [15, 30, 45, 60, 90]


class ValidationError(ValueError):
    pass


def _new_job(kind: str, label: str, payload: dict, fingerprint: str = "") -> dict:
    job = {"id": uuid.uuid4().hex[:10], "kind": kind, "label": label, "payload": payload, "state": "queued",
           "progress": 0.0, "message": "Waiting", "current": "", "results": [], "created": time.time(),
           "cancel": False, "summary": None, "stage": "queued", "fingerprint": fingerprint,
           "index": 0, "total": len(payload.get("videos", [])) or 1}
    with LOCK:
        JOBS[job["id"]] = job
    JOB_QUEUE.put(job["id"])
    return job


def _worker() -> None:
    from .batch import load_batch, run_batch
    from .pixabay import download_topic

    while True:
        job_id = JOB_QUEUE.get()
        job = JOBS.get(job_id)
        if not job or job["cancel"]:
            continue
        job["state"] = "running"
        p = job["payload"]
        try:
            if job["kind"] == "download":
                job["message"] = "Downloading footage"
                rep = download_topic(p["topic"], p.get("category", "business"), int(p.get("count", 6)))
                job["summary"] = rep
                job["message"] = "Downloaded %d clip(s)" % len(rep["downloaded"])
            else:
                if job["kind"] == "batch":
                    path = (BATCHES_DIR / Path(p["file"]).name)
                    name, defaults, videos = load_batch(path)
                else:
                    name, defaults, videos = p.get("title") or p.get("topic") or "dashboard", {}, p["videos"]

                def prog(i, n, label, frac, msg, stage="", _job=job):
                    _job["progress"] = (i + frac) / n
                    _job["current"] = "%d/%d  %s" % (i + 1, n, label)
                    _job["message"] = msg
                    _job["stage"] = stage
                    _job["index"], _job["total"] = i + 1, n

                prog.wants_stage = True  # type: ignore[attr-defined]

                summary = run_batch(videos, defaults, name, prog, stop_flag=lambda: job["cancel"])
                job["summary"] = {k: summary[k] for k in ("folder", "succeeded", "failed", "requested")}
                job["results"] = [{"title": r.get("title"), "status": r.get("status"), "error": r.get("error", ""),
                                   "output": _media_url(r.get("output")), "warnings": r.get("warnings", []),
                                   "thumb": _media_url(r.get("thumbnail")), "srt": _media_url(r.get("srt")),
                                   "voiceover": _media_url(r.get("voiceover")),
                                   "duration": r.get("duration"), "resolution": r.get("resolution", ""),
                                   "size_mb": r.get("size_mb"), "seconds_taken": r.get("seconds_taken"),
                                   "name": Path(r["output"]).name if r.get("output") else ""}
                                  for r in summary["videos"]]
                job["message"] = "%d ok, %d failed" % (summary["succeeded"], summary["failed"])
            job["state"] = "cancelled" if job["cancel"] else "done"
            job["progress"] = 1.0
        except Exception as exc:
            job["state"] = "failed"
            job["message"] = str(exc)[:300]
            LOG.exception("Dashboard job failed")


def _media_url(path) -> str:
    if not path:
        return ""
    try:
        return "/media/" + Path(path).resolve().relative_to(OUTPUT_DIR.resolve()).as_posix()
    except ValueError:
        return ""


def _style_card(s: dict) -> dict:
    return {"id": s["id"], "name": s["name"], "description": s["description"], "voice": s["voice"],
            "rate": s.get("rate", "+0%"), "pitch": s.get("pitch", "+0Hz"), "categories": s["categories"],
            "transitions": s["transitions"], "motion": s.get("motion", "slow"),
            "caption_mode": s["captions"].get("mode", "karaoke"), "uppercase": s["captions"].get("uppercase", True),
            "music_mood": s.get("music_mood", ""), "music_volume": s.get("music_volume", 0.18),
            "grade": s.get("grade", {}), "eyebrow": s["title"].get("eyebrow", ""), "serif": s["title"].get("serif", True),
            "cta": s["end_card"].get("cta", ""), "cta_sub": s["end_card"].get("sub", ""),
            "end_seconds": s["end_card"].get("seconds", 3.0),
            "template": _first_template(s.get("topic_script")),
            "preview": "/api/preview/style/%s.jpg" % s["id"]}


def _first_template(topic_script) -> str:
    if not topic_script:
        return ""
    first = topic_script[0] if isinstance(topic_script[0], list) else topic_script
    return " ".join(str(x) for x in first)


def _voice_card(voice_id: str, text: str) -> dict:
    name, _, desc = text.partition(" - ")
    return {"id": voice_id, "name": name.strip(), "description": desc.strip() or text, "label": text}


def _ai_available(settings: dict) -> bool:
    ai = settings["ai_video"]
    return bool(ai.get("enabled")) and ai.get("provider", "none") not in ("", "none") and bool(ai.get("allow_paid_usage"))


def _info() -> dict:
    from .footage import library_summary
    from .producer import QUALITY, RESOLUTIONS
    from .styles import list_styles
    from .tts import BRITISH_VOICES

    settings = load_settings()
    brand = load_brand()
    logo = ROOT / str(brand.get("logo", ""))
    return {
        "styles": [_style_card(s) for s in list_styles()],
        "voices": [_voice_card(k, v) for k, v in BRITISH_VOICES.items()],
        "library": library_summary(),
        "categories": FOOTAGE_CATEGORIES,
        "music": [p.relative_to(MUSIC_DIR).as_posix() for p in list_files(MUSIC_DIR, MUSIC_EXTS)],
        "platforms": PLATFORMS,
        "durations": DURATION_PRESETS,
        "resolutions": {k: v["label"] for k, v in RESOLUTIONS.items()},
        "qualities": {k: v["label"] for k, v in QUALITY.items()},
        "default_resolution": "%dx%d" % (settings["video"]["width"], settings["video"]["height"]),
        "brand": {"name": brand.get("name", ""), "tagline": brand.get("tagline", ""),
                  "website": brand.get("website", ""), "handle": brand.get("handle", ""),
                  "logo": brand.get("logo", ""), "logo_found": logo.is_file()},
        "ai_available": _ai_available(settings),
        "max_script_chars": MAX_SCRIPT_CHARS,
        "batches": sorted(p.name for p in BATCHES_DIR.glob("*") if p.suffix.lower() in (".json", ".csv")),
        "pixabay_key": bool(pixabay_key()),
        "ai_video": {k: settings["ai_video"].get(k) for k in ("enabled", "provider", "allow_paid_usage")},
        "output_dir": str(OUTPUT_DIR),
    }


def _outputs(limit: int = 60) -> list:
    vids = [p for p in OUTPUT_DIR.rglob("*.mp4") if "_work" not in p.parts]
    vids.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in vids[:limit]:
        out.append({"name": p.name, "folder": p.parent.relative_to(OUTPUT_DIR).as_posix() if p.parent != OUTPUT_DIR else "",
                    "url": _media_url(p), "size_mb": round(p.stat().st_size / 1e6, 1),
                    "thumb": _media_url(p.with_suffix(".jpg")) if p.with_suffix(".jpg").exists() else "",
                    "srt": _media_url(p.with_suffix(".srt")) if p.with_suffix(".srt").exists() else "",
                    "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))})
    return out


def _signed(value: Any, unit: str, low: int, high: int, field: str) -> str:
    """Turn 5 / "+5" / "+5%" into "+5%" (or Hz) and check the range."""
    text = str(value if value not in (None, "") else 0).strip().replace(unit, "")
    try:
        number = int(float(text))
    except ValueError:
        raise ValidationError("%s must be a number." % field)
    if not low <= number <= high:
        raise ValidationError("%s must be between %d and %d." % (field, low, high))
    return "%+d%s" % (number, unit)


def build_production(data: Dict[str, Any]):
    """Validate a production request from the dashboard.

    Returns (batch_name, list_of_video_jobs, fingerprint). Raises ValidationError with a message
    that can be shown to the user as-is.
    """
    from .producer import QUALITY, RESOLUTIONS
    from .styles import get_style, list_styles
    from .tts import BRITISH_VOICES

    def text(key: str, limit: int) -> str:
        value = str(data.get(key) or "").strip()
        if len(value) > limit:
            raise ValidationError("%s is too long (max %d characters)." % (key.replace("_", " ").capitalize(), limit))
        return value

    script, topic, title = text("script", MAX_SCRIPT_CHARS), text("topic", 200), text("title", 90)
    if not script and not topic:
        raise ValidationError("Add a script, or at least a topic so the style's template script can be used.")
    style_id = text("style", 60) or "luxury_business"
    if style_id not in {s["id"] for s in list_styles()}:
        raise ValidationError("Unknown style '%s'." % style_id)
    style = get_style(style_id)
    voice = text("voice", 80)
    if voice and voice not in BRITISH_VOICES and voice != style["voice"]:
        raise ValidationError("Unknown voice '%s'." % voice)
    music = text("music", 200) or "auto"
    tracks = [p.relative_to(MUSIC_DIR).as_posix() for p in list_files(MUSIC_DIR, MUSIC_EXTS)]
    if music not in ("auto", "none") and music not in tracks:
        raise ValidationError("Music track '%s' not found in assets/music." % music)
    category = text("category", 40)
    if category and category not in FOOTAGE_CATEGORIES:
        raise ValidationError("Unknown footage category '%s'." % category)
    platform = text("platform", 20)
    if platform and platform not in PLATFORMS:
        raise ValidationError("Unknown platform '%s'." % platform)
    resolution = text("resolution", 20)
    if resolution and resolution not in RESOLUTIONS:
        raise ValidationError("Unsupported resolution '%s'." % resolution)
    quality = text("quality", 20)
    if quality and quality not in QUALITY:
        raise ValidationError("Unsupported quality '%s'." % quality)
    try:
        count = int(data.get("count") or 1)
        target = float(data.get("target_seconds") or 0)
        volume = data.get("music_volume")
        volume = None if volume in (None, "") else float(volume)
    except (TypeError, ValueError):
        raise ValidationError("Number of videos, duration and music volume must be numbers.")
    if not 1 <= count <= 30:
        raise ValidationError("Number of videos must be between 1 and 30.")
    if target and not 5 <= target <= 600:
        raise ValidationError("Target duration must be between 5 and 600 seconds.")
    if volume is not None and not 0 <= volume <= 0.6:
        raise ValidationError("Music volume must be between 0 and 0.6.")
    auto_download = data.get("auto_download")
    if auto_download not in (None, ""):
        auto_download = bool(auto_download)
        if auto_download and not pixabay_key():
            raise ValidationError("Automatic footage download needs PIXABAY_API_KEY in .env.")
    else:
        auto_download = None
    ai_scenes = int(data.get("ai_scenes") or 0)
    if ai_scenes and not _ai_available(load_settings()):
        raise ValidationError("AI video scenes are not available: enable a provider and paid usage in "
                              "config/settings.json first.")

    if not title:
        title = topic or re.split(r"[.!?]", script.replace("*", ""))[0][:60].strip() or "NOVA LINKS video"
    output_name = slugify(text("output_name", 80), 60) if text("output_name", 80) else ""
    if not output_name and platform:
        output_name = "%s_%s" % (slugify(title, 50), platform)
    job: Dict[str, Any] = {
        "title": title, "topic": topic, "script": script, "style": style_id, "voice": voice,
        "rate": _signed(data.get("rate"), "%", -30, 30, "Speaking speed") if data.get("rate") not in (None, "") else "",
        "pitch": _signed(data.get("pitch"), "Hz", -20, 20, "Pitch") if data.get("pitch") not in (None, "") else "",
        "music": music, "music_volume": volume, "category": category, "keywords": text("keywords", 200),
        "cta": text("cta", 40), "cta_sub": text("cta_sub", 60), "platform": platform,
        "resolution": resolution, "quality": quality, "target_seconds": target,
        "auto_download": auto_download, "ai_scenes": ai_scenes,
    }
    job = {k: v for k, v in job.items() if v not in (None, "")}
    videos = []
    for i in range(count):
        v = dict(job, variant=i)
        if output_name:
            v["output_name"] = output_name if count == 1 else "%s_v%d" % (output_name, i + 1)
        videos.append(v)
    campaign = text("campaign", 60) or title
    fingerprint = hashlib.sha1(json.dumps([campaign, videos], sort_keys=True).encode("utf-8")).hexdigest()
    return campaign, videos, fingerprint


def _cached(name: str) -> Path:
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    return PREVIEW_DIR / name


def _to_jpeg(png: Path, out: Path, size=(360, 640), background: Optional[Path] = None) -> Path:
    from PIL import Image

    top = Image.open(str(png)).convert("RGBA")
    if background is not None:
        base = Image.open(str(background)).convert("RGBA")
        base = base.crop(((base.width - 1080) // 2, (base.height - 1920) // 2,
                          (base.width + 1080) // 2, (base.height + 1920) // 2))
        top = Image.alpha_composite(base, top.resize(base.size))
    top.convert("RGB").resize(size, Image.LANCZOS).save(str(out), "JPEG", quality=86)
    return out


def _grade(image: Path, grade: dict) -> None:
    """Apply the style's colour grade (contrast, saturation, brightness, vignette) to a preview."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

    img = Image.open(str(image)).convert("RGB")
    img = ImageEnhance.Contrast(img).enhance(float(grade.get("contrast", 1.05)))
    img = ImageEnhance.Color(img).enhance(float(grade.get("saturation", 0.95)))
    img = ImageEnhance.Brightness(img).enhance(1.0 + float(grade.get("brightness", -0.02)) * 2)
    if grade.get("vignette", True):
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).ellipse([-img.width * 0.25, -img.height * 0.15, img.width * 1.25, img.height * 1.15],
                                     fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(120))
        img = Image.composite(img, Image.new("RGB", img.size, (0, 0, 0)), mask)
    img.save(str(image))


def _caption_sample(card: Path, ccfg: dict) -> None:
    """Draw a sample caption the way the style shows it: karaoke = spoken word gold, emphasis = only
    *emphasised* words gold. Same font, colours and position as the burned-in captions."""
    from PIL import Image, ImageDraw

    from . import graphics

    img = Image.open(str(card)).convert("RGBA")
    d = ImageDraw.Draw(img)
    words = [("Brands", True), ("need", False), ("trust", True)]
    if ccfg.get("mode", "karaoke") != "karaoke":
        words[0] = ("Brands", False)
    upper = bool(ccfg.get("uppercase", True))
    words = [(w.upper() if upper else w, gold) for w, gold in words]
    size = int(ccfg.get("font_size", 84))
    while True:  # the real captions wrap; the sample shrinks to stay inside the frame
        fnt = graphics.font("sans_bold", size)
        space = d.textlength(" ", font=fnt)
        total = sum(d.textlength(w, font=fnt) for w, _ in words) + space * (len(words) - 1)
        if total <= 1080 - 140 or size <= 40:
            break
        size -= 4
    x, y = (1080 - total) / 2, 1920 - int(ccfg.get("margin_v", 540)) - fnt.size
    for w, gold in words:
        colour = graphics.GOLD_RGB if gold else graphics.WHITE_RGB
        d.text((x, y), w, font=fnt, fill=colour + (255,), stroke_width=6, stroke_fill=graphics.NAVY_RGB + (255,))
        x += d.textlength(w, font=fnt) + space
    img.save(str(card))


def style_preview(style_id: str) -> Path:
    """A real title card from the engine's graphics code, on the branded background."""
    from . import graphics
    from .styles import get_style, list_styles

    if style_id not in {s["id"] for s in list_styles()}:
        raise ValidationError("unknown style")
    style = get_style(style_id)
    out = _cached("style_%s.jpg" % style_id)
    if out.exists():
        return out
    brand = load_brand()
    work = _cached("tmp_%s" % uuid.uuid4().hex[:6])
    work.mkdir()
    try:
        bg = graphics.branded_background(work / "bg.png", style_id)
        _grade(bg, style.get("grade", {}))
        card = graphics.title_card(style["name"], style["title"].get("eyebrow", brand["name"]), work / "t.png",
                                   serif=bool(style["title"].get("serif", True)), centre_y=640)
        _caption_sample(card, style["captions"])
        _to_jpeg(card, out, background=bg)
    finally:
        import shutil
        shutil.rmtree(str(work), ignore_errors=True)
    return out


def endcard_preview(cta: str, sub: str) -> Path:
    from . import graphics

    cta, sub = cta.strip()[:40], sub.strip()[:60]
    key = hashlib.sha1(("%s|%s|%s" % (cta, sub, json.dumps(load_brand(), sort_keys=True))).encode()).hexdigest()[:12]
    out = _cached("end_%s.jpg" % key)
    if not out.exists():
        png = _cached("end_%s.png" % key)
        graphics.end_card(load_brand(), cta, sub, png)
        _to_jpeg(png, out)
        png.unlink()
        olds = sorted(PREVIEW_DIR.glob("end_*.jpg"), key=lambda p: p.stat().st_mtime)
        for old in olds[:-40]:
            old.unlink()
    return out


def voice_preview(data: Dict[str, Any]) -> dict:
    """Synthesise a short sample with Edge-TTS (needs internet). Cached per voice/speed/pitch."""
    from . import tts

    voice = str(data.get("voice") or "")
    if voice not in tts.BRITISH_VOICES:
        raise ValidationError("Unknown voice.")
    rate = _signed(data.get("rate"), "%", -30, 30, "Speaking speed")
    pitch = _signed(data.get("pitch"), "Hz", -20, 20, "Pitch")
    key = hashlib.sha1(("%s|%s|%s" % (voice, rate, pitch)).encode()).hexdigest()[:12]
    out = _cached("voice_%s.mp3" % key)
    if not out.exists():
        tmp = _cached("voice_%s.part.mp3" % key)
        try:
            tts._edge(VOICE_PREVIEW_TEXT, voice, rate, pitch, tmp)
        except Exception as exc:
            if tmp.exists():
                tmp.unlink()
            raise ValidationError("Voice preview needs an internet connection to Microsoft's voice service (%s)."
                                  % str(exc)[:120])
        tmp.replace(out)
    return {"url": _media_url(out), "text": VOICE_PREVIEW_TEXT}


class Handler(BaseHTTPRequestHandler):
    server_version = "NovaStudio/2"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 2_000_000:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._file(WEB_DIR / "index.html")
        if path.startswith("/fonts/"):
            from .config import FONTS_DIR
            target = (FONTS_DIR / unquote(path[len("/fonts/"):])).resolve()
            if FONTS_DIR.resolve() not in target.parents or target.suffix.lower() != ".ttf" or not target.is_file():
                return self._json({"error": "not found"}, 404)
            return self._file(target)
        if path.startswith("/static/"):
            target = (WEB_DIR / unquote(path[len("/static/"):])).resolve()
            if WEB_DIR.resolve() not in target.parents or not target.is_file():
                return self._json({"error": "not found"}, 404)
            return self._file(target)
        if path == "/api/info":
            return self._json(_info())
        if path == "/api/jobs":
            with LOCK:
                jobs = sorted(JOBS.values(), key=lambda j: j["created"], reverse=True)[:30]
                return self._json([{k: v for k, v in j.items() if k not in ("payload", "fingerprint")} for j in jobs])
        if path == "/api/outputs":
            return self._json(_outputs())
        if path.startswith("/api/preview/style/") and path.endswith(".jpg"):
            try:
                return self._file(style_preview(path[len("/api/preview/style/"):-4]))
            except ValidationError as exc:
                return self._json({"error": str(exc)}, 404)
        if path == "/api/preview/endcard.jpg":
            from urllib.parse import parse_qs
            q = parse_qs(urlparse(self.path).query)
            return self._file(endcard_preview(q.get("cta", [""])[0], q.get("sub", [""])[0]))
        if path.startswith("/music/"):
            target = (MUSIC_DIR / unquote(path[len("/music/"):])).resolve()
            if MUSIC_DIR.resolve() not in target.parents or not target.is_file() \
                    or target.suffix.lower() not in MUSIC_EXTS:
                return self._json({"error": "not found"}, 404)
            return self._file(target)
        if path.startswith("/media/"):
            target = (OUTPUT_DIR / unquote(path[len("/media/"):])).resolve()
            if OUTPUT_DIR.resolve() not in target.parents or not target.is_file():
                return self._json({"error": "not found"}, 404)
            return self._file(target)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self._body()
            if path == "/api/produce":
                try:
                    name, videos, fingerprint = build_production(data)
                except ValidationError as exc:
                    return self._json({"error": str(exc)}, 400)
                request_id = str(data.get("request_id") or "")[:64]
                with LOCK:
                    existing = REQUESTS.get(request_id) if request_id else None
                    if not existing:
                        existing = next((j["id"] for j in JOBS.values() if j.get("fingerprint") == fingerprint
                                         and j["state"] in ("queued", "running")), None)
                if existing:
                    return self._json({"id": existing, "duplicate": True})
                label = "%s x%d" % (videos[0]["title"], len(videos)) if len(videos) > 1 else videos[0]["title"]
                job = _new_job("produce", label, {"title": name, "videos": videos}, fingerprint)
                if request_id:
                    with LOCK:
                        REQUESTS[request_id] = job["id"]
                return self._json({"id": job["id"]})
            if path == "/api/voice_preview":
                return self._json(voice_preview(data))
            if path == "/api/batch":
                name = Path(str(data.get("file", ""))).name
                if not (BATCHES_DIR / name).exists():
                    return self._json({"error": "batch file not found"}, 400)
                job = _new_job("batch", name, {"file": name})
                return self._json({"id": job["id"]})
            if path == "/api/download":
                if not data.get("topic"):
                    return self._json({"error": "Enter a search topic."}, 400)
                job = _new_job("download", "Footage: %s" % data["topic"], data)
                return self._json({"id": job["id"]})
            if path == "/api/cancel":
                job = JOBS.get(str(data.get("id")))
                if job:
                    job["cancel"] = True
                    job["message"] = "Cancelling after the current video"
                return self._json({"ok": bool(job)})
            if path == "/api/open":
                folder = (OUTPUT_DIR / str(data.get("folder", ""))).resolve()
                if folder != OUTPUT_DIR.resolve() and OUTPUT_DIR.resolve() not in folder.parents:
                    return self._json({"error": "invalid folder"}, 400)
                if sys.platform == "win32":
                    os.startfile(str(folder))  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(folder)])
                return self._json({"ok": True, "folder": str(folder)})
        except Exception as exc:
            return self._json({"error": str(exc)[:300]}, 400)
        return self._json({"error": "not found"}, 404)

    def _file(self, path: Path):
        if not path.exists():
            return self._json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else max(0, size - int(b))
            end = int(b) if (a and b) else size - 1
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = fh.read(min(1 << 16, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def serve(port: int = 8765, open_browser: bool = True) -> None:
    threading.Thread(target=_worker, daemon=True).start()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d" % port
    print("NOVA VIDEO STUDIO dashboard running at %s  (press Ctrl+C to stop)" % url)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        httpd.server_close()
