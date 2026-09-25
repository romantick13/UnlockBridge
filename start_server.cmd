@echo off
setlocal
cd /d "%~dp0"
set "MCP_REQUIRE_TOKEN=1"
".venv\Scripts\python.exe" server.py
endlocal
