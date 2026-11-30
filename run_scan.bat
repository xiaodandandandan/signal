@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
set "SCANNER_PYTHON="
if exist ".venv\Scripts\python.exe" set "SCANNER_PYTHON=%CD%\.venv\Scripts\python.exe"
if not defined SCANNER_PYTHON (
  where py >nul 2>nul && set "SCANNER_PYTHON=py -3"
)
if not defined SCANNER_PYTHON set "SCANNER_PYTHON=python"
%SCANNER_PYTHON% dashboard.py %*
if errorlevel 1 (
  echo.
  echo 启动失败。请确认已安装 Python 3.10 或更高版本：https://www.python.org/downloads/
)
pause
