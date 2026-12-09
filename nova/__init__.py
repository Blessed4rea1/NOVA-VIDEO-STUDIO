"""NOVA VIDEO STUDIO - automated branded vertical video production.

Package layout
--------------
config      paths, brand, settings, secrets handling (.env)
utils       FFmpeg/FFprobe helpers, logging, file naming
tts         narration (Edge-TTS with word timings, Windows SAPI fallback)
captions    phrase grouping, SRT and animated ASS captions
scenes      script -> timed scenes
footage     local footage library index and automatic clip selection
pixabay     Pixabay video downloader (topic search, de-duplication, licence notes)
music       background music selection
graphics    Pillow title cards, end cards, overlays, fallback backgrounds
render      FFmpeg filter graph (1080x1920, 30 fps, H.264)
producer    one video from a job spec
batch       many videos from JSON/CSV
styles      reusable video style templates
ai_providers optional hosted AI video generation (off by default)
dashboard   local web dashboard (standard library only)
"""

__version__ = "2.0.0"
