@echo off
setlocal
cd /d "%~dp0"
if exist "dist\BiliTimeMachine\BiliTimeMachine.exe" (
  "dist\BiliTimeMachine\BiliTimeMachine.exe" --stop
  exit /b 0
)
set PYTHONUTF8=1
".venv-win\Scripts\python.exe" launcher.py --stop || pause
