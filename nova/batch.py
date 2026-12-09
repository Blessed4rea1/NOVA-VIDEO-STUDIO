"""Batch production from JSON or CSV.

JSON format
  {
    "batch_name": "december_campaign",
    "defaults": {"style": "luxury_business", "voice": "en-GB-SoniaNeural", "music": "auto"},
    "videos": [
      {"title": "...", "topic": "...", "script": "...", "style": "...", ...},
      ...
    ]
  }
CSV format: header row with any of
  title, topic, script, script_file, style, voice, rate, category, keywords, music, cta, cta_sub, output_name
Rows with enabled = no/false/0 are skipped.
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import OUTPUT_DIR, ROOT, rel
from .producer import produce
from .utils import LOG, human_seconds, remove_handler, setup_logging, slugify, write_json

BatchProgress = Callable[[int, int, str, float, str], None]


def load_batch(path: Path) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]]]:
    if not path.exists():
        raise FileNotFoundError("Batch file not found: %s" % path)
    if path.suffix.lower() == ".json":
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            data = {"videos": data}
        videos = data.get("videos") or []
        defaults = data.get("defaults") or {}
        name = data.get("batch_name") or path.stem
    elif path.suffix.lower() == ".csv":
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            videos = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                      for row in csv.DictReader(fh)]
        defaults, name = {}, path.stem
    else:
        raise ValueError("Batch file must be .json or .csv")
    videos = [v for v in videos if str(v.get("enabled", "yes")).lower() not in ("no", "false", "0")]
    if not videos:
        raise ValueError("The batch file contains no videos.")
    return name, defaults, videos


def run_batch(videos: List[Dict[str, Any]], defaults: Optional[Dict[str, Any]] = None,
              batch_name: str = "batch", progress: Optional[BatchProgress] = None,
              stop_flag: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = OUTPUT_DIR / ("batch_%s_%s" % (slugify(batch_name, 40), stamp))
    out_dir.mkdir(parents=True, exist_ok=True)
    handler = setup_logging(out_dir / "production.log")
    LOG.info("Batch '%s': %d video(s) -> %s", batch_name, len(videos), rel(out_dir))
    results = []
    started = time.time()
    total = len(videos)
    for i, job in enumerate(videos):
        if stop_flag and stop_flag():
            results.append({"status": "cancelled", "title": job.get("title") or job.get("topic", "")})
            continue
        label = job.get("title") or job.get("topic") or "video %d" % (i + 1)
        LOG.info("(%d/%d) %s", i + 1, total, label)

        def cb(stage, frac, msg, _i=i, _label=label):
            if progress:
                if getattr(progress, "wants_stage", False):
                    progress(_i, total, _label, frac, msg, stage)
                else:
                    progress(_i, total, _label, frac, msg)

        job = dict(job)
        job.setdefault("output_name", "%02d_%s" % (i + 1, slugify(label, 50)))
        res = produce(job, defaults, cb, out_dir=out_dir)
        res["index"] = i + 1
        results.append(res)
        if res["status"] == "ok":
            LOG.info("  OK  %s (%.1fs video, %s)", Path(res["output"]).name, res["duration"],
                     human_seconds(res["seconds_taken"]))
        write_summary(out_dir, batch_name, results, started, total)
    summary = write_summary(out_dir, batch_name, results, started, total)
    LOG.info("Batch finished: %d ok, %d failed in %s. Summary: %s", summary["succeeded"], summary["failed"],
             human_seconds(summary["seconds_taken"]), rel(out_dir / "production_summary.md"))
    remove_handler(handler)
    return summary


def write_summary(out_dir: Path, batch_name: str, results: List[dict], started: float, total: int) -> Dict[str, Any]:
    ok = [r for r in results if r.get("status") == "ok"]
    failed = [r for r in results if r.get("status") == "failed"]
    summary = {"batch_name": batch_name, "folder": str(out_dir), "requested": total,
               "completed": len(results), "succeeded": len(ok), "failed": len(failed),
               "seconds_taken": round(time.time() - started, 1), "videos": results,
               "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    write_json(out_dir / "production_summary.json", summary)
    with open(out_dir / "production_summary.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["#", "status", "title", "style", "voice", "duration_s", "file", "music", "warnings", "error"])
        for r in results:
            w.writerow([r.get("index", ""), r.get("status"), r.get("title"), r.get("style", ""), r.get("voice", ""),
                        r.get("duration", ""), Path(r["output"]).name if r.get("output") else "",
                        r.get("music", ""), " | ".join(r.get("warnings", [])), r.get("error", "")])
    lines = ["# Production summary: %s" % batch_name, "",
             "* Requested: %d  |  Succeeded: %d  |  Failed: %d" % (total, len(ok), len(failed)),
             "* Time: %s" % human_seconds(summary["seconds_taken"]), "* Folder: `%s`" % out_dir, "",
             "| # | Status | Title | Style | Length | File |", "|---|---|---|---|---|---|"]
    for r in results:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            r.get("index", ""), "OK" if r.get("status") == "ok" else r.get("status", "").upper(),
            str(r.get("title", "")).replace("|", "/"), r.get("style", ""),
            ("%.1fs" % r["duration"]) if r.get("duration") else "",
            Path(r["output"]).name if r.get("output") else ""))
    if failed:
        lines += ["", "## Failures", ""]
        for r in failed:
            lines.append("* **%s**: %s" % (r.get("title"), str(r.get("error", "")).splitlines()[0][:300]))
    warn = [(r.get("title"), w) for r in results for w in r.get("warnings", [])]
    if warn:
        lines += ["", "## Warnings", ""] + ["* %s: %s" % (t, w) for t, w in warn]
    (out_dir / "production_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def run_batch_file(path: Path, progress: Optional[BatchProgress] = None, limit: int = 0) -> Dict[str, Any]:
    if not path.is_absolute() and not path.exists():
        path = ROOT / path
    name, defaults, videos = load_batch(path)
    if limit:
        videos = videos[:limit]
    return run_batch(videos, defaults, name, progress)
