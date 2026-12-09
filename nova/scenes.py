"""Turn a timed narration into scenes (one footage clip per scene)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List

from .captions import STOPWORDS
from .script_text import Word


@dataclass
class Scene:
    index: int
    start: float          # timeline seconds (includes lead-in)
    duration: float
    text: str
    keywords: List[str] = field(default_factory=list)
    clip: dict = field(default_factory=dict)   # filled by footage selection


def keywords_for(text: str, limit: int = 6) -> List[str]:
    words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in text.split()]
    seen, out = set(), []
    for w in words:
        if len(w) >= 4 and w not in STOPWORDS and w not in seen:
            seen.add(w)
            out.append(w)
    return out[:limit]


def plan_scenes(words: List[Word], sentences: List[str], content_end: float, lead_in: float,
                min_len: float = 2.4, max_len: float = 5.5) -> List[Scene]:
    """Scene cuts land on sentence starts; long sentences are split, short ones merged."""
    if not words:
        return [Scene(0, 0.0, content_end, " ".join(sentences), keywords_for(" ".join(sentences)))]
    # sentence start times
    starts = {}
    for w in words:
        starts.setdefault(w.sentence, w.start + lead_in)
    cut_points = sorted(starts.items())
    blocks = []  # (start, text)
    for i, (s_idx, t) in enumerate(cut_points):
        t0 = 0.0 if i == 0 else t - 0.12  # cut just before the sentence begins
        blocks.append([t0, sentences[s_idx] if s_idx < len(sentences) else ""])
    # durations
    spans = []
    for i, (t0, text) in enumerate(blocks):
        t1 = blocks[i + 1][0] if i + 1 < len(blocks) else content_end
        spans.append([t0, t1 - t0, text])
    # merge short spans into the next (or previous for the last)
    merged = []
    for span in spans:
        if merged and merged[-1][1] < min_len:
            merged[-1][1] += span[1]
            merged[-1][2] += " " + span[2]
        else:
            merged.append(span)
    if len(merged) > 1 and merged[-1][1] < min_len:
        last = merged.pop()
        merged[-1][1] += last[1]
        merged[-1][2] += " " + last[2]
    # split long spans evenly
    scenes: List[Scene] = []
    for t0, dur, text in merged:
        parts = max(1, int(dur // max_len) + (1 if dur % max_len > 0.01 else 0))
        while parts > 1 and dur / parts < min_len:
            parts -= 1
        piece = dur / parts
        kw = keywords_for(text)
        for k in range(parts):
            # later pieces of a split sentence get a shifted keyword focus for variety
            focus = kw[k:] + kw[:k] if kw else []
            scenes.append(Scene(len(scenes), t0 + k * piece, piece, text, focus))
    return scenes
