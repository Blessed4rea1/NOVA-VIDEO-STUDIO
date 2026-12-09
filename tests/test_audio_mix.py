"""Music mixing and loudness test (renders a real MP4 with music, ~1 minute).

Uses the same stand-in narration as test_sync_e2e (tone bursts at 1.5 kHz) with the bundled
ambient music. Measures, from the finished file:
  * integrated loudness (target about -14 LUFS for social platforms) and true peak
  * music level while narration plays vs while it does not (ducking)
  * narration is clearly louder than the music under it
Run: python tests/test_audio_mix.py
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nova import producer, tts  # noqa: E402
from nova.config import OUTPUT_DIR  # noqa: E402
from test_sync_e2e import SCRIPT, fake_edge  # noqa: E402


def band_rms(video: Path, start: float, dur: float, af: str) -> float:
    p = subprocess.run(["ffmpeg", "-v", "info", "-ss", "%.3f" % start, "-t", "%.3f" % dur, "-i", str(video),
                        "-af", af + ",astats=metadata=0:measure_overall=RMS_level", "-f", "null", "-"],
                       capture_output=True, text=True)
    vals = re.findall(r"RMS level dB: (-?[\d.]+|-inf)", p.stderr)
    return float(vals[-1]) if vals and vals[-1] != "-inf" else -120.0


class AudioMixTest(unittest.TestCase):
    def test_music_ducked_and_loudness_normalised(self):
        job = {"title": "Audio Mix Test", "style": "luxury_business", "script": SCRIPT,
               "music": "ambient/nova_ambient_pad.mp3", "output_name": "audio_mix_test", "overwrite": True,
               "tts_engines": ["edge"]}
        with mock.patch.object(tts, "_edge", side_effect=fake_edge):
            res = producer.produce(job, out_dir=OUTPUT_DIR / "_tests")
        self.assertEqual(res["status"], "ok", res.get("error"))
        video = Path(res["output"])
        lead = 0.35
        p = subprocess.run(["ffmpeg", "-v", "info", "-i", str(video), "-af", "ebur128=peak=true", "-f", "null", "-"],
                           capture_output=True, text=True)
        lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr)[-1])
        peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", p.stderr)[-1])

        music_af = ",".join(["lowpass=f=500"] * 4)  # pad fundamentals sit below 500 Hz; narration tone is 1.5 kHz
        speech_af = "bandpass=f=1500:w=200"
        marks = fake_edge.marks
        # inside words (narration sounding) vs the long pause at the end card (no narration)
        during = [band_rms(video, lead + a + 0.05, max(0.1, b - a - 0.1), music_af) for a, b, _ in marks[2:12]]
        speech = [band_rms(video, lead + a + 0.05, max(0.1, b - a - 0.1), speech_af) for a, b, _ in marks[2:12]]
        # music in the 1.6 s pauses after each sentence (skip the first 0.8 s while the ducker releases)
        pauses = [(b, marks[i + 1][0]) for i, (a, b, w) in enumerate(marks[:-1]) if marks[i + 1][0] - b > 1.0]
        after_vals = [band_rms(video, lead + b + 0.8, (nxt - b) - 0.85, music_af) for b, nxt in pauses]
        after = sum(after_vals) / len(after_vals)
        music_under_speech = sum(during) / len(during)
        speech_level = sum(speech) / len(speech)
        print("\nintegrated loudness %.1f LUFS, true peak %.1f dBFS" % (lufs, peak))
        print("music under narration %.1f dB | music with no narration %.1f dB | narration %.1f dB"
              % (music_under_speech, after, speech_level))
        print("ducking depth %.1f dB, narration above music by %.1f dB"
              % (after - music_under_speech, speech_level - music_under_speech))
        self.assertTrue(-16.5 <= lufs <= -12.0, lufs)
        self.assertLessEqual(peak, -0.5)
        self.assertGreater(after - music_under_speech, 6.0)          # music ducks under speech
        self.assertGreater(speech_level - music_under_speech, 15.0)  # speech always dominates


if __name__ == "__main__":
    unittest.main(verbosity=2)
