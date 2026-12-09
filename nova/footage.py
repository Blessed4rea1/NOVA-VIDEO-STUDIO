"""Local footage library: indexing and automatic clip selection.

Every video under assets/footage/<category>/ is usable. Clips downloaded by the
Pixabay downloader also carry tags, source page and licence notes in
assets/footage/library.json, which makes matching to the narration much better.
"""
from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Dict, List, Optional

from .config import FOOTAGE_DIR, ROOT, load_settings
from .scenes import Scene
from .utils import LOG, list_files, probe, read_json, write_json

VIDEO_EXTS = [".mp4", ".mov", ".m4v", ".webm", ".mkv"]
MANIFEST = FOOTAGE_DIR / "library.json"
PROBE_CACHE = FOOTAGE_DIR / ".probe_cache.json"


def _rel(p: Path) -> str:
    return p.resolve().relative_to(ROOT.resolve()).as_posix()


def load_manifest() -> Dict[str, dict]:
    data = read_json(MANIFEST, {"clips": {}})
    return data.get("clips", {})


def save_manifest(clips: Dict[str, dict]) -> None:
    write_json(MANIFEST, {"version": 1, "clips": clips})


def blocked_tags() -> set:
    return {t.lower() for t in load_settings()["footage"].get("blocked_tags", [])}


def has_blocked_tag(tags, blocked: Optional[set] = None) -> bool:
    """True if any tag (or any word inside a multi-word tag) is on the blocked list."""
    blocked = blocked if blocked is not None else blocked_tags()
    words = set()
    for t in tags:
        t = str(t).lower()
        words.add(t)
        words.update(re.split(r"[^a-z0-9]+", t))
    return bool(words & blocked)


def exclude_clip(name: str, reason: str = "excluded by user") -> List[str]:
    """Mark every library clip whose file name contains `name` as excluded. Returns matched files."""
    clips = load_manifest()
    matched = []
    for path in list_files(FOOTAGE_DIR, VIDEO_EXTS):
        if name.lower() not in path.name.lower():
            continue
        rel = _rel(path)
        entry = next((c for c in clips.values() if c.get("file") == rel), None)
        if entry is None:
            entry = clips.setdefault("local:%s" % rel, {"file": rel, "source": "local", "tags": []})
        entry["excluded"] = reason
        matched.append(rel)
    if matched:
        save_manifest(clips)
    return matched


def scan_library() -> List[dict]:
    """Return every usable clip with duration, size and tags (probe results cached).

    Clips marked as excluded in library.json, or carrying a blocked tag, are left out.
    """
    cache = read_json(PROBE_CACHE, {})
    manifest = load_manifest()
    by_file = {c.get("file"): c for c in manifest.values()}
    blocked = blocked_tags()
    clips = []
    changed = False
    for path in list_files(FOOTAGE_DIR, VIDEO_EXTS):
        rel = _rel(path)
        stat = path.stat()
        key = "%s|%d|%d" % (rel, stat.st_size, int(stat.st_mtime))
        info = cache.get(key)
        if info is None:
            try:
                data = probe(path)
                v = next(s for s in data["streams"] if s.get("codec_type") == "video")
                info = {"duration": float(data["format"].get("duration") or v.get("duration") or 0),
                        "width": int(v.get("width", 0)), "height": int(v.get("height", 0))}
            except Exception as exc:
                LOG.warning("  Skipping unreadable footage %s (%s)", path.name, str(exc)[:120])
                info = {"duration": 0, "width": 0, "height": 0, "bad": True}
            cache[key] = info
            changed = True
        if info.get("bad") or info["duration"] < 1.0:
            continue
        meta = by_file.get(rel, {})
        if meta.get("excluded") or has_blocked_tag(meta.get("tags", []), blocked):
            continue
        category = path.relative_to(FOOTAGE_DIR).parts[0] if len(path.relative_to(FOOTAGE_DIR).parts) > 1 else "uncategorised"
        name_tags = [t for t in re.split(r"[^a-z]+", path.stem.lower()) if len(t) >= 3 and not t.isdigit()]
        tags = set(t.lower() for t in meta.get("tags", [])) | set(name_tags) | {category}
        for t in list(tags):
            tags.update(t.split())
        clips.append({
            "file": rel, "path": str(path), "category": category, "tags": sorted(tags),
            "duration": info["duration"], "width": info["width"], "height": info["height"],
            "source": meta.get("source", "local"), "page_url": meta.get("page_url", ""),
            "author": meta.get("user", ""), "licence": meta.get("licence", ""),
            "ai_generated": bool(meta.get("ai_generated", False)),
        })
    if changed:
        write_json(PROBE_CACHE, cache)
    return clips


def _stem(word: str) -> str:
    for suf in ("ing", "ers", "er", "es", "s", "ed"):
        if len(word) > len(suf) + 3 and word.endswith(suf):
            return word[: -len(suf)]
    return word


def select_clips(scenes: List[Scene], library: List[dict], categories: List[str],
                 style_keywords: List[str], topic_keywords: List[str], seed: str,
                 transition: float) -> List[Scene]:
    """Assign one clip per scene. Prefers relevant tags, the style's categories, unused clips."""
    rng = random.Random(seed)
    usage: Dict[str, int] = {}
    last_file: Optional[str] = None
    for scene in scenes:
        need = scene.duration + transition
        wanted = [_stem(k) for k in scene.keywords + topic_keywords + style_keywords]
        best, best_score = None, -1e9
        for clip in library:
            tag_stems = set(_stem(t) for t in clip["tags"])
            score = 0.0
            score += 3.0 * sum(1 for k in scene.keywords if _stem(k) in tag_stems)
            score += 1.5 * sum(1 for k in topic_keywords if _stem(k) in tag_stems)
            score += 0.7 * sum(1 for k in style_keywords if _stem(k) in tag_stems)
            if clip["category"] in categories:
                score += 2.5 - 0.4 * categories.index(clip["category"])
            score -= 6.0 * usage.get(clip["file"], 0)
            if clip["file"] == last_file:
                score -= 50
            if clip["duration"] >= need:
                score += 1.0
            if clip["height"] >= 1080 or clip["width"] >= 1920:
                score += 0.3
            score += rng.random() * 1.2  # variety between videos
            if score > best_score:
                best, best_score = clip, score
        if best is None:
            scene.clip = {}
            continue
        usage[best["file"]] = usage.get(best["file"], 0) + 1
        last_file = best["file"]
        # automatic trimming: skip the first moments (often static) and pick a random window
        dur = best["duration"]
        if dur > need + 1.2:
            start = rng.uniform(min(0.6, dur - need), dur - need - 0.3)
        else:
            start = 0.0
        scene.clip = dict(best, start=round(max(0.0, start), 2), loop=dur < need + 0.05,
                          matched=[k for k in wanted if k in set(_stem(t) for t in best["tags"])][:5])
    return scenes


def library_summary() -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for clip in scan_library():
        counts[clip["category"]] = counts.get(clip["category"], 0) + 1
    return counts
