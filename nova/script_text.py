"""Script parsing: emphasis markers, words, sentences.

Write *word* or *a short phrase* in a script to force gold emphasis in captions.
The asterisks are removed before the text is spoken.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List

_EMPH = re.compile(r"\*([^*]+)\*")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'A-Z0-9])")


@dataclass
class Word:
    text: str                  # as displayed (with punctuation)
    norm: str                  # lowercase alphanumerics, for alignment
    emphasis: bool = False
    sentence: int = 0
    start: float = 0.0
    end: float = 0.0


@dataclass
class ParsedScript:
    display: str
    speech: str
    words: List[Word] = field(default_factory=list)
    sentences: List[str] = field(default_factory=list)


def normalise_token(token: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", token.lower().replace("’", "'"))


def clean_script(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    # blank lines become sentence breaks
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    fixed = []
    for p in paragraphs:
        p = " ".join(line.strip() for line in p.split("\n") if line.strip())
        if p and p[-1] not in ".!?":
            p += "."
        fixed.append(p)
    return " ".join(fixed).strip()


def split_sentences(text: str) -> List[str]:
    parts = [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def parse_script(raw: str) -> ParsedScript:
    display = clean_script(raw)
    if not display:
        raise ValueError("The script is empty.")
    speech = _EMPH.sub(lambda m: m.group(1), display)
    sentences_marked = split_sentences(display)
    words: List[Word] = []
    for s_idx, sentence in enumerate(sentences_marked):
        # mark emphasis spans token by token
        in_emph = False
        for token in sentence.split():
            starts = token.startswith("*")
            ends = token.rstrip(".,!?;:\"')").endswith("*")
            emph_now = in_emph or starts
            clean = token.replace("*", "")
            if starts and not ends:
                in_emph = True
            if ends:
                in_emph = False
            n = normalise_token(clean)
            if not clean:
                continue
            words.append(Word(text=clean, norm=n, emphasis=emph_now, sentence=s_idx))
    sentences = [_EMPH.sub(lambda m: m.group(1), s) for s in sentences_marked]
    return ParsedScript(display=display, speech=speech, words=words, sentences=sentences)
