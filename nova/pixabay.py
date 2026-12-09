"""Pixabay video downloader.

* searches by topic, downloads into assets/footage/<category>/
* de-duplicates by Pixabay video id (library.json) and by existing files
* prefers 1080p/720p renditions within a file-size limit
* records source page, author and tags for every clip (needed for licence checks)
* the API key is read from .env (PIXABAY_API_KEY) and is never printed

Licence reminder: Pixabay content is released under the Pixabay Content License.
It generally allows commercial use without attribution, BUT it does not cover
trademarks, logos, recognisable people's rights of publicity, or private property
shown in a clip, and it forbids selling unaltered copies or implying endorsement.
Review each clip's page (stored as page_url) before using it in paid advertising.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, List, Optional

from .config import FOOTAGE_CATEGORIES, FOOTAGE_DIR, load_settings, pixabay_key
from .footage import has_blocked_tag, load_manifest, save_manifest
from .utils import LOG, slugify

API_URL = "https://pixabay.com/api/videos/"
LICENCE_NOTE = ("Pixabay Content License (https://pixabay.com/service/license-summary/). "
                "Check the source page for people, logos, brands or property before commercial use.")
PIXABAY_CATEGORY = {"business": "business", "technology": "computer"}


class PixabayError(RuntimeError):
    pass


def _redact(text: str, key: Optional[str]) -> str:
    return text.replace(key, "***") if key else text


def search(query: str, key: str, per_page: int = 20, page: int = 1, category: str = "",
           min_height: int = 720) -> List[dict]:
    import requests

    params = {"key": key, "q": query[:100], "video_type": "film", "safesearch": "true",
              "per_page": max(3, min(per_page, 200)), "page": page, "order": "popular",
              "min_height": min_height}
    if PIXABAY_CATEGORY.get(category):
        params["category"] = PIXABAY_CATEGORY[category]
    for attempt in range(3):
        try:
            resp = requests.get(API_URL, params=params, timeout=30)
        except Exception as exc:
            if attempt == 2:
                raise PixabayError("Network error contacting Pixabay: %s" % _redact(str(exc), key))
            time.sleep(2 * (attempt + 1))
            continue
        if resp.status_code == 429:
            time.sleep(10)
            continue
        if resp.status_code != 200:
            raise PixabayError("Pixabay returned HTTP %d: %s" % (resp.status_code, _redact(resp.text[:200], key)))
        return resp.json().get("hits", [])
    raise PixabayError("Pixabay rate limit reached - try again in a minute.")


def _pick_rendition(hit: dict, preferred: List[str], max_bytes: int, min_height: int) -> Optional[dict]:
    videos = hit.get("videos", {})
    options = []
    for name in preferred + ["large", "medium", "small"]:
        v = videos.get(name)
        if not v or not v.get("url"):
            continue
        size = int(v.get("size") or 0)
        height = int(v.get("height") or 0)
        width = int(v.get("width") or 0)
        if size and size > max_bytes:
            continue
        if min(height, width) < min(min_height, 720):
            continue
        options.append(dict(v, rendition=name))
    return options[0] if options else None


def _download(url: str, dest: Path, max_bytes: int, key: Optional[str]) -> int:
    import requests

    tmp = dest.with_suffix(dest.suffix + ".part")
    total = 0
    try:
        with requests.get(url, stream=True, timeout=60) as resp:
            if resp.status_code != 200:
                raise PixabayError("Download failed with HTTP %d" % resp.status_code)
            length = int(resp.headers.get("Content-Length") or 0)
            if length and length > max_bytes:
                raise PixabayError("File larger than limit (%.0f MB)" % (length / 1e6))
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 16):
                    total += len(chunk)
                    if total > max_bytes:
                        raise PixabayError("File exceeded size limit while downloading")
                    fh.write(chunk)
        tmp.replace(dest)
        return total
    except Exception as exc:
        if tmp.exists():
            tmp.unlink()
        if isinstance(exc, PixabayError):
            raise
        raise PixabayError(_redact(str(exc), key))


def download_topic(query: str, category: str = "business", count: int = 6,
                   max_mb: Optional[float] = None, prefer_vertical: bool = True) -> Dict[str, object]:
    """Download up to `count` new clips for a query. Returns a small report dict."""
    key = pixabay_key()
    if not key:
        raise PixabayError("No Pixabay API key. Add PIXABAY_API_KEY=... to the .env file.")
    if category not in FOOTAGE_CATEGORIES:
        LOG.warning("Unknown category '%s' - using 'business'", category)
        category = "business"
    settings = load_settings()["footage"]
    max_bytes = int((max_mb or settings["max_file_mb"]) * 1024 * 1024)
    preferred = settings.get("preferred_sizes", ["large", "medium"])
    min_height = int(settings.get("min_height", 720))

    manifest = load_manifest()
    known_ids = set(manifest.keys())
    folder = FOOTAGE_DIR / category
    folder.mkdir(parents=True, exist_ok=True)

    hits = search(query, key, per_page=max(20, count * 4), category=category, min_height=min_height)
    if prefer_vertical:
        hits.sort(key=lambda h: 0 if (h.get("videos", {}).get("large", {}).get("height", 0) >
                                      h.get("videos", {}).get("large", {}).get("width", 1)) else 1)
    blocked = {t.lower() for t in settings.get("blocked_tags", [])}
    downloaded, skipped, failed = [], 0, []
    for hit in hits:
        if len(downloaded) >= count:
            break
        clip_id = "pixabay:%s" % hit.get("id")
        if clip_id in known_ids:
            skipped += 1
            continue
        rendition = _pick_rendition(hit, preferred, max_bytes, min_height)
        if not rendition:
            skipped += 1
            continue
        tags = [t.strip() for t in str(hit.get("tags", "")).split(",") if t.strip()]
        if has_blocked_tag(tags, blocked):
            skipped += 1
            continue
        name = "pixabay_%s_%s.mp4" % (hit.get("id"), slugify("_".join(tags[:3]) or query, 40))
        dest = folder / name
        if dest.exists():
            skipped += 1
            continue
        try:
            size = _download(rendition["url"], dest, max_bytes, key)
        except PixabayError as exc:
            failed.append(str(exc))
            LOG.warning("  Skipped clip %s: %s", hit.get("id"), exc)
            continue
        manifest[clip_id] = {
            "file": dest.resolve().relative_to(FOOTAGE_DIR.parent.parent.resolve()).as_posix(),
            "source": "pixabay", "id": hit.get("id"), "page_url": hit.get("pageURL", ""),
            "user": hit.get("user", ""), "tags": tags + [query.lower()], "category": category,
            "query": query, "width": rendition.get("width"), "height": rendition.get("height"),
            "rendition": rendition["rendition"], "bytes": size, "licence": LICENCE_NOTE,
            "ai_generated": False, "downloaded": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        known_ids.add(clip_id)
        save_manifest(manifest)
        downloaded.append(name)
        LOG.info("  Downloaded %s (%s, %.1f MB)", name, rendition["rendition"], size / 1e6)
    return {"query": query, "category": category, "downloaded": downloaded,
            "skipped_existing_or_unsuitable": skipped, "failed": failed}
