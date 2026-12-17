@echo off
cd /d "%~dp0"
if exist knowledge\coverage.json goto ocr
"..\.venv-itest\Scripts\python.exe" scripts\index_cet_corpus.py
if errorlevel 1 goto done
:ocr
"..\.venv-itest\Scripts\python.exe" scripts\ocr_cet_corpus.py --workers 4
if errorlevel 1 goto done
"..\.venv-itest\Scripts\python.exe" scripts\index_cet_corpus.py
:done
pause
