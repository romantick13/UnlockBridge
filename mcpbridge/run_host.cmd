@echo off
setlocal

set "BASE=%~dp0.."
set "PY=%BASE%\.venv\Scripts\python.exe"
set "MAIN=%BASE%\mcpbridge\host_main.py"

if not exist "%PY%" (
  echo UnlockBridge Python venv not found: "%PY%" 1>&2
  echo Create it from repo root: 1>&2
  echo   python -m venv .venv 1>&2
  echo   .venv\Scripts\pip install -r requirements.txt -r requirements-bridge.txt 1>&2
  exit /b 1
)

if not exist "%MAIN%" (
  echo UnlockBridge host not found: "%MAIN%" 1>&2
  exit /b 1
)

"%PY%" "%MAIN%" %*

endlocal
