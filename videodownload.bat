@echo off
title Video Downloader
cd /d "%~dp0"

echo ==============================
echo   Video Downloader v0.1
echo ==============================
echo(
echo   Opening http://127.0.0.1:8000
echo   Close this window to exit
echo(

start http://127.0.0.1:8000
.venv\Scripts\python run.py

echo(
echo   Video Downloader closed
echo(
