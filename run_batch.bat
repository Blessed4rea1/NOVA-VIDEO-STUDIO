@echo off
cd /d "%~dp0"
if "%~1"=="" (set BATCH=batches\example_batch.json) else (set BATCH=%~1)
".venv\Scripts\python.exe" studio.py batch "%BATCH%"
pause
