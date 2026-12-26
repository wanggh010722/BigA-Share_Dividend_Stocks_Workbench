@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 大A攒股收息工作台 - 一键更新数据

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    set "PY_EXE=C:\Users\wanggh\AppData\Local\Programs\Python\Python313\python.exe"
)
if not exist "%PY_EXE%" (
    set "PY_EXE=python"
)

echo [1/2] 初始化/检查本地SQLite数仓...
"%PY_EXE%" scripts/init_db.py
if errorlevel 1 goto err

echo [2/2] 动态拉取核心池与双指数合并池行情、分红、官方ROE与1/3/5年分位，并导出宋体Excel看板...
"%PY_EXE%" scripts/run_pipeline.py --mode index --source auto
if errorlevel 1 goto err

echo.
echo 完成！最新Excel研报已保存至 data\processed\ 目录。
pause
exit /b 0

:err
echo.
echo [失败] 执行过程出现错误，请检查上方日志或运行 scripts/check_fuyao.py 核查数据源配置。
pause
exit /b 1
