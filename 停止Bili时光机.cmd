@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
".venv-win\Scripts\python.exe" launcher.py --stop || pause
