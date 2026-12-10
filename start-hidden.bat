@echo off
rem Runs the assistant in the background with no window. Messages go to assistant.log.
cd /d "%~dp0"
start "" .venv\Scripts\pythonw.exe assistant.py
