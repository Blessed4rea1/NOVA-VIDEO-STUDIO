"""Environment and pipeline checks: python studio.py selftest [--render]."""
from __future__ import annotations

import importlib
import platform
import sys
from pathlib import Path
from typing import List, Tuple

from .config import FONTS_DIR, MUSIC_DIR, OUTPUT_DIR, load_settings, mask, pixabay_key
from .utils import ffmpeg_filters, ffmpeg_version, list_files

REQUIRED_FILTERS = ["xfade", "ass", "sidechaincompress", "loudnorm", "zoompan", "overlay", "amix", "alimiter"]


def run_checks(render_test: bool = False, online_tts: bool = True) -> Tuple[bool, List[str]]:
    lines: List[str] = []
    ok = True

    def check(cond: bool, good: str, bad: str, fatal: bool = True):
        nonlocal ok
        lines.append(("  [OK]   " if cond else ("  [FAIL] " if fatal else "  [WARN] ")) + (good if cond else bad))
        if not cond and fatal:
            ok = False

    lines.append("NOVA VIDEO STUDIO self-test")
    lines.append("  Python %s on %s" % (platform.python_version(), platform.platform()))
    check(sys.version_info >= (3, 9), "Python version supported", "Python 3.9 or newer is required")
    for mod in ["PIL", "requests", "dotenv", "edge_tts"]:
        try:
            importlib.import_module(mod)
            check(True, "package %s installed" % mod, "")
        except ImportError:
            check(False, "", "package %s missing - run: pip install -r requirements.txt" % mod, fatal=(mod != "dotenv"))
    try:
        lines.append("  " + ffmpeg_version())
        filters = ffmpeg_filters()
        for f in REQUIRED_FILTERS:
            check(f in filters, "FFmpeg filter %s available" % f,
                  "FFmpeg filter %s missing - install a full FFmpeg build (e.g. gyan.dev 'full')" % f)
    except RuntimeError as exc:
        check(False, "", str(exc))
    fonts = list_files(FONTS_DIR, [".ttf", ".otf"])
    check(any("Montserrat" in f.name for f in fonts), "caption fonts present (%d files)" % len(fonts),
          "Montserrat fonts missing from assets/fonts - captions will fall back to a system font", fatal=False)
    music = list_files(MUSIC_DIR, [".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"])
    check(bool(music), "%d music track(s) in assets/music" % len(music),
          "no music in assets/music (videos will have narration only)", fatal=False)
    from .footage import library_summary
    counts = library_summary()
    check(sum(counts.values()) > 0, "footage library: %s" % (", ".join("%s %d" % kv for kv in sorted(counts.items()))),
          "no footage yet - run: python studio.py download --topic \"business\" --category business", fatal=False)
    check(bool(pixabay_key()), "Pixabay API key: %s" % mask(pixabay_key()),
          "Pixabay API key: not set (needed only for downloading footage)", fatal=False)
    settings = load_settings()
    ai = settings["ai_video"]
    lines.append("  [INFO] AI video provider: %s (enabled=%s, paid usage allowed=%s)"
                 % (ai.get("provider"), ai.get("enabled"), ai.get("allow_paid_usage")))
    if online_tts:
        from .script_text import parse_script
        from .tts import synthesise
        tmp = OUTPUT_DIR / "_work" / "selftest_tts"
        try:
            nar = synthesise(parse_script("NOVA LINKS self test."), tmp, settings["tts"]["default_voice"],
                             engines=["edge"])
            check(nar.timed, "Edge-TTS British voice works with word timings (%.1fs)" % nar.duration,
                  "Edge-TTS worked but returned no word timings", fatal=False)
        except Exception as exc:
            check(False, "", "Edge-TTS unavailable (%s) - check internet; Windows SAPI fallback will be used"
                  % str(exc)[:120], fatal=False)
    if render_test:
        from .producer import produce
        res = produce({"title": "Self Test", "style": "luxury_business", "music": "auto",
                       "script": "This is a NOVA LINKS self test. Captions, music and transitions are working.",
                       "output_name": "selftest_render", "overwrite": True,
                       "tts_engines": ["edge", "sapi", "test_silent"]}, out_dir=OUTPUT_DIR / "_selftest")
        check(res["status"] == "ok", "test render OK: %s (%.1fs, voice engine: %s)"
              % (res.get("output"), res.get("duration", 0), res.get("tts_engine")),
              "test render failed: %s" % res.get("error"))
        if res.get("tts_engine") == "test_silent":
            check(False, "", "the test render used PLACEHOLDER audio because no voice engine was reachable - "
                  "real videos need Edge-TTS (internet) or Windows SAPI", fatal=False)
    lines.append("RESULT: %s" % ("PASS" if ok else "FAIL"))
    return ok, lines
