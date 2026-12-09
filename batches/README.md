# Batch files

Put `.json` or `.csv` batch files here. Run one with:

    .venv\Scripts\python.exe studio.py batch batches\example_batch.json

Each video needs a `script` (or `script_file`) **or** a `topic`. With only a topic, the
style's template script is used (a simple, clearly-generic starting point - write your
own script for best results).

Fields: title, topic, script, script_file, style, voice, rate, category, keywords,
music (auto / none / file name in assets/music), cta, cta_sub, output_name, enabled, ai_scenes.

Mark words for gold caption emphasis with *asterisks*.
