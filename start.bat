@echo off
rem Starts Jarvis without a console window. "start.bat debug" keeps one open to show its messages.
cd /d "%~dp0"
if not exist "venv\Scripts\pythonw.exe" (
    echo Run install.bat first.
    pause
    exit /b 1
)
set PYTHONUTF8=1
if /i "%~1"=="debug" (
    "venv\Scripts\python.exe" -X utf8 main.py
    pause
) else (
    start "" "venv\Scripts\pythonw.exe" -X utf8 main.py
)
