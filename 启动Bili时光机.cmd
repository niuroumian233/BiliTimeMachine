@echo off
setlocal
cd /d "%~dp0"
if exist "dist\BiliTimeMachine\BiliTimeMachine.exe" (
  start "" "dist\BiliTimeMachine\BiliTimeMachine.exe" %*
  exit /b 0
)
set PYTHONUTF8=1
if not exist ".venv-win\Scripts\python.exe" (
  py -3 -m venv .venv-win || python -m venv .venv-win || goto fail
)
".venv-win\Scripts\python.exe" -c "import httpx, imageio_ffmpeg, keyring, segno, send2trash, win32api" 2>nul || (
  ".venv-win\Scripts\python.exe" -m pip install -r requirements.txt || goto fail
)
if not exist "windows\node_modules\electron\dist\electron.exe" (
  call npm.cmd --prefix windows ci --no-audit --no-fund || goto fail
  node -p "require('./windows/node_modules/electron')" || goto fail
)
start "" "windows\node_modules\electron\dist\electron.exe" "%~dp0windows" %*
exit /b 0
:fail
echo Please install Python 3.12 x64 and Node.js 22.12+ and check the error above.
pause
exit /b 1
