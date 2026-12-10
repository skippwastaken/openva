@echo off
rem Runs the assistant in this window. Add --text to type instead of talking.
cd /d "%~dp0"
.venv\Scripts\python assistant.py %*
