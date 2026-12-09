"""Background music selection from assets/music.

Put royalty-free tracks (mp3/wav/m4a/ogg) in assets/music. Optional mood folders
(assets/music/ambient, assets/music/upbeat, ...) or mood words in file names let a
style pick a suitable track. Missing music is not an error: the video is rendered
with narration only and the summary says so.
"""
from __future__ import annotations

import random
from pathlib import Path
from typing import Optional

from .config import MUSIC_DIR, ROOT
from .utils import LOG, list_files

AUDIO_EXTS = [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"]


def pick_music(choice: Optional[str], mood: str, seed: str) -> Optional[Path]:
    """choice: None/'auto' = pick by mood, 'none' = no music, or a file name/path."""
    if choice and str(choice).lower() in ("none", "off", "false", "no"):
        return None
    if choice and str(choice).lower() not in ("auto", ""):
        for candidate in (Path(choice), MUSIC_DIR / choice, ROOT / choice):
            if candidate.exists():
                return candidate.resolve()
        LOG.warning("  Music file '%s' not found - choosing automatically", choice)
    tracks = list_files(MUSIC_DIR, AUDIO_EXTS)
    if not tracks:
        LOG.warning("  No music in assets/music - rendering with narration only")
        return None
    mood = (mood or "").lower()
    matching = [t for t in tracks if mood and (mood in t.stem.lower() or
                                               mood in [p.lower() for p in t.relative_to(MUSIC_DIR).parts[:-1]])]
    pool = matching or tracks
    return random.Random(seed).choice(pool)
