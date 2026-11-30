@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
python -m local_agent_bridge.console --open --port 0
if errorlevel 1 pause
