@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Python environment is missing. See README.md
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "from urllib.request import urlopen; import webbrowser; assert b'Satellite Monitor' in urlopen('http://127.0.0.1:8000/',timeout=2).read(); webbrowser.open('http://127.0.0.1:8000/')" 2>nul
if not errorlevel 1 exit /b 0
".venv\Scripts\python.exe" run.py
if errorlevel 1 pause
