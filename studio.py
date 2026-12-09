"""NOVA VIDEO STUDIO - command line.

Run without arguments for an interactive menu, or use commands:

  python studio.py make --topic "Why brands need creators" --style influencer_marketing
  python studio.py make --script-file scripts_in\\my_script.txt --style luxury_business --count 3
  python studio.py batch batches\\example_batch.json
  python studio.py download --topic "luxury office" --category business --count 6
  python studio.py dashboard
  python studio.py selftest --render
  python studio.py styles | voices | library | providers
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("NOVA VIDEO STUDIO needs Python 3.9 or newer.")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nova.config import BATCHES_DIR, OUTPUT_DIR, ROOT, ensure_dirs, rel  # noqa: E402
from nova.utils import LOG, setup_logging  # noqa: E402


def _bar(stage: str, frac: float, msg: str) -> None:
    width = 28
    filled = int(width * max(0.0, min(1.0, frac)))
    sys.stdout.write("\r  [%s%s] %3d%%  %-40s" % ("#" * filled, "." * (width - filled), int(frac * 100), msg[:40]))
    sys.stdout.flush()
    if stage in ("done", "failed"):
        sys.stdout.write("\n")


def cmd_make(args) -> int:
    from nova.batch import run_batch
    from nova.producer import produce

    script = args.script or ""
    if args.script_file:
        script = Path(args.script_file).read_text(encoding="utf-8")
    if not script and not args.topic:
        print("Give --topic and/or --script / --script-file")
        return 2
    base = {"title": args.title or args.topic, "topic": args.topic, "script": script, "style": args.style,
            "voice": args.voice, "music": args.music, "category": args.category, "cta": args.cta,
            "keywords": args.keywords}
    if args.test_voice:
        base["tts_engines"] = ["test_silent"]
    if args.count <= 1:
        res = produce(base, progress=_bar)
        _print_result(res)
        return 0 if res["status"] == "ok" else 1
    jobs = []
    for i in range(args.count):
        j = dict(base, variant=i)
        j["title"] = "%s" % (base["title"] or "Video")
        j["output_name"] = "%02d_%s" % (i + 1, (base["title"] or "video"))
        jobs.append(j)
    summary = run_batch(jobs, batch_name=args.title or args.topic or "variants",
                        progress=lambda i, n, label, f, m: _bar("render", f, "(%d/%d) %s" % (i + 1, n, m)))
    print("\nFinished: %d ok, %d failed. Folder: %s" % (summary["succeeded"], summary["failed"], summary["folder"]))
    return 0 if summary["failed"] == 0 else 1


def _print_result(res: dict) -> None:
    if res["status"] == "ok":
        print("\nVideo ready: %s  (%.1fs, %.1f MB)" % (res["output"], res["duration"], res["size_mb"]))
        print("Captions:    %s" % res["srt"])
    else:
        print("\nVideo FAILED: %s" % res.get("error"))
    for w in res.get("warnings", []):
        print("  note: %s" % w)


def cmd_batch(args) -> int:
    from nova.batch import run_batch_file

    summary = run_batch_file(Path(args.file), progress=lambda i, n, label, f, m: _bar(
        "render", f, "(%d/%d) %s" % (i + 1, n, m)), limit=args.limit)
    print("\nBatch finished: %d ok, %d failed." % (summary["succeeded"], summary["failed"]))
    print("Summary: %s" % (Path(summary["folder"]) / "production_summary.md"))
    return 0 if summary["failed"] == 0 else 1


def cmd_download(args) -> int:
    from nova.pixabay import PixabayError, download_topic

    try:
        report = download_topic(args.topic, args.category, args.count, args.max_mb)
    except PixabayError as exc:
        print("Download failed: %s" % exc)
        return 1
    print("Downloaded %d new clip(s) into assets/footage/%s (skipped %d already present/unsuitable)."
          % (len(report["downloaded"]), report["category"], report["skipped_existing_or_unsuitable"]))
    return 0


def cmd_styles(_args) -> int:
    from nova.styles import list_styles

    for s in list_styles():
        print("  %-22s %s - %s" % (s["id"], s["name"], s["description"]))
    return 0


def cmd_voices(args) -> int:
    from nova.tts import BRITISH_VOICES, list_edge_voices

    if args.all:
        for v in list_edge_voices():
            print("  %-28s %s %s" % (v["ShortName"], v.get("Locale"), v.get("Gender", "")))
    else:
        for k, v in BRITISH_VOICES.items():
            print("  %-22s %s" % (k, v))
    return 0


def cmd_library(_args) -> int:
    from nova.footage import library_summary

    counts = library_summary()
    for cat, n in sorted(counts.items()):
        print("  %-14s %d clip(s)" % (cat, n))
    if not counts:
        print("  (empty)")
    return 0


def cmd_exclude(args) -> int:
    from nova.footage import exclude_clip

    matched = exclude_clip(args.name, args.reason)
    if not matched:
        print("No footage file name contains '%s'. Run 'python studio.py library' to see clips." % args.name)
        return 1
    for f in matched:
        print("  Excluded: %s" % f)
    print("These clips will no longer be used. Delete the files too if you want the disk space back.")
    return 0


def cmd_providers(_args) -> int:
    from nova.ai_providers import provider_status
    from nova.config import load_settings

    for row in provider_status(load_settings()):
        print("  %-10s key: %-8s model: %-30s selected: %-5s  %s" % (
            row["provider"], row["key"], row["model"], row["selected"], row["notes"]))
    print("  AI video is %s." % ("ENABLED" if load_settings()["ai_video"]["enabled"] else "disabled (default)"))
    return 0


def cmd_selftest(args) -> int:
    from nova.selftest import run_checks

    ok, lines = run_checks(render_test=args.render, online_tts=not args.offline)
    print("\n".join(lines))
    return 0 if ok else 1


def cmd_dashboard(args) -> int:
    from nova.dashboard import serve

    serve(port=args.port, open_browser=not args.no_browser)
    return 0


def interactive() -> int:
    from nova.producer import produce
    from nova.styles import list_styles
    from nova.tts import BRITISH_VOICES

    print("\n  NOVA VIDEO STUDIO\n  =================")
    print("  1) Make a video   2) Run a batch file   3) Open dashboard   4) Self-test   5) Quit")
    choice = input("  Choose: ").strip()
    if choice == "2":
        files = sorted(list(BATCHES_DIR.glob("*.json")) + list(BATCHES_DIR.glob("*.csv")))
        for i, f in enumerate(files, 1):
            print("   %d) %s" % (i, f.name))
        pick = input("  Batch number or path: ").strip()
        path = files[int(pick) - 1] if pick.isdigit() and 0 < int(pick) <= len(files) else Path(pick)
        return cmd_batch(argparse.Namespace(file=str(path), limit=0))
    if choice == "3":
        return cmd_dashboard(argparse.Namespace(port=8765, no_browser=False))
    if choice == "4":
        return cmd_selftest(argparse.Namespace(render=True, offline=False))
    if choice != "1":
        return 0
    topic = input("  Topic: ").strip()
    print("  Script: paste it and finish with an empty line, or leave empty to use the style template")
    lines = []
    while True:
        line = input()
        if not line.strip():
            break
        lines.append(line)
    styles = list_styles()
    for i, s in enumerate(styles, 1):
        print("   %d) %s" % (i, s["name"]))
    st = input("  Style number [1]: ").strip() or "1"
    style = styles[int(st) - 1]["id"] if st.isdigit() and 0 < int(st) <= len(styles) else st
    voices = list(BRITISH_VOICES)
    for i, v in enumerate(voices, 1):
        print("   %d) %s" % (i, BRITISH_VOICES[v]))
    vv = input("  Voice number [style default]: ").strip()
    voice = voices[int(vv) - 1] if vv.isdigit() and 0 < int(vv) <= len(voices) else None
    count = input("  How many videos [1]: ").strip()
    ns = argparse.Namespace(topic=topic, script="\n".join(lines), script_file=None, style=style, voice=voice,
                            count=int(count) if count.isdigit() else 1, music="auto", category=None, cta=None,
                            title=topic, keywords=None, test_voice=False)
    return cmd_make(ns)


def main(argv=None) -> int:
    ensure_dirs()
    p = argparse.ArgumentParser(prog="studio.py", description="NOVA VIDEO STUDIO")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd")

    m = sub.add_parser("make", help="make one or more videos")
    m.add_argument("--topic", default="")
    m.add_argument("--title", default="")
    m.add_argument("--script", default="")
    m.add_argument("--script-file")
    m.add_argument("--style", default="luxury_business")
    m.add_argument("--voice")
    m.add_argument("--count", type=int, default=1)
    m.add_argument("--music", default="auto", help="auto, none or a file in assets/music")
    m.add_argument("--category", help="preferred footage category")
    m.add_argument("--keywords", help="comma-separated footage keywords")
    m.add_argument("--cta")
    m.add_argument("--test-voice", action="store_true", help="placeholder audio (testing only)")
    m.set_defaults(func=cmd_make)

    b = sub.add_parser("batch", help="produce every video in a JSON/CSV file")
    b.add_argument("file")
    b.add_argument("--limit", type=int, default=0)
    b.set_defaults(func=cmd_batch)

    d = sub.add_parser("download", help="download Pixabay footage for a topic")
    d.add_argument("--topic", required=True)
    d.add_argument("--category", default="business")
    d.add_argument("--count", type=int, default=6)
    d.add_argument("--max-mb", type=float, default=None)
    d.set_defaults(func=cmd_download)

    sub.add_parser("styles").set_defaults(func=cmd_styles)
    v = sub.add_parser("voices")
    v.add_argument("--all", action="store_true")
    v.set_defaults(func=cmd_voices)
    sub.add_parser("library").set_defaults(func=cmd_library)
    x = sub.add_parser("exclude", help="never use a footage clip again (part of its file name)")
    x.add_argument("name")
    x.add_argument("--reason", default="excluded by user")
    x.set_defaults(func=cmd_exclude)
    sub.add_parser("providers").set_defaults(func=cmd_providers)
    s = sub.add_parser("selftest")
    s.add_argument("--render", action="store_true")
    s.add_argument("--offline", action="store_true")
    s.set_defaults(func=cmd_selftest)
    db = sub.add_parser("dashboard")
    db.add_argument("--port", type=int, default=8765)
    db.add_argument("--no-browser", action="store_true")
    db.set_defaults(func=cmd_dashboard)

    args = p.parse_args(argv)
    setup_logging(OUTPUT_DIR / "studio.log", verbose=args.verbose)
    if not args.cmd:
        return interactive()
    return args.func(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(130)
