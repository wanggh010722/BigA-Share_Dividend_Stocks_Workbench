@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 大A攒股收息工作台 - Web看板

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    set "PY_EXE=C:\Users\wanggh\AppData\Local\Programs\Python\Python313\python.exe"
)
if not exist "%PY_EXE%" (
    set "PY_EXE=python"
)

echo 正在启动 大A攒股收息工作台 (Streamlit)...
echo 如未自动打开浏览器，请访问 http://localhost:8501
"%PY_EXE%" -m streamlit run app/dashboard.py --server.port 8501
pause
