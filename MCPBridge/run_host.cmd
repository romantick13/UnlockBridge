@echo off
rem Точка входа native host для Firefox
rem venv — в корне репо (на уровень выше от mcpbridge)
set "BASE=%~dp0.."
"%BASE%\.venv\Scripts\python.exe" "%BASE%\mcpbridge\host_main.py" %*