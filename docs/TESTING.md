# Testing

## Run the tests yourself (in the project folder, with the virtual environment active)

```powershell
python -m unittest discover -s tests -p "test_core.py" -v   # 23 fast unit tests
python tests/test_sync_e2e.py      # renders a video, measures caption/audio sync
python tests/test_audio_mix.py     # renders a video, measures loudness and ducking
python tests/test_dashboard_e2e.py # runs the dashboard server, produces a video through its API
python studio.py selftest --render # environment check + real 10 s render with Edge-TTS
```

Or double-click `run_tests.bat`.

## Results from development (8 Dec 2026)

Environment: Linux cloud workspace, **Python 3.9.6** (same version as the laptop) with the same four packages
(edge-tts 7.4.2, Pillow 11.3.0, requests 2.32.5, python-dotenv), FFmpeg 6.1. Not run on Windows itself.

| Test | Result |
|---|---|
| Python 3.9 syntax check of all code (vermin) | pass |
| Unit tests (script parsing, timing alignment, captions, scenes, styles, batch files, key redaction, Pixabay rendition choice, footage search queries and blocked tags, AI providers with mocked HTTP) | 23/23 pass (9 Dec 2026, Python 3.13) |
| Caption/narration sync measured in the final MP4 | audio within 5 ms of word times; gold highlight within 22 ms on average (max 63 ms), 20/21 words within 1.5 frames |
| Audio mix measured in the final MP4 | about -15 LUFS integrated, true peak -9.7 dBFS; music ducks 12.5 dB under narration; narration 27.7 dB above the music under it |
| Batch, JSON: 5 videos in 5 styles + 1 deliberately broken item | 5 ok, broken item reported as failed, batch continued |
| Batch, CSV: 3 videos in 3 more styles (row marked enabled=no skipped) | 3 ok |
| Playback check of every output (full decode, codec, size, fps, audio, faststart) | 0 decode errors; H.264 1080x1920 30 fps, AAC 48 kHz, faststart |
| Dashboard API (info, produce x2, progress, outputs, range requests for video playback, path-traversal block, input validation) | pass |
| Git safety on the mock project | .env ignored; fake key in no tracked file; no media/output/backups staged |
| Pixabay failure handling with a key set (no network) | warning recorded, video still produced, key not present in any output or log |

### Not verifiable from the development workspace

* **Real Edge-TTS speech.** The workspace could not reach Microsoft's speech service, so test renders used a
  placeholder (noise or timed tone bursts that imitate Edge-TTS word timings). The code path for real
  Edge-TTS (`boundary="WordBoundary"`, edge-tts 7.x) is used by the sync test through a stand-in. Run
  `studio.py selftest --render` on the laptop to confirm real voices: it must report
  "Edge-TTS British voice works with word timings".
* **Windows SAPI fallback** and the **.bat launchers** (Windows only).
* **Live Pixabay downloads** (no access to pixabay.com from the workspace). Search, size limits and key
  redaction were tested with mocks.
* **Live AI video providers** (need your key and paid credit).
* Test footage was synthetic (fractals and patterns), so the footage-to-sentence matching was exercised
  but its quality with real tagged clips should be judged on real output.

## Real-world check on Windows (9 Dec 2026)

On the development laptop (Windows, Python 3.9.6, FFmpeg 9.1) the self-test passed with real Edge-TTS British
voices, and a 33.8-second production video rendered in 115 seconds, including live Pixabay downloads.

## Continuous integration

`.github/workflows/tests.yml` runs the unit tests and both render tests on Ubuntu with Python 3.9 and 3.12 on
every push and pull request.

## Dashboard end-to-end test (9 Dec 2026)

`tests/test_dashboard_e2e.py` starts the real dashboard server and worker and checks:
the page and `/api/info`; style and end-card previews; font and music serving; input validation (unknown style,
too many videos, unsupported resolution, speed out of range, missing music, AI scenes while disabled);
path-traversal attempts on `/music`, `/fonts` and `/media`; duplicate-submission protection (same request id,
and identical settings while the first job is still running); and a real 720 x 1280 draft production with
live progress stages, the finished MP4, captions, thumbnail and voiceover served back, and the video report
recording platform, resolution and quality. Result: pass. The page itself was also driven in headless Chrome
at 1440 x 900 and 390 x 844: a double click created one job, invalid script files were rejected, and there
were no console errors and no horizontal scrolling on mobile.
