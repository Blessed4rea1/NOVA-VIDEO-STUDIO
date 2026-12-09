# NOVA VIDEO STUDIO

**An automated pipeline that turns a script or topic into a finished, branded 9:16 video for TikTok, Instagram Reels and YouTube Shorts.**

It handles narration, stock footage, word-timed animated captions, music ducking, transitions, title and end cards, and batch production. Everything runs on an ordinary laptop with Python and FFmpeg, with no GPU or local AI models.

Built for [NOVA LINKS](https://novalinksmedia.com), a UK influencer-marketing agency, to produce faceless marketing content at scale.

![Title card, karaoke captions and end card from a rendered video](docs/images/preview.png)

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-0B1730)
![FFmpeg](https://img.shields.io/badge/FFmpeg-6%2B-D4AF37)
![License](https://img.shields.io/badge/license-MIT-0B1730)

---

![The production workspace with a finished render in the monitor](docs/images/workspace.png)

## What it does

```text
script / topic ─► narration (Edge-TTS, word timings) ─► scenes cut on sentence boundaries
                                                       │
     Pixabay search ◄── keyword extraction ◄───────────┘
          │
          ▼
  footage library ─► clip scoring + trimming ─► one FFmpeg filter graph ─► MP4 + SRT + thumbnail + JSON report
                                                (grade, Ken Burns, xfade,
                                                 ASS karaoke captions,
                                                 sidechain-ducked music,
                                                 loudness normalisation)
```

| | |
|---|---|
| **Output** | 1080×1920, 30 fps, H.264 High + AAC 48 kHz, `+faststart` |
| **Audio** | narration about -15 LUFS integrated with a true-peak limit; music ducks about 12 dB under speech |
| **Captions** | 2–4 word phrases, gold karaoke highlight synced to each spoken word (measured mean error 22 ms) |
| **Per video** | `.mp4`, `.srt`, voiceover track, `.jpg` thumbnail, `.json` report (clips used, licence links, checks) |
| **Batch** | JSON/CSV in, one folder out with `production_summary.md/.csv/.json`. A failed item never stops the batch. |
| **Styles** | 8 JSON templates (voice, pacing, transitions, colour grade, caption mode, music mood, CTA) |
| **Interfaces** | CLI, interactive menu, and a local production workspace in the browser (standard library HTTP server) |

## Engineering highlights

- **One-pass render.** Every scene, overlay, caption and audio stream goes through a single generated FFmpeg `filter_complex` graph (`nova/render.py`). That avoids intermediate re-encodes and generation loss, and keeps a 30-second video at about 2 minutes on a 2013 dual-core i7.
- **Word-level sync.** Edge-TTS `WordBoundary` events are aligned to the cleaned script text, including numbers spoken as several words (`nova/tts.py`). If an engine gives no timings, they are estimated, and the alignment code keeps them monotonic and inside the audio length.
- **Broadcast-style mix.** A high-pass filter and compressor clean up the voice, a measured EBU R128 gain brings it to target loudness, and the music is sidechain-compressed under the narration before a final limiter.
- **Relevance-ranked footage.** Clips are scored on sentence keywords, topic keywords, style keywords and category, with penalties for reuse and back-to-back repeats (`nova/footage.py`). Search queries leave out the brand name, and clips tagged with third-party logos or platforms are never downloaded or used.
- **Safe by default.** API keys are read only from `.env` and redacted from every error message. Paid AI-video providers stay off unless you explicitly allow paid usage. Each output is fully decoded and checked before it is reported as OK.
- **Production workspace.** A browser studio with eight guided steps: campaign, script editor with gold-emphasis preview and `.txt` drag-and-drop, style cards previewed by the engine's own graphics code, voice samples, music, footage, platform presets and end card. A live 9:16 monitor shows each render stage, then plays the result. Every control maps to an engine option and is validated on the server, and identical submissions are blocked while one is still running.
- **Tested end to end.** Unit tests cover parsing, alignment, captions, scenes, styles, batches, secrets and providers. Two render tests then measure the finished MP4: one checks caption and audio sync, the other checks loudness and ducking depth.

## Quick start

Requires Python 3.9+ and FFmpeg on your PATH (Windows: `winget install Gyan.FFmpeg`; macOS: `brew install ffmpeg`; Ubuntu: `sudo apt install ffmpeg`).

```bash
git clone https://github.com/<you>/nova-video-studio.git
cd nova-video-studio
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # optional: add a free PIXABAY_API_KEY for stock footage

python studio.py selftest --render   # environment check + a 10-second test render
python studio.py dashboard           # local dashboard at http://127.0.0.1:8765
```

Without a Pixabay key or local footage, scenes use a branded motion background, so you can render immediately.

## Usage

```bash
# one video from your own script (wrap words in *asterisks* to highlight them in gold)
python studio.py make --title "Why Luxury Brands Partner With Creators" --style luxury_business --script-file my_script.txt

# from a topic only, three variations with different footage
python studio.py make --topic "AI for small business" --style ai_technology --count 3

# a whole batch
python studio.py batch batches/example_batch.json

# footage library
python studio.py download --topic "luxury office" --category business --count 6
python studio.py library
python studio.py exclude pixabay_697     # never use a clip again (e.g. one showing a logo)

python studio.py styles | voices | providers
```

See [docs/USAGE.md](docs/USAGE.md) for the dashboard, batch formats, styles and branding.

## Project layout

```text
studio.py            CLI, interactive menu, dashboard launcher
nova/                engine package
  tts.py             Edge-TTS + Windows SAPI fallback, word-timing alignment
  captions.py        phrase grouping, SRT, animated ASS karaoke captions
  scenes.py          sentence-aligned scene planning
  footage.py         library index, blocked tags, clip scoring and trimming
  pixabay.py         downloader: search, size limits, de-duplication, licence metadata
  graphics.py        title/end cards, scrims, fallback backgrounds (Pillow)
  render.py          FFmpeg filter-graph builder, render, output verification
  producer.py        one video, end to end
  batch.py           JSON/CSV batches + summaries
  dashboard.py, web/ local web UI
  ai_providers/      optional hosted AI video (Replicate, fal), off by default
templates/styles/    8 style templates
config/              brand.json, settings.json
tests/               unit tests + measured sync and audio-mix render tests
```

## Tests

```bash
python -m unittest discover -s tests -p "test_core.py" -v   # fast unit tests
python tests/test_sync_e2e.py                               # renders, measures caption/audio sync
python tests/test_audio_mix.py                              # renders, measures loudness + ducking
python tests/test_dashboard_e2e.py                          # dashboard server + a production through its API
```

Every push runs these on GitHub Actions (Python 3.9 and 3.12, Ubuntu 24.04, FFmpeg 6). Details are in [docs/TESTING.md](docs/TESTING.md).

## Licensing

The code is MIT-licensed (see [LICENSE](LICENSE)). The bundled fonts use the SIL Open Font License, and the two bundled music beds were synthesised by the project itself. Stock footage you download is covered by the Pixabay Content License. Read [docs/LICENSING.md](docs/LICENSING.md) before using videos commercially.

The NOVA LINKS name, colours and copy in `config/brand.json` and the style templates are the agency's branding. Replace them with your own.
