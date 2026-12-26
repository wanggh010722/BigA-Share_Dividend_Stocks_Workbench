@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 红利研究院 - A股红利投研平台

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    set "PY_EXE=C:\Users\wanggh\AppData\Local\Programs\Python\Python313\python.exe"
)
if not exist "%PY_EXE%" (
    set "PY_EXE=python"
)

echo 正在启动 红利研究院 (http://127.0.0.1:8501) ...
start "" "http://127.0.0.1:8501"
"%PY_EXE%" server/app.py
pause
