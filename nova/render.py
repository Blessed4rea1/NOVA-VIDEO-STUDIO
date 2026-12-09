"""FFmpeg renderer: one pass, no large intermediate files.

Timeline
  [scene 0][scene 1]...[scene n-1][end card]   joined with xfade transitions
  + caption scrim (navy gradient) + title card overlay (first seconds) + ASS captions
Audio
  narration (delayed by lead-in) + music (looped, faded, side-chain ducked under speech)
  -> loudness normalised for social platforms
Output
  1080x1920, 30 fps, H.264 High, yuv420p, AAC 48 kHz, +faststart
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from .config import FONTS_DIR
from .utils import LOG, decode, ffmpeg_bin, ffmpeg_version, probe, run, tail

PAN_PATTERNS = [
    (0.0, 1.0, 0.5, 0.5),   # left -> right
    (0.5, 0.5, 1.0, 0.0),   # rise
    (1.0, 0.0, 0.5, 0.5),   # right -> left
    (0.5, 0.5, 0.0, 1.0),   # descend
    (0.0, 1.0, 1.0, 0.0),   # diagonal
]
NARRATION_CHAIN = ("aformat=sample_rates=48000:channel_layouts=stereo,highpass=f=70,"
                   "acompressor=threshold=0.125:ratio=3:attack=5:release=120:makeup=1.5")

VALID_TRANSITIONS = {"fade", "fadeblack", "fadewhite", "dissolve", "smoothleft", "smoothright",
                     "smoothup", "smoothdown", "slideleft", "slideup", "circleopen", "circleclose",
                     "radial", "wipeleft", "wiperight", "distance", "hblur"}


@dataclass
class SceneInput:
    duration: float                 # visible duration on the timeline
    path: Path
    start: float = 0.0
    loop: bool = False
    is_image: bool = False


@dataclass
class RenderPlan:
    scenes: List[SceneInput]
    end_card: Path
    end_card_seconds: float
    title_card: Optional[Path]
    title_seconds: float
    scrim: Optional[Path]
    ass_file: Optional[Path]
    narration: Path
    lead_in: float
    music: Optional[Path]
    music_volume: float
    output: Path
    work_dir: Path
    transitions: List[str] = field(default_factory=lambda: ["fade"])
    transition_duration: float = 0.6
    motion: str = "slow"            # none | slow | medium
    zoom_every: int = 3             # every Nth scene uses a slow push-in instead of a pan
    grade: dict = field(default_factory=dict)
    width: int = 1080
    height: int = 1920
    fps: int = 30
    crf: int = 20
    preset: str = "veryfast"
    audio_bitrate: str = "192k"
    loudness: float = -14.0
    narration_gain_db: float = 0.0   # static gain so narration hits the loudness target

    @property
    def content_seconds(self) -> float:
        return sum(s.duration for s in self.scenes)

    @property
    def total_seconds(self) -> float:
        return self.content_seconds + self.end_card_seconds


def _f(x: float) -> str:
    return ("%.3f" % x).rstrip("0").rstrip(".") or "0"


def _even(x: float) -> int:
    return int(round(x / 2.0)) * 2


def _ffmpeg_major() -> int:
    m = re.search(r"version\s+n?(\d+)", ffmpeg_version())
    return int(m.group(1)) if m else 4


def _scene_filter(idx: int, inp: int, length: float, plan: RenderPlan) -> str:
    W, H = plan.width, plan.height
    over = {"none": 1.0, "slow": 1.08, "medium": 1.13}.get(plan.motion, 1.08)
    OW, OH = _even(W * over), _even(H * over)
    g = plan.grade or {}
    grade = "eq=contrast=%s:saturation=%s:brightness=%s" % (
        _f(g.get("contrast", 1.05)), _f(g.get("saturation", 0.95)), _f(g.get("brightness", -0.02)))
    if g.get("vignette", True):
        grade += ",vignette=angle=PI/5"
    parts = ["[%d:v]fps=%d" % (inp, plan.fps),
             "scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic" % (OW, OH),
             "crop=%d:%d" % (OW, OH), "setsar=1"]
    if plan.motion == "none" or over == 1.0:
        parts.append("crop=%d:%d" % (W, H))
    elif plan.zoom_every and idx % plan.zoom_every == plan.zoom_every - 1:
        # slow push-in: zoompan on the oversized frame, one output frame per input frame
        frames = max(1, int(round(length * plan.fps)))
        zmax = over * 0.985
        parts.append("zoompan=z='1+%s*on/%d':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=%d"
                     % (_f(zmax - 1.0), frames, W, H, plan.fps))
    else:
        a, b, c, d = PAN_PATTERNS[idx % len(PAN_PATTERNS)]
        L = max(length, 0.1)
        parts.append("crop=%d:%d:x='(iw-ow)*(%s+(%s)*min(t/%s,1))':y='(ih-oh)*(%s+(%s)*min(t/%s,1))'"
                     % (W, H, _f(a), _f(b - a), _f(L), _f(c), _f(d - c), _f(L)))
    parts += [grade, "format=yuv420p", "setpts=PTS-STARTPTS", "settb=AVTB"]
    return ",".join(parts) + "[s%d]" % idx


def _absolutise(plan: RenderPlan) -> None:
    """FFmpeg runs inside the work folder, so every input must be an absolute path."""
    for sc in plan.scenes:
        sc.path = Path(sc.path).resolve()
    for attr in ("end_card", "title_card", "scrim", "narration", "music", "output"):
        value = getattr(plan, attr)
        if value is not None:
            setattr(plan, attr, Path(value).resolve())
    plan.work_dir = Path(plan.work_dir).resolve()


def build_command(plan: RenderPlan) -> List[str]:
    _absolutise(plan)
    T = plan.transition_duration
    args: List[str] = [ffmpeg_bin(), "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
                       "-progress", "pipe:1", "-stats_period", "1"]
    filters: List[str] = []
    n = len(plan.scenes)

    # --- scene inputs
    for i, sc in enumerate(plan.scenes):
        length = sc.duration + T  # every content scene overlaps the next (last overlaps end card)
        if sc.is_image:
            args += ["-loop", "1", "-framerate", str(plan.fps), "-t", _f(length), "-i", str(sc.path)]
        else:
            if sc.loop:
                args += ["-stream_loop", "-1"]
            args += ["-ss", _f(sc.start), "-t", _f(length), "-i", str(sc.path)]
        filters.append(_scene_filter(i, i, length, plan))
    idx = n
    # --- end card
    args += ["-loop", "1", "-framerate", str(plan.fps), "-t", _f(plan.end_card_seconds), "-i", str(plan.end_card)]
    filters.append("[%d:v]scale=%d:%d,setsar=1,format=yuv420p,setpts=PTS-STARTPTS,settb=AVTB[end]"
                   % (idx, plan.width, plan.height))
    end_idx = idx
    idx += 1

    # --- transitions
    prev = "s0"
    offset = 0.0
    labels = ["s%d" % i for i in range(1, n)] + ["end"]
    for k, label in enumerate(labels):
        offset += plan.scenes[k].duration
        trans = plan.transitions[k % len(plan.transitions)] if label != "end" else "fade"
        if trans not in VALID_TRANSITIONS:
            trans = "fade"
        out = "x%d" % k
        filters.append("[%s][%s]xfade=transition=%s:duration=%s:offset=%s[%s]"
                       % (prev, label, trans, _f(T), _f(offset), out))
        prev = out

    vlabel = prev
    total = plan.total_seconds
    # --- caption scrim (only over footage, not the end card)
    if plan.scrim:
        args += ["-loop", "1", "-framerate", str(plan.fps), "-t", _f(total), "-i", str(plan.scrim)]
        filters.append("[%d:v]scale=%d:%d,format=rgba,setpts=PTS-STARTPTS[scrim]" % (idx, plan.width, plan.height))
        filters.append("[%s][scrim]overlay=0:0:enable='lt(t,%s)':format=auto[vs]"
                       % (vlabel, _f(plan.content_seconds)))
        vlabel = "vs"
        idx += 1
    # --- title card
    if plan.title_card and plan.title_seconds > 0:
        ts = plan.title_seconds
        args += ["-loop", "1", "-framerate", str(plan.fps), "-t", _f(ts), "-i", str(plan.title_card)]
        filters.append("[%d:v]scale=%d:%d,format=rgba,fade=t=in:st=0.1:d=0.45:alpha=1,"
                       "fade=t=out:st=%s:d=0.55:alpha=1,setpts=PTS-STARTPTS[title]"
                       % (idx, plan.width, plan.height, _f(max(0.6, ts - 0.55))))
        filters.append("[%s][title]overlay=0:0:eof_action=pass:format=auto[vt]" % vlabel)
        vlabel = "vt"
        idx += 1
    # --- captions (paths relative to the work dir so Windows drive colons never appear)
    if plan.ass_file:
        fonts_rel = _fonts_dir_for(plan.work_dir)
        filters.append("[%s]ass=%s:fontsdir=%s[vc]" % (vlabel, plan.ass_file.name, fonts_rel))
        vlabel = "vc"
    filters.append("[%s]format=yuv420p[vout]" % vlabel)

    # --- audio
    narr_idx = idx
    args += ["-i", str(plan.narration)]
    idx += 1
    lead_ms = int(round(plan.lead_in * 1000))
    filters.append(
        "[%d:a]%s,volume=%sdB,adelay=%d|%d,apad,atrim=0:%s,asetpts=PTS-STARTPTS[narr]"
        % (narr_idx, NARRATION_CHAIN, _f(plan.narration_gain_db), lead_ms, lead_ms, _f(total)))
    if plan.music:
        music_idx = idx
        args += ["-stream_loop", "-1", "-i", str(plan.music)]
        idx += 1
        fade_out = min(2.0, total / 4)
        filters.append("[narr]asplit=2[nmix][nsc]")
        filters.append(
            "[%d:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:%s,asetpts=PTS-STARTPTS,"
            "volume=%s,afade=t=in:st=0:d=1.5,afade=t=out:st=%s:d=%s[mus]"
            % (music_idx, _f(total), _f(plan.music_volume), _f(total - fade_out), _f(fade_out)))
        filters.append("[mus][nsc]sidechaincompress=threshold=0.03:ratio=4:attack=20:release=700:"
                       "makeup=1[duck]")
        filters.append("[nmix][duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix]")
        alabel = "mix"
    else:
        alabel = "narr"
    # static gain (measured beforehand) + true-peak limiter: no automatic gain riding that would
    # lift the music back up between sentences and undo the ducking
    filters.append("[%s]alimiter=limit=0.84:attack=5:release=50:level=disabled,aresample=48000[aout]" % alabel)

    graph = ";\n".join(filters)
    graph_file = plan.work_dir / "filtergraph.txt"
    graph_file.write_text(graph, encoding="utf-8")
    if len(graph) > 6000:
        if _ffmpeg_major() >= 7:
            args += ["-/filter_complex", graph_file.name]
        else:
            args += ["-filter_complex_script", graph_file.name]
    else:
        args += ["-filter_complex", graph.replace("\n", "")]
    args += ["-map", "[vout]", "-map", "[aout]",
             "-c:v", "libx264", "-preset", plan.preset, "-crf", str(plan.crf), "-maxrate", "10M", "-bufsize", "20M", "-profile:v", "high",
             "-pix_fmt", "yuv420p", "-r", str(plan.fps), "-g", str(plan.fps * 2),
             "-c:a", "aac", "-b:a", plan.audio_bitrate, "-ar", "48000",
             "-t", _f(total), "-movflags", "+faststart", str(plan.output)]
    return args


def _fonts_dir_for(work_dir: Path) -> str:
    try:
        rel = os.path.relpath(str(FONTS_DIR), str(work_dir)).replace("\\", "/")
    except ValueError:
        rel = ""
    if not rel or ":" in rel or "'" in rel:
        local = work_dir / "fonts"
        if not local.exists():
            shutil.copytree(str(FONTS_DIR), str(local))
        rel = "fonts"
    return rel


def render(plan: RenderPlan, progress: Optional[Callable[[float], None]] = None) -> Path:
    plan.output.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_command(plan)
    LOG.debug("FFmpeg command: %s", " ".join(cmd))
    total = plan.total_seconds
    err_path = plan.work_dir / "ffmpeg_stderr.log"
    started = time.time()
    creation = 0x08000000 if sys.platform == "win32" else 0
    with open(err_path, "wb") as err:
        proc = subprocess.Popen(cmd, cwd=str(plan.work_dir), stdout=subprocess.PIPE, stderr=err,
                                creationflags=creation)
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = decode(raw).strip()
            if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                try:
                    secs = int(line.split("=", 1)[1]) / 1_000_000.0
                except ValueError:
                    continue
                if progress and total > 0:
                    progress(min(1.0, secs / total))
        proc.stdout.close()
        proc.wait()
    if proc.returncode != 0:
        msg = tail(err_path.read_text(encoding="utf-8", errors="replace"), 15)
        raise RuntimeError("FFmpeg render failed (exit %d):\n%s" % (proc.returncode, msg))
    LOG.info("  Rendered %.1fs of video in %.0fs", total, time.time() - started)
    return plan.output


def verify_output(path: Path, expected_seconds: float, full_decode: bool = True,
                  width: int = 1080, height: int = 1920) -> dict:
    """Check that the MP4 is complete, has the right format and decodes without errors."""
    report = {"file": str(path), "ok": False, "problems": []}
    if not path.exists() or path.stat().st_size < 10_000:
        report["problems"].append("output file missing or too small")
        return report
    info = probe(path)
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    a = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    dur = float(info["format"].get("duration", 0))
    report.update({"duration": round(dur, 2), "size_mb": round(path.stat().st_size / 1e6, 2)})
    if not v:
        report["problems"].append("no video stream")
    else:
        fr = v.get("avg_frame_rate", "0/1").split("/")
        fps = float(fr[0]) / float(fr[1] or 1) if len(fr) == 2 and float(fr[1] or 0) else 0
        report.update({"video_codec": v.get("codec_name"), "width": v.get("width"),
                       "height": v.get("height"), "fps": round(fps, 2), "pix_fmt": v.get("pix_fmt")})
        if v.get("codec_name") != "h264":
            report["problems"].append("video codec is not H.264")
        if (v.get("width"), v.get("height")) != (width, height):
            report["problems"].append("resolution is %sx%s" % (v.get("width"), v.get("height")))
        if abs(fps - 30) > 0.5:
            report["problems"].append("frame rate is %.2f" % fps)
    if not a:
        report["problems"].append("no audio stream")
    else:
        report["audio_codec"] = a.get("codec_name")
        a_dur = float(a.get("duration", dur))
        if v and abs(a_dur - float(v.get("duration", dur))) > 0.25:
            report["problems"].append("audio/video lengths differ by %.2fs" %
                                      abs(a_dur - float(v.get("duration", dur))))
    if abs(dur - expected_seconds) > 0.6:
        report["problems"].append("duration %.2fs, expected %.2fs" % (dur, expected_seconds))
    if full_decode:
        proc = run([ffmpeg_bin(), "-v", "error", "-i", str(path), "-f", "null", "-"], timeout=900)
        errors = decode(proc.stderr).strip()
        report["decode_check"] = "passed" if proc.returncode == 0 and not errors else "failed"
        if report["decode_check"] == "failed":
            report["problems"].append("decode errors: " + errors[:300])
    report["ok"] = not report["problems"]
    return report


def narration_gain(narration: Path, target_lufs: float) -> float:
    """Gain in dB that brings the processed narration to target_lufs (audio-only pass, about 1 s)."""
    proc = run([ffmpeg_bin(), "-v", "info", "-nostats", "-i", str(narration), "-af",
                NARRATION_CHAIN + ",ebur128", "-f", "null", "-"], timeout=300)
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", decode(proc.stderr))
    if not found:
        LOG.warning("  Could not measure narration loudness - using unity gain")
        return 0.0
    measured = float(found[-1])
    if measured < -70:
        return 0.0
    return max(-12.0, min(18.0, target_lufs - measured))


def extract_frame(video: Path, at: float, out: Path) -> Optional[Path]:
    proc = run([ffmpeg_bin(), "-y", "-v", "error", "-ss", _f(at), "-i", str(video), "-frames:v", "1",
                "-q:v", "3", str(out)], timeout=60)
    return out if proc.returncode == 0 and out.exists() else None
