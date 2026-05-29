@echo off
title Video Downloader - Setup
cd /d "%~dp0"

echo.
echo   ==============================
echo     Video Downloader - Setup
echo   ==============================
echo.

:: ── Check Python ──
py -3.11 --version >nul 2>&1
if %errorlevel% neq 0 (
    py -3.10 --version >nul 2>&1
    if %errorlevel% neq 0 (
        echo   [ERR] Python 3.10+ required
        echo         Install from: https://python.org
        pause
        exit /b 1
    )
    set PY=py -3.10
) else (
    set PY=py -3.11
)

:: ── Create venv ──
if not exist ".venv\Scripts\python.exe" (
    echo   [1/5] Creating virtual environment...
    %PY% -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        echo   [ERR] Failed to create venv
        pause
        exit /b 1
    )
) else (
    echo   [1/5] venv already exists
)

:: ── Install Python deps ──
echo   [2/5] Installing Python dependencies...
.venv\Scripts\pip install -r requirements.txt --quiet
if %errorlevel% neq 0 (
    echo   [ERR] Failed to install dependencies
    pause
    exit /b 1
)

:: ── Download ffmpeg ──
if not exist "ffmpeg.exe" (
    echo   [3/5] Downloading ffmpeg...
    .venv\Scripts\python -c "import urllib.request,zipfile,io; url='https://github.com/GyanD/codexffmpeg/releases/download/8.1.1/ffmpeg-8.1.1-essentials_build.zip'; data=urllib.request.urlopen(url,timeout=120).read(); z=zipfile.ZipFile(io.BytesIO(data)); z.extract('ffmpeg-8.1.1-essentials_build/bin/ffmpeg.exe','.'); import os; os.replace('ffmpeg-8.1.1-essentials_build/bin/ffmpeg.exe','ffmpeg.exe'); print('Done')"
    if not exist "ffmpeg.exe" (
        echo   [!] ffmpeg download failed (1080p will use 360p fallback)
    ) else (
        echo   [+] ffmpeg installed
    )
) else (
    echo   [3/5] ffmpeg already exists
)

:: ── Cookie setup ──
echo   [4/5] Cookie setup
if exist "videodownload\cookies.txt" (
    echo         cookies.txt already exists
) else (
    echo.
    echo   ----------------------------------
    echo   To download Bilibili videos:
    echo   1. Install Chrome extension:
    echo      "Get cookies.txt LOCALLY"
    echo   2. Visit bilibili.com and login
    echo   3. Export cookies.txt to:
    echo      %~dp0videodownload\cookies.txt
    echo   ----------------------------------
    echo.
    pause
)

:: ── Done ──
echo   [5/5] Setup complete
echo.
echo   Run videodownload.bat to start.
echo.
pause
