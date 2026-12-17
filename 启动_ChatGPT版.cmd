@echo off
cd /d "%~dp0"
set "ITEST_PY=%~dp0..\.venv-itest\Scripts\python.exe"
if not exist "%ITEST_PY%" (
    echo Python environment not found. See README_ChatGPT.md.
    pause
    exit /b 1
)
"%ITEST_PY%" main_gui.py
if errorlevel 1 pause
