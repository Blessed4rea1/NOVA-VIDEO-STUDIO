"""Dashboard end-to-end test: the real HTTP server, the real worker, a real render.

The speech engine is the same timed stand-in as test_sync_e2e.py, so no internet is needed.
Checks: /api/info, style and end-card previews, music and font serving, input validation,
duplicate-submission protection, a 720x1280 draft production through /api/produce with live
progress stages, and the finished files served back through /media.
Run: python tests/test_dashboard_e2e.py   (about a minute)
"""
import json
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from nova import dashboard, tts  # noqa: E402
from nova.config import OUTPUT_DIR  # noqa: E402
from test_sync_e2e import fake_edge  # noqa: E402

SCRIPT = "Luxury brands need *trust*. Creators earn it every day. NOVA LINKS connects them."


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DashboardE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patch = mock.patch.object(tts, "_edge", side_effect=fake_edge)
        cls.patch.start()
        cls.port = free_port()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", cls.port), dashboard.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        threading.Thread(target=dashboard._worker, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.patch.stop()

    def get(self, path):
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path), timeout=60) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()

    def post(self, path, body):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_1_page_info_and_previews(self):
        status, ctype, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Start production", body)
        _, _, raw = self.get("/api/info")
        info = json.loads(raw)
        self.assertEqual(len(info["styles"]), 8)
        self.assertTrue(set(info["platforms"]) >= {"tiktok", "reels", "shorts", "linkedin"})
        self.assertIn("720x1280", info["resolutions"])
        for s in info["styles"][:2]:
            status, ctype, img = self.get(s["preview"])
            self.assertEqual((status, ctype), (200, "image/jpeg"))
            self.assertGreater(len(img), 5000)
        status, ctype, img = self.get("/api/preview/endcard.jpg?cta=Book%20a%20call&sub=Today")
        self.assertEqual((status, ctype), (200, "image/jpeg"))
        status, ctype, _ = self.get("/fonts/Montserrat-Bold.ttf")
        self.assertEqual(status, 200)
        if info["music"]:
            status, ctype, _ = self.get("/music/" + info["music"][0])
            self.assertEqual(status, 200)

    def test_2_validation_and_path_safety(self):
        cases = [({}, "script"), ({"topic": "x", "style": "nope"}, "style"), ({"topic": "x", "count": 50}, "between"),
                 ({"topic": "x", "resolution": "4096x4096"}, "resolution"), ({"topic": "x", "rate": 99}, "speed"),
                 ({"topic": "x", "music": "../../.env"}, "not found"), ({"topic": "x", "ai_scenes": 1}, "AI")]
        for body, word in cases:
            status, data = self.post("/api/produce", body)
            self.assertEqual(status, 400, body)
            self.assertIn(word.lower(), data["error"].lower(), body)
        for path in ("/music/../.env", "/fonts/../../.env", "/media/../.env", "/api/preview/style/zzz.jpg"):
            with self.assertRaises(urllib.error.HTTPError):
                self.get(path)
        status, data = self.post("/api/voice_preview", {"voice": "en-US-Nobody"})
        self.assertEqual(status, 400)

    def test_3_produce_with_progress_and_duplicate_protection(self):
        body = {"campaign": "Dashboard Test", "title": "Dashboard Test", "script": SCRIPT, "style": "ai_technology",
                "voice": "en-GB-RyanNeural", "rate": 4, "pitch": -2, "music": "auto", "music_volume": 0.2,
                "platform": "tiktok", "target_seconds": 15, "resolution": "720x1280", "quality": "draft",
                "count": 1, "cta": "Book a call", "cta_sub": "novalinksmedia.com", "auto_download": False,
                "tts_engines": ["edge"], "request_id": "test-request-1"}
        status, first = self.post("/api/produce", body)
        self.assertEqual(status, 200, first)
        status, again = self.post("/api/produce", body)                       # same request id
        self.assertEqual((again["id"], again.get("duplicate")), (first["id"], True))
        status, again = self.post("/api/produce", dict(body, request_id="other"))  # same settings, still running
        self.assertEqual((again["id"], again.get("duplicate")), (first["id"], True))

        stages, deadline, job = set(), time.time() + 600, None
        while time.time() < deadline:
            _, _, raw = self.get("/api/jobs")
            job = next(j for j in json.loads(raw) if j["id"] == first["id"])
            stages.add(job.get("stage"))
            if job["state"] in ("done", "failed", "cancelled"):
                break
            time.sleep(0.3)
        self.assertEqual(job["state"], "done", job)
        self.assertTrue({"narration", "render"} <= stages, stages)
        res = job["results"][0]
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual(res["name"], "dashboard_test_tiktok.mp4")
        self.assertEqual(res["resolution"], "720x1280")
        for key in ("output", "srt", "thumb", "voiceover"):
            status, _, data = self.get(res[key])
            self.assertEqual(status, 200, key)
            self.assertGreater(len(data), 100, key)
        video = OUTPUT_DIR / res["output"][len("/media/"):]
        probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)],
                                          capture_output=True, text=True).stdout)
        v = next(s for s in probe["streams"] if s["codec_type"] == "video")
        self.assertEqual((v["width"], v["height"]), (720, 1280))
        report = json.loads(video.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual((report["platform"], report["resolution"], report["quality"]), ("tiktok", "720x1280", "draft"))
        print("\n  rendered %s: %.1fs, %s, stages seen %s" % (res["name"], res["duration"], res["resolution"],
                                                            sorted(s for s in stages if s)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
