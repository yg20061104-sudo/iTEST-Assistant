@echo off
cd /d "%~dp0"
"..\.venv-itest\Scripts\python.exe" scripts\fetch_cet_corpus.py --direct
if errorlevel 1 goto done
"..\.venv-itest\Scripts\python.exe" scripts\index_cet_corpus.py
:done
pause
