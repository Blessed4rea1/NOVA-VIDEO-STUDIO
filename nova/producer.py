"""Produce one finished video from a job specification."""
from __future__ import annotations

import re
import shutil
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import captions as cap
from . import graphics, music, render, tts
from .config import (FOOTAGE_CATEGORIES, GENERATED_DIR, OUTPUT_DIR, WORK_DIR, ensure_dirs, load_brand,
                     load_settings, pixabay_key, rel)
from .footage import scan_library, select_clips
from .scenes import keywords_for, plan_scenes
from .script_text import parse_script
from .styles import get_style, script_from_topic
from .utils import LOG, slugify, unique_path, write_json

ProgressFn = Callable[[str, float, str], None]

# Output options the render engine supports. Graphics and captions are always laid out on a
# 1080x1920 canvas and scaled, so every resolution here keeps the same composition.
RESOLUTIONS = {
    "1080x1920": {"width": 1080, "height": 1920, "label": "Full HD 1080 x 1920"},
    "720x1280": {"width": 720, "height": 1280, "label": "HD 720 x 1280 (faster, smaller files)"},
}
QUALITY = {
    "high": {"crf": 18, "preset": "veryfast", "label": "High (larger files)"},
    "standard": {"crf": 20, "preset": "veryfast", "label": "Standard"},
    "draft": {"crf": 26, "preset": "ultrafast", "label": "Draft (fast preview)"},
}


def _noop(stage: str, frac: float, msg: str) -> None:
    pass


def _as_list(value) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.replace(";", ",").split(",") if v.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


def resolve_job(job: Dict[str, Any], defaults: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    merged = dict(defaults or {})
    merged.update({k: v for k, v in job.items() if v not in (None, "")})
    style = get_style(merged.get("style") or "luxury_business")
    script = merged.get("script") or ""
    if not script and merged.get("script_file"):
        path = Path(merged["script_file"])
        if not path.is_absolute():
            from .config import ROOT
            path = ROOT / path
        if not path.exists():
            raise FileNotFoundError("Script file not found: %s" % merged["script_file"])
        script = path.read_text(encoding="utf-8")
    topic = (merged.get("topic") or "").strip()
    generated = False
    if not script.strip():
        if not topic:
            raise ValueError("Each video needs a 'script' (or 'script_file') or at least a 'topic'.")
        script = script_from_topic(topic, style, int(merged.get("variant", 0)))
        generated = True
    title = (merged.get("title") or topic or script.split(".")[0])[:90].strip()
    return {
        "title": title,
        "topic": topic or title,
        "script": script,
        "script_generated_from_topic": generated,
        "style": style,
        "voice": merged.get("voice") or style["voice"],
        "rate": merged.get("rate") or style.get("rate", "+0%"),
        "pitch": merged.get("pitch") or style.get("pitch", "+0Hz"),
        "category": merged.get("category") or "",
        "keywords": _as_list(merged.get("keywords")),
        "music": merged.get("music", "auto"),
        "music_volume": float(merged.get("music_volume") or style.get("music_volume", 0.18)),
        "cta": merged.get("cta") or style["end_card"].get("cta", ""),
        "sub": merged.get("cta_sub") or style["end_card"].get("sub", ""),
        "output_name": merged.get("output_name") or "",
        "output_dir": merged.get("output_dir") or "",
        "variant": int(merged.get("variant", 0)),
        "tts_engines": _as_list(merged.get("tts_engines")),
        "auto_download": merged.get("auto_download"),
        "ai_scenes": int(merged.get("ai_scenes") or 0),
        "overwrite": bool(merged.get("overwrite", False)),
        "resolution": str(merged.get("resolution") or ""),
        "quality": str(merged.get("quality") or ""),
        "target_seconds": float(merged.get("target_seconds") or 0),
        "platform": str(merged.get("platform") or ""),
    }


def search_queries(job: Dict[str, Any], brand: Dict[str, Any]) -> List[str]:
    """Stock-footage search phrases for a job.

    The brand name and generic words are removed from the topic first: searching Pixabay
    for "Nova Links Media" returns random clips, while "creators brand deals" returns
    relevant ones. The style's own search terms always follow as a reliable fallback.
    """
    brand_words = set()
    for key in ("name", "website", "handle"):
        brand_words.update(w for w in re.split(r"[^a-z0-9]+", str(brand.get(key, "")).lower()) if w)
    brand_words.update({"media", "ltd", "limited", "com", "www"})
    words = [k for k in job.get("keywords", []) if k.lower() not in brand_words]
    words += [k for k in keywords_for(job.get("topic", ""), 8) if k not in brand_words]
    if not words:  # topic was only the brand name: borrow keywords from the script itself
        words = [k for k in keywords_for(job.get("script", ""), 12) if k not in brand_words]
    seen: List[str] = []
    for w in words:
        if w.lower() not in seen:
            seen.append(w.lower())
    queries = [" ".join(seen[:3])] if seen else []
    queries += [q for q in job["style"].get("search_terms", [])[:3] if q not in queries]
    return queries


def _ensure_footage(job: Dict[str, Any], categories: List[str], needed: int, settings: dict,
                    warnings: List[str], brand: Optional[Dict[str, Any]] = None) -> None:
    library = scan_library()
    relevant = [c for c in library if c["category"] in categories]
    auto = job["auto_download"] if job["auto_download"] is not None else settings["footage"]["auto_download"]
    if len(relevant) >= max(4, min(needed, 8)) or not auto:
        return
    if not pixabay_key():
        warnings.append("Footage library is small and no Pixabay key is set - reusing existing clips.")
        return
    from .pixabay import PixabayError, download_topic

    queries = search_queries(job, brand or {})
    for q in queries:
        try:
            LOG.info("  Footage library thin (%d clips) - downloading for '%s'", len(relevant), q)
            download_topic(q, categories[0], count=int(settings["footage"]["clips_per_download"]) // 2 or 3)
        except PixabayError as exc:
            warnings.append("Pixabay download skipped: %s" % exc)
            break
        relevant = [c for c in scan_library() if c["category"] in categories]
        if len(relevant) >= needed:
            break


def produce(job_in: Dict[str, Any], defaults: Optional[Dict[str, Any]] = None,
            progress: Optional[ProgressFn] = None, out_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Produce one video. Never raises: returns a result dict with status ok/failed."""
    progress = progress or _noop
    started = time.time()
    warnings: List[str] = []
    result: Dict[str, Any] = {"status": "failed", "title": job_in.get("title") or job_in.get("topic", ""),
                              "warnings": warnings}
    work: Optional[Path] = None
    try:
        ensure_dirs()
        settings = load_settings()
        brand = load_brand()
        vcfg = dict(settings["video"])
        job = resolve_job(job_in, defaults)
        if job["resolution"]:
            if job["resolution"] not in RESOLUTIONS:
                raise ValueError("Unsupported resolution '%s'. Choose one of: %s"
                                 % (job["resolution"], ", ".join(RESOLUTIONS)))
            vcfg.update(width=RESOLUTIONS[job["resolution"]]["width"], height=RESOLUTIONS[job["resolution"]]["height"])
        if job["quality"]:
            if job["quality"] not in QUALITY:
                raise ValueError("Unsupported quality '%s'. Choose one of: %s" % (job["quality"], ", ".join(QUALITY)))
            vcfg.update(crf=QUALITY[job["quality"]]["crf"], preset=QUALITY[job["quality"]]["preset"])
        style = job["style"]
        result.update({"title": job["title"], "style": style["id"], "voice": job["voice"]})
        if job["script_generated_from_topic"]:
            warnings.append("No script supplied - used the style's template script for the topic.")

        name = job["output_name"] or slugify(job["title"])
        dest_dir = Path(job["output_dir"]) if job["output_dir"] else (out_dir or OUTPUT_DIR)
        if not dest_dir.is_absolute():
            from .config import ROOT
            dest_dir = ROOT / dest_dir
        dest_dir.mkdir(parents=True, exist_ok=True)
        output = dest_dir / (name + ".mp4")
        if output.exists() and not job["overwrite"]:
            output = unique_path(output)
        stem = output.stem
        work = WORK_DIR / ("%s_%s" % (stem, time.strftime("%Y%m%d_%H%M%S")))
        work.mkdir(parents=True, exist_ok=True)
        LOG.info("[%s] style=%s voice=%s", job["title"], style["id"], job["voice"])

        # 1. narration --------------------------------------------------------
        progress("narration", 0.05, "Generating narration")
        parsed = parse_script(job["script"])
        engines = job["tts_engines"] or settings["tts"]["engines"]
        narration = tts.synthesise(parsed, work / "narration", job["voice"], job["rate"], job["pitch"], engines)
        if not narration.timed:
            warnings.append("Caption timing estimated (%s gave no word timings)." % narration.engine)
        if narration.engine == "test_silent":
            warnings.append("TEST MODE: placeholder audio, no real speech.")
        voice_out = output.with_name(stem + "_voiceover" + narration.audio.suffix)
        shutil.copyfile(str(narration.audio), str(voice_out))

        lead_in, tail_s = float(vcfg["lead_in"]), float(vcfg["tail"])
        content_end = lead_in + narration.duration + tail_s

        # 2. captions ---------------------------------------------------------
        progress("captions", 0.15, "Building captions")
        ccfg = style["captions"]
        phrases = cap.build_phrases(narration.words, int(ccfg["max_words"]), int(ccfg.get("max_chars", 20)),
                                    offset=lead_in)
        srt_path = cap.write_srt(phrases, output.with_suffix(".srt"))
        ass_path = cap.write_ass(phrases, work / "captions.ass", 1080, 1920,
                                 mode=ccfg.get("mode", "karaoke"), uppercase=bool(ccfg.get("uppercase", True)),
                                 font=ccfg.get("font", "Montserrat ExtraBold"),
                                 font_size=int(ccfg.get("font_size", 76)), margin_v=int(ccfg.get("margin_v", 520)),
                                 end_limit=content_end)

        # 3. scenes & footage -------------------------------------------------
        progress("footage", 0.22, "Selecting footage")
        scenes = plan_scenes(narration.words, parsed.sentences, content_end, lead_in,
                             float(style["scene"]["min"]), float(style["scene"]["max"]))
        categories = list(style["categories"])
        if job["category"]:
            if job["category"] not in FOOTAGE_CATEGORIES:
                warnings.append("Unknown category '%s' ignored." % job["category"])
            else:
                categories = [job["category"]] + [c for c in categories if c != job["category"]]
        _ensure_footage(job, categories, len(scenes), settings, warnings, brand)
        library = scan_library()
        topic_kw = keywords_for(job["topic"]) + [k.lower() for k in job["keywords"]]
        T = float(style["transition_duration"])
        select_clips(scenes, library, categories, style.get("keywords", []), topic_kw,
                     seed="%s|%d" % (job["title"], job["variant"]), transition=T)

        # optional AI clip for the opening scene
        ai_used = []
        if job["ai_scenes"] > 0 or settings["ai_video"].get("enabled"):
            ai_used = _maybe_ai_scenes(scenes, job, style, settings, warnings)

        scene_inputs = []
        fallback_used = 0
        for sc in scenes:
            if sc.clip:
                scene_inputs.append(render.SceneInput(sc.duration, Path(sc.clip["path"]), sc.clip["start"],
                                                      sc.clip["loop"]))
            else:
                bg = graphics.branded_background(work / ("bg_%d.png" % sc.index), "%s%d" % (job["title"], sc.index))
                scene_inputs.append(render.SceneInput(sc.duration, bg, is_image=True))
                fallback_used += 1
        if fallback_used:
            warnings.append("%d scene(s) used a branded motion background because no footage was found."
                            % fallback_used)

        # 4. graphics & music -------------------------------------------------
        progress("graphics", 0.3, "Designing title and end cards")
        tcfg = style["title"]
        title_png = graphics.title_card(job["title"], tcfg.get("eyebrow", brand["name"]), work / "title.png",
                                        serif=bool(tcfg.get("serif", True))) if tcfg.get("enabled", True) else None
        end_png = graphics.end_card(brand, job["cta"], job["sub"], work / "endcard.png")
        scrim = graphics.caption_scrim(work / "scrim.png")
        track = music.pick_music(job["music"], style.get("music_mood", ""), job["title"])
        if track is None and str(job["music"]).lower() not in ("none", "off", "false", "no"):
            warnings.append("No background music found in assets/music.")

        # 5. render -----------------------------------------------------------
        plan = render.RenderPlan(
            scenes=scene_inputs, end_card=end_png,
            end_card_seconds=float(style["end_card"].get("seconds", vcfg["end_card_seconds"])),
            title_card=title_png, title_seconds=float(tcfg.get("seconds", vcfg["title_card_seconds"])),
            scrim=scrim, ass_file=ass_path, narration=narration.audio, lead_in=lead_in,
            music=track, music_volume=job["music_volume"], output=output, work_dir=work,
            transitions=list(style["transitions"]), transition_duration=T, motion=style.get("motion", "slow"),
            zoom_every=int(style.get("zoom_every", 3)), grade=style.get("grade", {}),
            width=int(vcfg["width"]), height=int(vcfg["height"]), fps=int(vcfg["fps"]), crf=int(vcfg["crf"]),
            preset=str(vcfg["preset"]), audio_bitrate=str(vcfg["audio_bitrate"]),
            loudness=float(vcfg["loudness_lufs"]),
            narration_gain_db=render.narration_gain(narration.audio, float(vcfg["loudness_lufs"]) - 1.0))
        progress("render", 0.35, "Rendering %d scenes" % len(scene_inputs))
        render.render(plan, lambda f: progress("render", 0.35 + 0.55 * f, "Rendering %d%%" % int(f * 100)))

        # 6. verify & extras --------------------------------------------------
        progress("verify", 0.92, "Checking the finished file")
        report = render.verify_output(output, plan.total_seconds, bool(settings["verify"]["full_decode"]),
                                      plan.width, plan.height)
        if not report["ok"]:
            raise RuntimeError("Output failed checks: %s" % "; ".join(report["problems"]))
        if job["target_seconds"] and report["duration"] > job["target_seconds"] * 1.15:
            warnings.append("Video is %.0fs, longer than the %.0fs target%s. Shorten the script by about %d words."
                            % (report["duration"], job["target_seconds"],
                               (" for " + job["platform"]) if job["platform"] else "",
                               int((report["duration"] - job["target_seconds"]) * 2.5)))
        thumb = render.extract_frame(output, min(1.6, plan.total_seconds / 3), output.with_suffix(".jpg"))

        footage_used = []
        for sc in scenes:
            c = sc.clip or {}
            footage_used.append({"scene": sc.index, "start": round(sc.start, 2), "seconds": round(sc.duration, 2),
                                 "text": sc.text[:80], "file": c.get("file", "branded background"),
                                 "source": c.get("source", "generated"), "page_url": c.get("page_url", ""),
                                 "ai_generated": bool(c.get("ai_generated", False)),
                                 "matched_keywords": c.get("matched", [])})
        meta = {"title": job["title"], "topic": job["topic"], "style": style["id"], "voice": job["voice"],
                "platform": job["platform"], "resolution": "%dx%d" % (plan.width, plan.height),
                "quality": job["quality"] or "settings", "target_seconds": job["target_seconds"],
                "tts_engine": narration.engine, "captions_synced_to_speech": narration.timed,
                "script": parsed.speech, "duration": report["duration"], "music": rel(track) if track else None,
                "footage": footage_used, "ai_clips": ai_used,
                "licence_notes": "Check Pixabay clip pages (page_url) before paid advertising use. "
                                 "Clips marked ai_generated came from the configured AI provider.",
                "verification": report, "warnings": warnings,
                "created": time.strftime("%Y-%m-%d %H:%M:%S")}
        write_json(output.with_suffix(".json"), meta)
        result.update({"status": "ok", "output": str(output), "srt": str(srt_path), "voiceover": str(voice_out),
                       "thumbnail": str(thumb) if thumb else "", "duration": report["duration"],
                       "size_mb": report["size_mb"], "scenes": len(scenes),
                       "resolution": "%dx%d" % (plan.width, plan.height),
                       "music": track.name if track else "none",
                       "captions_synced_to_speech": narration.timed, "tts_engine": narration.engine})
        shutil.rmtree(str(work), ignore_errors=True)
        progress("done", 1.0, "Finished")
    except Exception as exc:
        result["error"] = str(exc)
        LOG.error("  FAILED: %s", exc)
        LOG.debug(traceback.format_exc())
        if work:
            result["work_dir_kept_for_debugging"] = str(work)
            _trim_work_dir(work)
        progress("failed", 1.0, str(exc)[:200])
    result["seconds_taken"] = round(time.time() - started, 1)
    return result


def _trim_work_dir(work: Path) -> None:
    """Keep logs and small files from a failed job, delete anything bulky."""
    for p in work.rglob("*"):
        if p.is_file() and p.stat().st_size > 5_000_000:
            try:
                p.unlink()
            except OSError:
                pass


def _maybe_ai_scenes(scenes, job, style, settings, warnings) -> List[dict]:
    from .ai_providers import AIProviderError, get_provider

    used = []
    try:
        provider = get_provider(settings)
    except AIProviderError as exc:
        warnings.append(str(exc))
        return used
    if provider is None:
        if job["ai_scenes"]:
            warnings.append("AI scenes requested but ai_video is disabled in config/settings.json - stock footage used.")
        return used
    count = min(max(job["ai_scenes"], 1), int(settings["ai_video"].get("max_clips_per_video", 1)), len(scenes))
    for sc in scenes[:count]:
        prompt = ("Cinematic vertical shot, premium luxury aesthetic, navy and gold tones, %s. %s"
                  % (job["topic"], sc.text))[:600]
        try:
            path = provider.generate(prompt, float(settings["ai_video"].get("clip_seconds", 5)), "9:16")
            from .utils import media_duration
            dur = media_duration(path)
            sc.clip = {"file": rel(path), "path": str(path), "start": 0.0, "loop": dur < sc.duration + 0.7,
                       "source": "ai:%s:%s" % (provider.name, provider.model), "ai_generated": True,
                       "page_url": "", "matched": []}
            used.append({"scene": sc.index, "file": rel(path), "provider": provider.name, "model": provider.model})
        except Exception as exc:
            warnings.append("AI clip skipped (%s) - stock footage used instead." % str(exc)[:200])
            break
    return used
