"""FFmpeg helpers, logging and small utilities."""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Sequence

LOG = logging.getLogger("nova")

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def setup_logging(log_file: Optional[Path] = None, verbose: bool = False) -> Optional[logging.Handler]:
    root = logging.getLogger("nova")
    root.setLevel(logging.DEBUG)
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
               for h in root.handlers):
        console = logging.StreamHandler(sys.stdout)
        console.setLevel(logging.DEBUG if verbose else logging.INFO)
        console.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
        root.addHandler(console)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(str(log_file), encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        root.addHandler(fh)
        return fh
    return None


def remove_handler(handler: Optional[logging.Handler]) -> None:
    if handler:
        logging.getLogger("nova").removeHandler(handler)
        handler.close()


def ffmpeg_bin() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("FFmpeg was not found on PATH. Install FFmpeg and reopen the terminal.")
    return exe


def ffprobe_bin() -> str:
    exe = shutil.which("ffprobe")
    if not exe:
        raise RuntimeError("FFprobe was not found on PATH (it ships with FFmpeg).")
    return exe


def run(cmd: Sequence[str], cwd: Optional[Path] = None, timeout: Optional[float] = None) -> subprocess.CompletedProcess:
    LOG.debug("RUN %s", " ".join(str(c) for c in cmd)[:2000])
    proc = subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )
    return proc


def decode(b: bytes) -> str:
    return b.decode("utf-8", errors="replace")


def probe(path: Path) -> Dict:
    proc = run([ffprobe_bin(), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("ffprobe failed for %s: %s" % (path.name, decode(proc.stderr)[-400:]))
    return json.loads(decode(proc.stdout))


def media_duration(path: Path) -> float:
    info = probe(path)
    try:
        return float(info["format"]["duration"])
    except (KeyError, ValueError):
        for s in info.get("streams", []):
            if "duration" in s:
                return float(s["duration"])
    raise RuntimeError("Could not read duration of %s" % path)


def ffmpeg_filters() -> set:
    proc = run([ffmpeg_bin(), "-hide_banner", "-filters"], timeout=30)
    names = set()
    for line in decode(proc.stdout).splitlines():
        parts = line.split()
        if len(parts) >= 3 and re.match(r"^[TSC.|]{2,3}$", parts[0]):
            names.add(parts[1])
    return names


def ffmpeg_version() -> str:
    proc = run([ffmpeg_bin(), "-hide_banner", "-version"], timeout=30)
    first = decode(proc.stdout).splitlines()[0] if proc.stdout else ""
    return first


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return (text[:max_len].rstrip("_")) or "video"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    i = 2
    while True:
        candidate = path.with_name("%s_%d%s" % (stem, i, suffix))
        if not candidate.exists():
            return candidate
        i += 1


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    tmp.replace(path)


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def hex_to_rgb(hex_colour: str):
    h = hex_colour.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def ass_colour(hex_colour: str, alpha: int = 0) -> str:
    """#RRGGBB -> ASS &HAABBGGRR (alpha 0 = opaque)."""
    r, g, b = hex_to_rgb(hex_colour)
    return "&H%02X%02X%02X%02X" % (alpha, b, g, r)


def human_seconds(sec: float) -> str:
    sec = int(round(sec))
    return "%dm %02ds" % (sec // 60, sec % 60) if sec >= 60 else "%ds" % sec


def tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def list_files(folder: Path, exts: List[str]) -> List[Path]:
    if not folder.exists():
        return []
    exts = [e.lower() for e in exts]
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in exts
                  and not p.name.startswith("."))
