"""Lightweight local dashboard (standard library only).

python studio.py dashboard  ->  http://127.0.0.1:8765
Listens on 127.0.0.1 only, so it is not reachable from other computers.
"""
from __future__ import annotations

import json
import mimetypes
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict
from urllib.parse import unquote, urlparse

from .config import BATCHES_DIR, MUSIC_DIR, OUTPUT_DIR, ROOT, load_settings, pixabay_key
from .utils import LOG, list_files

WEB_DIR = Path(__file__).resolve().parent / "web"
JOBS: Dict[str, Dict[str, Any]] = {}
JOB_QUEUE: "queue.Queue[str]" = queue.Queue()
LOCK = threading.Lock()


def _new_job(kind: str, label: str, payload: dict) -> dict:
    job = {"id": uuid.uuid4().hex[:10], "kind": kind, "label": label, "payload": payload, "state": "queued",
           "progress": 0.0, "message": "Waiting", "current": "", "results": [], "created": time.time(),
           "cancel": False, "summary": None}
    with LOCK:
        JOBS[job["id"]] = job
    JOB_QUEUE.put(job["id"])
    return job


def _worker() -> None:
    from .batch import load_batch, run_batch
    from .pixabay import download_topic

    while True:
        job_id = JOB_QUEUE.get()
        job = JOBS.get(job_id)
        if not job or job["cancel"]:
            continue
        job["state"] = "running"
        p = job["payload"]
        try:
            if job["kind"] == "download":
                job["message"] = "Downloading footage"
                rep = download_topic(p["topic"], p.get("category", "business"), int(p.get("count", 6)))
                job["summary"] = rep
                job["message"] = "Downloaded %d clip(s)" % len(rep["downloaded"])
            else:
                if job["kind"] == "batch":
                    path = (BATCHES_DIR / Path(p["file"]).name)
                    name, defaults, videos = load_batch(path)
                else:
                    name, defaults, videos = p.get("title") or p.get("topic") or "dashboard", {}, p["videos"]

                def prog(i, n, label, frac, msg, _job=job):
                    _job["progress"] = (i + frac) / n
                    _job["current"] = "%d/%d  %s" % (i + 1, n, label)
                    _job["message"] = msg

                summary = run_batch(videos, defaults, name, prog, stop_flag=lambda: job["cancel"])
                job["summary"] = {k: summary[k] for k in ("folder", "succeeded", "failed", "requested")}
                job["results"] = [{"title": r.get("title"), "status": r.get("status"), "error": r.get("error", ""),
                                   "output": _media_url(r.get("output")), "warnings": r.get("warnings", [])}
                                  for r in summary["videos"]]
                job["message"] = "%d ok, %d failed" % (summary["succeeded"], summary["failed"])
            job["state"] = "cancelled" if job["cancel"] else "done"
            job["progress"] = 1.0
        except Exception as exc:
            job["state"] = "failed"
            job["message"] = str(exc)[:300]
            LOG.exception("Dashboard job failed")


def _media_url(path) -> str:
    if not path:
        return ""
    try:
        return "/media/" + Path(path).resolve().relative_to(OUTPUT_DIR.resolve()).as_posix()
    except ValueError:
        return ""


def _info() -> dict:
    from .footage import library_summary
    from .styles import list_styles
    from .tts import BRITISH_VOICES

    settings = load_settings()
    return {
        "styles": [{"id": s["id"], "name": s["name"], "description": s["description"], "voice": s["voice"]}
                   for s in list_styles()],
        "voices": [{"id": k, "name": v} for k, v in BRITISH_VOICES.items()],
        "library": library_summary(),
        "music": [p.relative_to(MUSIC_DIR).as_posix() for p in list_files(MUSIC_DIR, [".mp3", ".wav", ".m4a", ".ogg"])],
        "batches": sorted(p.name for p in BATCHES_DIR.glob("*") if p.suffix.lower() in (".json", ".csv")),
        "pixabay_key": bool(pixabay_key()),
        "ai_video": {k: settings["ai_video"].get(k) for k in ("enabled", "provider", "allow_paid_usage")},
        "output_dir": str(OUTPUT_DIR),
    }


def _outputs(limit: int = 60) -> list:
    vids = [p for p in OUTPUT_DIR.rglob("*.mp4") if "_work" not in p.parts]
    vids.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in vids[:limit]:
        out.append({"name": p.name, "folder": p.parent.relative_to(OUTPUT_DIR).as_posix() if p.parent != OUTPUT_DIR else "",
                    "url": _media_url(p), "size_mb": round(p.stat().st_size / 1e6, 1),
                    "thumb": _media_url(p.with_suffix(".jpg")) if p.with_suffix(".jpg").exists() else "",
                    "srt": _media_url(p.with_suffix(".srt")) if p.with_suffix(".srt").exists() else "",
                    "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))})
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "NovaStudio/2"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 2_000_000:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._file(WEB_DIR / "index.html")
        if path == "/api/info":
            return self._json(_info())
        if path == "/api/jobs":
            with LOCK:
                jobs = sorted(JOBS.values(), key=lambda j: j["created"], reverse=True)[:30]
                return self._json([{k: v for k, v in j.items() if k != "payload"} for j in jobs])
        if path == "/api/outputs":
            return self._json(_outputs())
        if path.startswith("/media/"):
            target = (OUTPUT_DIR / unquote(path[len("/media/"):])).resolve()
            if OUTPUT_DIR.resolve() not in target.parents or not target.is_file():
                return self._json({"error": "not found"}, 404)
            return self._file(target)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self._body()
            if path == "/api/produce":
                count = max(1, min(int(data.get("count") or 1), 30))
                base = {k: data.get(k) for k in ("title", "topic", "script", "style", "voice", "music",
                                                   "category", "cta", "keywords")}
                if not (base.get("script") or "").strip() and not (base.get("topic") or "").strip():
                    return self._json({"error": "Enter a topic or a script."}, 400)
                if not base.get("title"):
                    base["title"] = base.get("topic") or (base.get("script") or "Video").split(".")[0][:60]
                videos = [dict(base, variant=i) for i in range(count)]
                job = _new_job("produce", "%s x%d" % (base["title"], count), {"title": base["title"], "videos": videos})
                return self._json({"id": job["id"]})
            if path == "/api/batch":
                name = Path(str(data.get("file", ""))).name
                if not (BATCHES_DIR / name).exists():
                    return self._json({"error": "batch file not found"}, 400)
                job = _new_job("batch", name, {"file": name})
                return self._json({"id": job["id"]})
            if path == "/api/download":
                if not data.get("topic"):
                    return self._json({"error": "Enter a search topic."}, 400)
                job = _new_job("download", "Footage: %s" % data["topic"], data)
                return self._json({"id": job["id"]})
            if path == "/api/cancel":
                job = JOBS.get(str(data.get("id")))
                if job:
                    job["cancel"] = True
                    job["message"] = "Cancelling after the current video"
                return self._json({"ok": bool(job)})
            if path == "/api/open":
                folder = (OUTPUT_DIR / str(data.get("folder", ""))).resolve()
                if folder != OUTPUT_DIR.resolve() and OUTPUT_DIR.resolve() not in folder.parents:
                    return self._json({"error": "invalid folder"}, 400)
                if sys.platform == "win32":
                    os.startfile(str(folder))  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(folder)])
                return self._json({"ok": True, "folder": str(folder)})
        except Exception as exc:
            return self._json({"error": str(exc)[:300]}, 400)
        return self._json({"error": "not found"}, 404)

    def _file(self, path: Path):
        if not path.exists():
            return self._json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else max(0, size - int(b))
            end = int(b) if (a and b) else size - 1
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = fh.read(min(1 << 16, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def serve(port: int = 8765, open_browser: bool = True) -> None:
    threading.Thread(target=_worker, daemon=True).start()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d" % port
    print("NOVA VIDEO STUDIO dashboard running at %s  (press Ctrl+C to stop)" % url)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
    finally:
        httpd.server_close()
