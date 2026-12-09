"""Animated captions built from the narration script and its word timings.

Outputs
  .srt  plain subtitles (one short phrase per cue) for upload to TikTok/YouTube/Instagram
  .ass  styled, animated captions burned into the video by FFmpeg (libass)

Caption modes
  karaoke   the word being spoken turns gold; emphasised words stay gold
  emphasis  phrase is white; only emphasised words are gold
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .config import GOLD, NAVY, WHITE
from .script_text import Word
from .utils import ass_colour

STOPWORDS = set("""a an and are as at be been but by for from has have he her his i if in into is it its
of on or our she so that the their them then there they this to was we were what when which who will
with you your my me us not no do does did can could would should just than too very more most""".split())


@dataclass
class Phrase:
    words: List[Word]
    start: float
    end: float
    offset: float = 0.0   # timeline offset (lead-in) to add to word times

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


def build_phrases(words: List[Word], max_words: int = 3, max_chars: int = 20,
                  min_duration: float = 0.45, offset: float = 0.0,
                  auto_emphasis: bool = True) -> List[Phrase]:
    """Group timed words into short readable phrases."""
    if auto_emphasis and not any(w.emphasis for w in words):
        _auto_emphasis(words)
    phrases: List[Phrase] = []
    current: List[Word] = []
    for i, w in enumerate(words):
        candidate_len = len(" ".join(x.text for x in current + [w]))
        if current and (len(current) >= max_words or candidate_len > max_chars
                        or w.sentence != current[-1].sentence):
            phrases.append(Phrase(current, current[0].start, current[-1].end))
            current = []
        current.append(w)
        if w.text[-1:] in ".!?,;:" and len(current) >= 1:
            # punctuation closes a phrase unless it would leave a lone short word
            if not (w.text[-1:] == "," and len(current) == 1 and len(w.norm) <= 3):
                phrases.append(Phrase(current, current[0].start, current[-1].end))
                current = []
    if current:
        phrases.append(Phrase(current, current[0].start, current[-1].end))

    # extend each phrase until the next one starts (no flicker), enforce minimum
    for i, p in enumerate(phrases):
        nxt = phrases[i + 1].start if i + 1 < len(phrases) else p.end + 0.5
        gap = nxt - p.end
        p.end = nxt if gap < 0.6 else p.end + 0.3
        if p.end - p.start < min_duration:
            p.end = min(p.start + min_duration, nxt if i + 1 < len(phrases) else p.start + min_duration)
        p.start += offset
        p.end += offset
        p.offset = offset
    return phrases


def _auto_emphasis(words: List[Word]) -> None:
    """Pick at most one tasteful emphasis word per sentence: numbers first, else the longest content word."""
    by_sentence: Dict[int, List[Word]] = {}
    for w in words:
        by_sentence.setdefault(w.sentence, []).append(w)
    for sentence_words in by_sentence.values():
        numbers = [w for w in sentence_words if any(c.isdigit() for c in w.norm)]
        if numbers:
            numbers[0].emphasis = True
            continue
        content = [w for w in sentence_words if w.norm not in STOPWORDS and len(w.norm) >= 6]
        if content and len(sentence_words) >= 4:
            max(content, key=lambda w: len(w.norm)).emphasis = True


def _ts_srt(t: float) -> str:
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def _ts_ass(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    return "%d:%02d:%02d.%02d" % (cs // 360000, cs // 6000 % 60, cs // 100 % 60, cs % 100)


def write_srt(phrases: List[Phrase], path: Path) -> Path:
    lines = []
    for i, p in enumerate(phrases, 1):
        lines += [str(i), "%s --> %s" % (_ts_srt(p.start), _ts_srt(p.end)), p.text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def write_ass(phrases: List[Phrase], path: Path, width: int = 1080, height: int = 1920,
              mode: str = "karaoke", uppercase: bool = True, font: str = "Montserrat ExtraBold",
              font_size: int = 76, margin_v: int = 520, end_limit: Optional[float] = None) -> Path:
    white, gold, navy = ass_colour(WHITE), ass_colour(GOLD), ass_colour(NAVY)
    shadow = ass_colour(NAVY, alpha=0x60)
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: %d" % width,
        "PlayResY: %d" % height,
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Nova,%s,%d,%s,%s,%s,%s,0,0,0,0,100,100,1,0,1,5,3,2,110,110,%d,1"
        % (font, font_size, white, gold, navy, shadow, margin_v),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = []
    x, y = width // 2, height - margin_v  # alignment 2 = bottom-centre anchor
    for n, p in enumerate(phrases):
        if end_limit is not None and p.start >= end_limit:
            break
        p_end = min(p.end, end_limit) if end_limit else p.end
        tokens = [(_escape_ass(w.text.upper() if uppercase else w.text), w) for w in p.words]
        windows = []
        if mode == "karaoke":
            for k, w in enumerate(p.words):
                s = p.start if k == 0 else max(p.start, w.start + p.offset)
                e = p_end if k == len(p.words) - 1 else max(s + 0.05, p.words[k + 1].start + p.offset)
                windows.append((k, s, min(e, p_end)))
        else:
            windows.append((-1, p.start, p_end))
        for idx, (active, s, e) in enumerate(windows):
            if e - s < 0.02:
                continue
            parts = []
            for k, (tok, w) in enumerate(tokens):
                if k == active:
                    parts.append("{\\c%s\\fscx108\\fscy108}%s{\\c%s\\fscx100\\fscy100}" % (gold, tok, white))
                elif w.emphasis:
                    parts.append("{\\c%s}%s{\\c%s}" % (gold, tok, white))
                else:
                    parts.append(tok)
            text = " ".join(parts)
            # fade only into/out of empty screen, so back-to-back phrases never blink
            prev_gap = p.start - phrases[n - 1].end if n > 0 else 9.0
            next_gap = phrases[n + 1].start - p_end if n + 1 < len(phrases) else 9.0
            fade_in = 40 if idx == 0 and prev_gap > 0.05 else 0
            fade_out = 90 if idx == len(windows) - 1 and next_gap > 0.05 else 0
            anim = "{\\fad(%d,%d)" % (fade_in, fade_out)
            if idx == 0:  # phrase glides up into place
                anim += "\\move(%d,%d,%d,%d,0,140)" % (x, y + 26, x, y)
            else:
                anim += "\\pos(%d,%d)" % (x, y)
            anim += "}"
            events.append("Dialogue: 0,%s,%s,Nova,,0,0,0,,%s%s" % (_ts_ass(s), _ts_ass(e), anim, text))
    path.write_text("\n".join(header + events) + "\n", encoding="utf-8")
    return path
