"""End-to-end caption/narration sync test (renders a real MP4, ~1 minute).

The speech engine is replaced by a stand-in that writes a short tone burst for every
word at exactly known times (like Edge-TTS word-boundary events). The finished MP4 is
then measured:
  * audio: when each tone burst starts in the final soundtrack
  * video: when the gold karaoke highlight moves in the caption area
Both are compared with the expected word times. Run: python tests/test_sync_e2e.py
"""
import array
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nova import producer, tts  # noqa: E402
from nova.config import OUTPUT_DIR  # noqa: E402

SCRIPT = ("Luxury brands are rethinking how they reach new audiences. Creators bring trust "
          "that advertising cannot buy. NOVA LINKS builds those partnerships.")
FPS = 30


def fake_edge(text, voice, rate, pitch, out_path):
    words = text.split()
    marks, t = [], 0.12
    for i, w in enumerate(words):
        dur = 0.18 + 0.025 * len(w)
        marks.append((t, t + dur, w.strip(".,")))
        t += dur + (1.6 if w.endswith(".") else 0.12)
    total = t + 0.3
    expr = "+".join("between(t,%.3f,%.3f)" % (a, b) for a, b, _ in marks)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "aevalsrc='0.5*sin(2*PI*1500*t)*(%s)':s=24000:d=%.2f" % (expr, total),
                    "-c:a", "libmp3lame", "-b:a", "64k", str(out_path)], check=True)
    fake_edge.marks = marks
    return marks


def audio_envelope(video: Path):
    """Peak level per 5 ms of the final soundtrack (music is off in this test)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    pcm = array.array("h", raw)
    win = 40
    env = [max(abs(x) for x in pcm[i:i + win]) for i in range(0, len(pcm) - win, win)]
    peak = max(env) or 1
    return [e / peak for e in env], win / 8000.0


def audio_onset_near(env, step, t, search=0.15):
    """First moment in [t-search, t+search] where sound starts after a silent gap."""
    lo, hi = max(1, int((t - search) / step)), min(len(env) - 1, int((t + search) / step))
    for k in range(lo, hi):
        if env[k] > 0.2 and min(env[max(0, k - 4):k]) < 0.05 and env[k - 1] <= 0.2:
            return k * step
    return None


def caption_masks(video: Path):
    """Set of brand-gold pixels in the caption strip, one per frame."""
    w, h = 270, 70
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf",
                          "crop=1080:280:0:1220,scale=%d:%d:flags=area,format=rgb24" % (w, h),
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    size = w * h * 3
    masks = []
    for f in range(len(raw) // size):
        fr = raw[f * size:(f + 1) * size]
        masks.append(frozenset(i for i in range(0, size, 3)
                               if abs(fr[i] - 212) < 40 and abs(fr[i + 1] - 175) < 40 and fr[i + 2] < 110))
    return masks


def caption_change_near(masks, t, search=0.2):
    """First frame in [t-search, t+search] where the gold highlight changes."""
    lo, hi = max(1, int(round((t - search) * FPS))), min(len(masks) - 1, int(round((t + search) * FPS)))
    for f in range(lo, hi + 1):
        if len(masks[f] ^ masks[f - 1]) > 30:
            return f / FPS
    return None


class SyncTest(unittest.TestCase):
    def test_captions_and_audio_follow_word_times(self):
        lead = 0.35
        job = {"title": "Sync Test", "style": "creator_economy", "script": SCRIPT, "music": "none",
               "output_name": "sync_test", "overwrite": True, "tts_engines": ["edge"]}
        with mock.patch.object(tts, "_edge", side_effect=fake_edge), \
                mock.patch.object(producer, "scan_library", return_value=[]):
            res = producer.produce(job, out_dir=OUTPUT_DIR / "_tests")
        self.assertEqual(res["status"], "ok", res.get("error"))
        self.assertTrue(res["captions_synced_to_speech"])
        video = Path(res["output"])
        expected = [lead + m[0] for m in fake_edge.marks]

        env, step = audio_envelope(video)
        onsets = [audio_onset_near(env, step, e) for e in expected]
        masks = caption_masks(video)
        changes = [caption_change_near(masks, e) for e in expected]
        self.assertTrue(all(o is not None for o in onsets), "a word's audio was not found near its time")
        a_err = [abs(o - e) for o, e in zip(onsets, expected)]
        v_err = [abs(c - e) if c is not None else 9.9 for c, e in zip(changes, expected)]
        print("\nwords measured: %d" % len(expected))
        print("audio  offset vs expected: max %.3fs, mean %.3fs" % (max(a_err), sum(a_err) / len(a_err)))
        print("caption offset vs expected: max %.3fs, mean %.3fs" % (max(v_err), sum(v_err) / len(v_err)))
        within = sum(1 for e in v_err if e <= 1.5 / FPS + 0.011)
        print("caption highlight within 1.5 frames of the spoken word: %d/%d" % (within, len(v_err)))
        self.assertLess(max(a_err), 0.03)
        self.assertGreaterEqual(within / len(v_err), 0.9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
