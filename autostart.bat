@echo off
rem Makes the assistant start (hidden) every time you log in to Windows. Run again to turn it off.
cd /d "%~dp0"
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Voice Assistant.lnk"
if exist "%LNK%" (
  del "%LNK%"
  echo Autostart turned OFF.
) else (
  powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); $s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='assistant.py'; $s.WorkingDirectory='%~dp0'; $s.Save()"
  echo Autostart turned ON. The assistant will start hidden when you log in.
)
pause
