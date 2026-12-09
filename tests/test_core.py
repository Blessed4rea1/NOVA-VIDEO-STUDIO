"""Fast unit tests (no network, no rendering).  Run: python -m unittest discover -s tests -v"""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nova import captions, config, footage, producer, scenes, script_text, styles, tts  # noqa: E402


def timed_words(text, start=0.2, step=0.4):
    parsed = script_text.parse_script(text)
    marks, t = [], start
    for w in parsed.words:
        marks.append((t, t + step * 0.8, w.text.strip(".,!?")))
        t += step
    return parsed, marks


class ScriptTests(unittest.TestCase):
    def test_emphasis_markers_removed_from_speech(self):
        p = script_text.parse_script("Creators bring *real trust* to brands. Done")
        self.assertNotIn("*", p.speech)
        self.assertEqual([w.text for w in p.words if w.emphasis], ["real", "trust"])
        self.assertEqual(len(p.sentences), 2)
        self.assertTrue(p.sentences[-1].endswith("."))

    def test_empty_script_rejected(self):
        with self.assertRaises(ValueError):
            script_text.parse_script("   ")


class AlignmentTests(unittest.TestCase):
    def test_engine_timings_copied_exactly(self):
        parsed, marks = timed_words("Brands win with creators. Trust converts.")
        words = parsed.words
        matched = tts.align_marks(words, marks, 10)
        self.assertEqual(matched, len(words))
        for w, m in zip(words, marks):
            self.assertAlmostEqual(w.start, m[0])

    def test_numbers_spoken_as_several_words_are_interpolated(self):
        parsed = script_text.parse_script("In 2026 creators win.")
        marks = [(0.1, 0.3, "In"), (0.4, 0.6, "twenty"), (0.6, 0.8, "twenty"), (0.8, 1.0, "six"),
                 (1.1, 1.5, "creators"), (1.6, 1.9, "win")]
        tts.align_marks(parsed.words, marks, 3)
        starts = [w.start for w in parsed.words]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(0.3 <= parsed.words[1].start <= 1.1)
        self.assertAlmostEqual(parsed.words[2].start, 1.1)

    def test_estimated_timing_monotonic_and_bounded(self):
        parsed = script_text.parse_script("One two three, four five. Six seven eight nine.")
        tts.estimate_word_times(parsed.words, 0.2, 5.0)
        self.assertGreaterEqual(parsed.words[0].start, 0.2)
        self.assertLessEqual(parsed.words[-1].end, 5.0 + 1e-6)
        self.assertEqual([w.start for w in parsed.words], sorted(w.start for w in parsed.words))


class CaptionTests(unittest.TestCase):
    def setUp(self):
        self.parsed, marks = timed_words("Luxury brands are rethinking how they reach new audiences. "
                                         "Creators bring trust that advertising cannot buy.")
        tts.align_marks(self.parsed.words, marks, 20)

    def test_phrases_short_and_ordered(self):
        phrases = captions.build_phrases(self.parsed.words, max_words=3, max_chars=20, offset=0.35)
        self.assertTrue(all(len(p.words) <= 3 for p in phrases))
        for a, b in zip(phrases, phrases[1:]):
            self.assertLessEqual(a.end, b.start + 1e-6)  # no overlap
        # each phrase is on screen while its first word is spoken (offset applied)
        for p in phrases:
            self.assertAlmostEqual(p.start, p.words[0].start + 0.35, places=3)

    def test_srt_and_ass_files(self):
        phrases = captions.build_phrases(self.parsed.words, offset=0.35)
        with tempfile.TemporaryDirectory() as d:
            srt = captions.write_srt(phrases, Path(d) / "a.srt").read_text(encoding="utf-8")
            self.assertIn("00:00:00,", srt)
            self.assertIn("-->", srt)
            ass = captions.write_ass(phrases, Path(d) / "a.ass", mode="karaoke").read_text(encoding="utf-8")
            self.assertIn("PlayResY: 1920", ass)
            self.assertIn("&H0037AFD4", ass)  # brand gold in ASS BGR
            self.assertGreaterEqual(ass.count("Dialogue:"), sum(len(p.words) for p in phrases) - 2)

    def test_karaoke_highlight_window_matches_word_time(self):
        lead = 0.35
        phrases = captions.build_phrases(self.parsed.words, offset=lead, auto_emphasis=False)
        with tempfile.TemporaryDirectory() as d:
            ass = captions.write_ass(phrases, Path(d) / "a.ass", mode="karaoke").read_text(encoding="utf-8")
        events = [l for l in ass.splitlines() if l.startswith("Dialogue:")]

        def secs(ts):
            h, m, s = ts.split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)
        # word k is gold from its own start time (within 1 centisecond)
        starts = [secs(e.split(",")[1]) for e in events]
        word_starts = [w.start + lead for w in self.parsed.words]
        for ws in word_starts[1:]:
            self.assertTrue(any(abs(s - ws) <= 0.011 for s in starts), ws)


class SceneTests(unittest.TestCase):
    def test_scenes_cover_timeline_exactly(self):
        parsed, marks = timed_words("One short. " * 3 + "This is a much longer sentence that keeps going "
                                    "for quite a while so it must be split into parts.")
        tts.align_marks(parsed.words, marks, 30)
        end = 0.35 + parsed.words[-1].end + 0.7
        sc = scenes.plan_scenes(parsed.words, parsed.sentences, end, 0.35, 2.4, 5.5)
        self.assertAlmostEqual(sum(s.duration for s in sc), end, places=6)
        self.assertTrue(all(s.duration >= 2.0 for s in sc))
        self.assertTrue(all(s.duration <= 5.5 + 1e-6 for s in sc))


class StyleTests(unittest.TestCase):
    def test_eight_styles_load_with_brand_safe_settings(self):
        all_styles = styles.list_styles()
        ids = {s["id"] for s in all_styles}
        for needed in ["luxury_business", "faceless_educational", "motivational", "ai_technology",
                       "creator_economy", "influencer_marketing", "brand_promo", "cinematic_story"]:
            self.assertIn(needed, ids)
        for s in all_styles:
            self.assertTrue(s["voice"].startswith("en-GB-"))
            self.assertLessEqual(s["music_volume"], 0.25)
            self.assertTrue(styles.script_from_topic("test topic", s))

    def test_unknown_style_message(self):
        with self.assertRaises(ValueError):
            styles.get_style("nope")


class BatchFileTests(unittest.TestCase):
    def test_examples_parse(self):
        from nova.batch import load_batch
        name, defaults, videos = load_batch(ROOT / "batches" / "example_batch.json")
        self.assertGreaterEqual(len(videos), 5)
        name, defaults, videos = load_batch(ROOT / "batches" / "example_batch.csv")
        self.assertEqual(len(videos), 3)  # the row with enabled=no is skipped


class SecretTests(unittest.TestCase):
    def test_mask_never_reveals(self):
        self.assertEqual(config.mask("abc123secret"), "set")
        self.assertEqual(config.mask(None), "not set")

    def test_pixabay_errors_redact_key(self):
        from nova import pixabay
        key = "SECRETKEY12345"

        class Boom(Exception):
            pass

        def fake_get(*a, **k):
            raise Boom("HTTPSConnectionPool url=/api/videos/?key=%s&q=x" % key)
        with mock.patch("requests.get", side_effect=fake_get), mock.patch("time.sleep"):
            with self.assertRaises(pixabay.PixabayError) as ctx:
                pixabay.search("x", key)
        self.assertNotIn(key, str(ctx.exception))

    def test_gitignore_protects_env(self):
        lines = [l.strip() for l in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
        self.assertIn(".env", lines)


class PixabayTests(unittest.TestCase):
    def test_rendition_respects_size_and_height(self):
        from nova.pixabay import _pick_rendition
        hit = {"videos": {"large": {"url": "u1", "width": 3840, "height": 2160, "size": 200_000_000},
                          "medium": {"url": "u2", "width": 1920, "height": 1080, "size": 20_000_000},
                          "small": {"url": "u3", "width": 640, "height": 360, "size": 2_000_000}}}
        pick = _pick_rendition(hit, ["large", "medium"], 60 * 1024 * 1024, 720)
        self.assertEqual(pick["url"], "u2")


class AIProviderTests(unittest.TestCase):
    def test_disabled_by_default(self):
        from nova.ai_providers import get_provider
        self.assertIsNone(get_provider(config.DEFAULT_SETTINGS))

    def test_refuses_without_paid_acknowledgement(self):
        from nova.ai_providers import AIProviderError
        from nova.ai_providers.replicate import ReplicateProvider
        p = ReplicateProvider({"model": "owner/model"}, allow_paid=False)
        with self.assertRaises(AIProviderError):
            p.check_ready()

    def test_replicate_flow_with_mocked_http(self):
        from nova.ai_providers.replicate import ReplicateProvider

        class R:
            def __init__(self, data, code=201):
                self._d, self.status_code, self.text = data, code, json.dumps(data)

            def json(self):
                return self._d
        p = ReplicateProvider({"model": "owner/model"}, allow_paid=True)
        with mock.patch.object(ReplicateProvider, "api_key", return_value="tok"), \
                mock.patch("requests.post", return_value=R({"status": "starting", "urls": {"get": "g"}})), \
                mock.patch("requests.get", return_value=R({"status": "succeeded", "output": ["https://x/v.mp4"]}, 200)), \
                mock.patch("time.sleep"):
            self.assertEqual(p._run({"prompt": "p"}), "https://x/v.mp4")


if __name__ == "__main__":
    unittest.main()


class FootageSearchTests(unittest.TestCase):
    BRAND = {"name": "NOVA LINKS", "website": "novalinksmedia.com", "handle": ""}

    def _job(self, topic, script="Creators turn attention into brand deals.", keywords=None):
        return {"topic": topic, "script": script, "keywords": keywords or [],
                "style": styles.get_style("influencer_marketing")}

    def test_brand_name_is_not_searched(self):
        q = producer.search_queries(self._job("Nova Links Media"), self.BRAND)
        self.assertTrue(q)
        self.assertNotIn("nova", q[0])
        self.assertNotIn("links", q[0])
        self.assertIn("creators", q[0])  # borrowed from the script

    def test_topic_keywords_first_then_style_terms(self):
        job = self._job("influencer marketing for restaurants")
        q = producer.search_queries(job, self.BRAND)
        self.assertEqual(q[0], "influencer marketing restaurants")
        self.assertEqual(q[1:], job["style"]["search_terms"][:3])

    def test_blocked_tags_match_inside_multiword_tags(self):
        blocked = {"facebook", "logo"}
        self.assertTrue(footage.has_blocked_tag(["social media", "facebook app"], blocked))
        self.assertTrue(footage.has_blocked_tag(["Logo"], blocked))
        self.assertFalse(footage.has_blocked_tag(["business meeting", "office"], blocked))

    def test_default_settings_block_platform_logos(self):
        tags = set(config.DEFAULT_SETTINGS["footage"]["blocked_tags"])
        self.assertTrue({"facebook", "instagram", "logo"} <= tags)
