@echo off
REM Mo Web UI tram dang ky khuon mat (http://127.0.0.1:8765, tu doi cong neu bi trung)
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (set "PY=.venv\Scripts\python.exe") else (set "PY=python")
"%PY%" web_ui.py %*
pause
