@echo off
rem G1 - assistente de voz
cd /d "%~dp0"
set G1_DASHBOARD=
set G1_TELEGRAM=
set PYTHONUTF8=1
".venv\Scripts\pythonw.exe" main.py %*
