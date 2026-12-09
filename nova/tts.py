"""Narration generation.

Engines (tried in the order given by settings.tts.engines):
  edge   Microsoft Edge online neural voices via the edge-tts package (free, needs internet).
         Returns word timings, so captions are synchronised to the actual speech.
  sapi   Windows built-in offline voices via PowerShell System.Speech (no install needed).
         No word timings - caption timing is estimated from text length.
  test_silent  Only for automated tests: silent audio of estimated length. Never used
         unless explicitly requested.
"""
from __future__ import annotations

import asyncio
import difflib
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from .script_text import ParsedScript, Word, normalise_token
from .utils import LOG, ffmpeg_bin, media_duration, run, decode

BRITISH_VOICES = {
    "en-GB-SoniaNeural": "Sonia - British female, warm and polished (default)",
    "en-GB-LibbyNeural": "Libby - British female, bright and friendly",
    "en-GB-MaisieNeural": "Maisie - British female, young and energetic",
    "en-GB-RyanNeural": "Ryan - British male, confident",
    "en-GB-ThomasNeural": "Thomas - British male, calm and authoritative",
}

TICKS = 10_000_000.0  # edge-tts offsets are in 100 ns units


@dataclass
class Narration:
    audio: Path
    duration: float
    words: List[Word]
    engine: str
    timed: bool  # True when word timings came from the speech engine


class TTSError(RuntimeError):
    pass


# ---------------------------------------------------------------- edge-tts
async def _edge_stream(text: str, voice: str, rate: str, pitch: str, out_path: Path) -> List[Tuple[float, float, str]]:
    import edge_tts  # type: ignore

    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    except TypeError:  # edge-tts < 7 emits WordBoundary by default
        comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    marks: List[Tuple[float, float, str]] = []
    with open(out_path, "wb") as fh:
        async for chunk in comm.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                fh.write(chunk["data"])
            elif ctype == "WordBoundary":
                start = chunk["offset"] / TICKS
                marks.append((start, start + chunk["duration"] / TICKS, chunk.get("text", "")))
    return marks


def _edge(text: str, voice: str, rate: str, pitch: str, out_path: Path) -> List[Tuple[float, float, str]]:
    try:
        import edge_tts  # noqa: F401  # type: ignore
    except ImportError:
        raise TTSError("edge-tts is not installed (pip install edge-tts)")
    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            if sys.platform == "win32" and sys.version_info < (3, 10):
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            marks = asyncio.run(_edge_stream(text, voice, rate, pitch, out_path))
            if out_path.exists() and out_path.stat().st_size > 1000:
                return marks
            last_err = TTSError("edge-tts returned no audio")
        except Exception as exc:  # network errors, service changes
            last_err = exc
        LOG.warning("  Edge-TTS attempt %d failed: %s", attempt + 1, str(last_err)[:200])
    raise TTSError("Edge-TTS failed: %s" % last_err)


# ---------------------------------------------------------------- Windows SAPI
def _sapi(text: str, voice_hint: str, out_wav: Path) -> None:
    if sys.platform != "win32":
        raise TTSError("SAPI voices are only available on Windows")
    gender = "Male" if any(n in voice_hint for n in ("Ryan", "Thomas")) else "Female"
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
        tf.write(text)
        text_file = tf.name
    ps = (
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$v=$s.GetInstalledVoices()|%{$_.VoiceInfo}|?{$_.Culture.Name -eq 'en-GB' -and $_.Gender -eq '" + gender + "'}|Select-Object -First 1;"
        "if(-not $v){$v=$s.GetInstalledVoices()|%{$_.VoiceInfo}|?{$_.Culture.Name -like 'en-*'}|Select-Object -First 1};"
        "if($v){$s.SelectVoice($v.Name)};"
        "$s.Rate=0;$s.SetOutputToWaveFile('" + str(out_wav).replace("'", "''") + "');"
        "$s.Speak([IO.File]::ReadAllText('" + text_file.replace("'", "''") + "'));$s.Dispose()"
    )
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300,
                              creationflags=0x08000000)
    finally:
        try:
            Path(text_file).unlink()
        except OSError:
            pass
    if proc.returncode != 0 or not out_wav.exists():
        raise TTSError("SAPI failed: %s" % decode(proc.stderr)[-300:])


# ---------------------------------------------------------------- timing helpers
def estimate_speech_seconds(text: str, wpm: float = 155.0) -> float:
    words = max(1, len(text.split()))
    pauses = len(re.findall(r"[.!?]", text)) * 0.35 + len(re.findall(r"[,;:]", text)) * 0.15
    return words / wpm * 60.0 + pauses


def estimate_word_times(words: List[Word], start: float, end: float) -> None:
    """Distribute words over [start, end] weighted by length, with pauses at punctuation."""
    weights = []
    for w in words:
        weight = 0.35 + len(w.norm) * 0.075
        if w.text[-1:] in ".!?":
            weight += 0.45
        elif w.text[-1:] in ",;:":
            weight += 0.2
        weights.append(weight)
    total = sum(weights) or 1.0
    span = max(0.1, end - start)
    t = start
    for w, weight in zip(words, weights):
        dur = span * weight / total
        w.start = t
        w.end = t + dur * 0.85
        t += dur


def align_marks(words: List[Word], marks: List[Tuple[float, float, str]], total: float) -> int:
    """Copy engine word timings onto script words. Returns number of matched words."""
    if not marks:
        return 0
    mark_norm = [normalise_token(m[2]) for m in marks]
    word_norm = [w.norm for w in words]
    matcher = difflib.SequenceMatcher(a=word_norm, b=mark_norm, autojunk=False)
    matched = [False] * len(words)
    for a0, b0, size in matcher.get_matching_blocks():
        for k in range(size):
            w = words[a0 + k]
            w.start, w.end = marks[b0 + k][0], marks[b0 + k][1]
            matched[a0 + k] = True
    # numbers etc. may be spoken as several marks - interpolate unmatched runs
    i = 0
    n = len(words)
    while i < n:
        if matched[i]:
            i += 1
            continue
        j = i
        while j < n and not matched[j]:
            j += 1
        left = words[i - 1].end if i > 0 else (marks[0][0] if marks else 0.0)
        right = words[j].start if j < n else max(left + 0.3 * (j - i), marks[-1][1])
        estimate_word_times(words[i:j], left, min(right, total))
        i = j
    return sum(matched)


# ---------------------------------------------------------------- public API
def synthesise(parsed: ParsedScript, out_path: Path, voice: str, rate: str = "+0%",
               pitch: str = "+0Hz", engines: Optional[List[str]] = None) -> Narration:
    engines = engines or ["edge", "sapi"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    words = [Word(w.text, w.norm, w.emphasis, w.sentence) for w in parsed.words]
    for engine in engines:
        try:
            if engine == "edge":
                mp3 = out_path.with_suffix(".mp3")
                marks = _edge(parsed.speech, voice, rate, pitch, mp3)
                duration = media_duration(mp3)
                matched = align_marks(words, marks, duration)
                timed = matched >= max(1, int(len(words) * 0.6))
                if not timed:
                    LOG.warning("  Word timings incomplete (%d/%d) - estimating caption timing",
                                matched, len(words))
                    start = marks[0][0] if marks else 0.05
                    estimate_word_times(words, start, duration - 0.15)
                LOG.info("  Narration: Edge-TTS %s, %.1fs, %d/%d words timed", voice, duration,
                         matched, len(words))
                return Narration(mp3, duration, words, "edge:" + voice, timed)
            if engine == "sapi":
                wav = out_path.with_suffix(".wav")
                _sapi(parsed.speech, voice, wav)
                duration = media_duration(wav)
                estimate_word_times(words, 0.15, duration - 0.2)
                LOG.info("  Narration: Windows SAPI fallback, %.1fs (caption timing estimated)", duration)
                return Narration(wav, duration, words, "sapi", False)
            if engine == "test_silent":
                wav = out_path.with_suffix(".wav")
                duration = estimate_speech_seconds(parsed.speech) + 0.4
                proc = run([ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-i",
                            "anoisesrc=color=pink:amplitude=0.02:sample_rate=48000",
                            "-t", "%.2f" % duration, "-ac", "1", str(wav)])
                if proc.returncode != 0:
                    raise TTSError(decode(proc.stderr))
                estimate_word_times(words, 0.2, duration - 0.2)
                LOG.info("  Narration: TEST placeholder audio (no speech), %.1fs", duration)
                return Narration(wav, duration, words, "test_silent", False)
            raise TTSError("Unknown TTS engine '%s'" % engine)
        except Exception as exc:
            errors.append("%s: %s" % (engine, exc))
            LOG.warning("  TTS engine '%s' unavailable: %s", engine, str(exc)[:200])
    raise TTSError("No narration engine succeeded. " + " | ".join(errors))


def list_edge_voices(locale_prefix: str = "en-") -> List[dict]:
    try:
        import edge_tts  # type: ignore

        voices = asyncio.run(edge_tts.list_voices())
        return [v for v in voices if v.get("Locale", "").startswith(locale_prefix)]
    except Exception as exc:
        LOG.warning("Could not list online voices: %s", exc)
        return [{"ShortName": k, "FriendlyName": v, "Locale": "en-GB"} for k, v in BRITISH_VOICES.items()]
