@echo off
rem Sets Jarvis up on Windows 10/11: Python 3.12, a private venv, the packages, the browser and a shortcut.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1

set "PY="
for %%V in (3.12 3.11) do if not defined PY py -%%V -c "" >nul 2>&1 && set "PY=py -%%V"
if not defined PY (
    echo Python 3.12 is needed. Installing it with winget...
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
if not defined PY (
    echo Python 3.12 did not install. Get it from https://www.python.org/downloads/ and run this again.
    goto :failed
)

if not exist "venv\Scripts\python.exe" %PY% -m venv venv
if not exist "venv\Scripts\python.exe" goto :failed
"venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
"venv\Scripts\python.exe" setup.py
if errorlevel 1 goto :failed

echo.
echo Done. Start Jarvis with the desktop shortcut or start.bat.
echo Then say "set up Face ID" so it learns your face.
if not defined CI pause
exit /b 0

:failed
echo.
echo Setup did not finish. The lines above say why.
if not defined CI pause
exit /b 1
