@echo off
rem Links OpenVA to your Claude project, so "Claude, work on yourself: ..." starts a thread there.
cd /d "%~dp0"
.venv\Scripts\python devlink.py setup
pause
