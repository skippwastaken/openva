@echo off
rem Stops a background assistant started by start-hidden.bat or autostart.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*assistant.py*' } | Invoke-CimMethod -MethodName Terminate | Out-Null"
echo Assistant stopped.
timeout /t 2 >nul
