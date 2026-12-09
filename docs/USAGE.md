# Usage guide

## Dashboard

```powershell
cd nova-video-studio
.\.venv\Scripts\python.exe studio.py dashboard
```

Opens `http://127.0.0.1:8765` (only reachable from your own laptop). You can:

* enter a topic, paste or load a script (.txt), pick style, voice, music, footage category, end-card CTA
  and the number of videos, then **Start production**;
* run any batch file in the `batches` folder;
* download footage from Pixabay by search term and category;
* watch progress live (and stop a running batch after the current video);
* play, download and find finished videos (and their `.srt` captions); **Open output folder** opens Explorer.

Close the dashboard with Ctrl+C in its window.

## Command line

See `python studio.py --help` and `python studio.py make --help`. Running `python studio.py` with no
arguments opens an interactive menu.

## How a video is made

1. **Narration**: Edge-TTS British voice (Sonia, Libby, Maisie, Ryan, Thomas). Edge-TTS reports when each
   word is spoken; those timings drive the captions and scene cuts. If Edge-TTS cannot be reached, the
   Windows built-in voice is used and caption timing is estimated (the report says so).
2. **Captions**: short phrases (2 to 4 words) built from your script text, not from speech recognition,
   so spelling is always right. Karaoke styles turn the spoken word gold; `*marked*` words stay gold.
   Positioned in the lower-middle safe area, clear of TikTok/Reels buttons and descriptions.
   An `.srt` file is saved next to each video for platform upload.
3. **Scenes and footage**: cuts land on sentence starts (long sentences are split, very short ones merged).
   Each scene gets the clip whose tags best match the sentence, the topic and the style's categories,
   avoiding repeats; the start point inside the clip is chosen automatically. If the library is thin and a
   Pixabay key is set, relevant clips are downloaded first (the search uses keywords from the topic and
   script, never the brand name, then the style's own search terms). If no footage exists at all, a branded
   navy/gold motion background is used (and reported).
4. **Look**: slow pan or push-in on every shot, style-specific colour grade and vignette, xfade transitions,
   a title card for the first seconds, a gentle navy gradient behind captions for contrast, and a branded end card.
5. **Audio**: narration is cleaned (high-pass, light compression) and set to about -15 LUFS; music is
   looped or trimmed to length, faded in and out, and automatically ducked by roughly 12 dB whenever the
   narration speaks; a true-peak limiter prevents clipping.
6. **Checks**: every MP4 is probed (H.264, 1080x1920, 30 fps, audio present, audio/video lengths match,
   expected duration) and fully decoded to make sure it plays. Failed checks mark the video as failed.

## Batch files

JSON (`batches\example_batch.json`):

```json
{
  "batch_name": "december_campaign",
  "defaults": {"style": "luxury_business", "music": "auto"},
  "videos": [
    {"title": "Video one", "script": "Your narration. Short sentences work best."},
    {"title": "Video two", "topic": "creator partnerships", "style": "creator_economy", "voice": "en-GB-MaisieNeural"}
  ]
}
```

CSV (`batches\example_batch.csv`) with a header row. Columns: `title, topic, script, script_file, style, voice,
rate, category, keywords, music, cta, cta_sub, output_name, enabled, ai_scenes`.
Rows with `enabled` = `no` are skipped. Excel can edit the CSV; save as "CSV UTF-8".

Each batch writes to `output\batch_<name>_<date>\`: the MP4s, SRTs, voiceovers, thumbnails, per-video
JSON reports, `production.log` and `production_summary.md/.csv/.json` listing successes, failures (with the
reason) and warnings. A failed video never stops the rest of the batch.

## Music

Put royalty-free tracks in `assets\music` (subfolders `ambient`, `pulse` or mood words in file names help
styles choose). `music` can be `auto`, `none`, or a file name like `ambient/my_track.mp3`.
Change per-style loudness with `music_volume` in the style JSON (0.10 quiet to 0.25 prominent).

## Styles

`templates\styles\*.json`. Useful keys: `voice`, `rate` (e.g. `-5%`), `transitions`, `transition_duration`,
`motion` (`none`/`slow`/`medium`), `grade`, `captions` (`mode`: `karaoke` or `emphasis`, `max_words`,
`uppercase`, `font_size`, `margin_v`), `title`, `end_card`, `categories`, `keywords`, `search_terms`,
`music_mood`, `music_volume`, `scene` (min/max seconds), `topic_script` (template used for topic-only videos).

## Keeping bad clips out

Clips whose Pixabay tags include a third-party platform or logo (Facebook, Instagram, Apple, "logo", and so on)
are never downloaded or used. The list is `footage.blocked_tags` in `config/settings.json`, so you can edit it.

If a clip still shows something you don't want, such as a visible logo or an off-brand scene, exclude it by
part of its file name:

```bash
python studio.py library            # counts per category
python studio.py exclude pixabay_697
```

The clip is marked as excluded in `assets/footage/library.json` and is never picked again.
