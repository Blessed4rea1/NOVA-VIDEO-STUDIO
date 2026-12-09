# Folder structure

```
nova-video-studio/
  studio.py                 entry point: CLI, interactive menu, dashboard launcher
  nova/                     the v2 engine (Python package)
    config.py               paths, brand + settings loading, .env secrets (never printed)
    utils.py                FFmpeg/FFprobe helpers, logging, file names
    script_text.py          script cleaning, sentences, *emphasis* markers
    tts.py                  Edge-TTS with word timings, Windows SAPI fallback, timing alignment
    captions.py             phrase grouping, SRT, animated ASS captions
    scenes.py               timed scenes from sentences
    footage.py              footage library index, blocked tags/exclusions, clip selection and trimming
    pixabay.py              Pixabay downloader (search, de-duplication, size limits, licence notes)
    music.py                background music selection
    graphics.py             title cards, end cards, caption gradient, fallback backgrounds (Pillow)
    render.py               FFmpeg filter graph, render, output verification
    producer.py             one complete video from a job
    batch.py                JSON/CSV batches and production summaries
    styles.py               style templates, topic-only template scripts
    dashboard.py, web/      local web dashboard (standard library only)
    ai_providers/           optional hosted AI video (Replicate, fal) - off by default
    selftest.py             environment + render self-test
  templates/styles/         8 style templates (JSON)
  config/brand.json         brand name, tagline, website, handle, logo
  config/settings.json      video, voice, footage, music, AI-provider settings
  batches/                  batch input files (examples included)
  assets/
    footage/<category>/     business, technology, lifestyle, cinematic, marketing (+ library.json metadata)
    music/                  background music (two bundled placeholder beds)
    fonts/                  Montserrat + Cardo (SIL Open Font Licence)
    images/                 your logo and images
    generated/              generated graphics, ai_clips/ for optional AI video
  output/                   finished videos; batch_* folders; _work/ temporary (auto-cleaned)
  tests/                    unit tests, caption-sync test, audio-mix test
  docs/                     these guides
  *.bat                     double-click launchers
  .github/workflows/        CI: unit + render tests on every push
  .env                      your keys (git-ignored, create from .env.example)
```
