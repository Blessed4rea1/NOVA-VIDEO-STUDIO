# Setup

## Requirements

* **Python 3.9 or newer**
* **FFmpeg 6 or newer** on your PATH (with libx264, libass and the `xfade`, `sidechaincompress` and `ebur128` filters, which every full build includes)
  * Windows: `winget install Gyan.FFmpeg`, then open a new terminal
  * macOS: `brew install ffmpeg`
  * Ubuntu/Debian: `sudo apt install ffmpeg`
* An internet connection for Edge-TTS voices and Pixabay downloads. Rendering itself is offline.

No GPU and no local AI models are needed. It was developed on a 2013 Dell laptop (i7-4500U, 16 GB RAM, integrated graphics).

## Install

```bash
git clone https://github.com/<you>/nova-video-studio.git
cd nova-video-studio
python -m venv .venv
```

Activate the environment:

* Windows PowerShell: `.\.venv\Scripts\Activate.ps1`
* macOS/Linux: `source .venv/bin/activate`

Then:

```bash
pip install -r requirements.txt
python studio.py selftest --render
```

The self-test checks FFmpeg, its filters, the fonts, the voices and the footage library, then renders a 10-second video to `output/_selftest/`.

## API keys (optional)

Copy `.env.example` to `.env` and fill in what you need. `.env` is git-ignored, and keys are never printed or logged.

| Key | Used for | Cost |
|---|---|---|
| `PIXABAY_API_KEY` | automatic stock-footage downloads | free ([pixabay.com/api/docs](https://pixabay.com/api/docs/)) |
| `REPLICATE_API_TOKEN`, `FAL_KEY` | optional hosted AI video clips | paid, off by default (see [AI_VIDEO_PROVIDERS.md](AI_VIDEO_PROVIDERS.md)) |

Without a Pixabay key you can drop your own clips into `assets/footage/<category>/`. If there is no footage at all, scenes use a branded motion background.

## Branding

Edit `config/brand.json` (name, tagline, website, handle, logo path) and the colours in `nova/config.py`. Put a transparent PNG logo at `assets/images/logo.png`.

## Windows shortcuts

`launch_dashboard.bat`, `make_video.bat`, `run_batch.bat` and `run_tests.bat` run the matching commands with the project's `.venv`.
