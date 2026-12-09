@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m unittest discover -s tests -p "test_core.py" -v
".venv\Scripts\python.exe" tests\test_sync_e2e.py
".venv\Scripts\python.exe" tests\test_audio_mix.py
".venv\Scripts\python.exe" tests\test_dashboard_e2e.py
".venv\Scripts\python.exe" studio.py selftest --render
pause
