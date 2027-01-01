@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv-win\Scripts\python.exe" (
  py -3 -m venv .venv-win || python -m venv .venv-win || goto fail
)
".venv-win\Scripts\python.exe" -c "import httpx, imageio_ffmpeg, keyring, segno, send2trash, win32api" 2>nul || (
  ".venv-win\Scripts\python.exe" -m pip install -r requirements.txt || goto fail
)
".venv-win\Scripts\python.exe" launcher.py %* || goto fail
exit /b 0
:fail
echo Please install 64-bit Python 3.12 and check the error above.
pause
exit /b 1
