#!/bin/zsh
set -eu
cd "${0:A:h}"
umask 077
if ! [[ -x .venv/bin/python ]]; then
  /usr/bin/python3 -m venv .venv
fi
if ! .venv/bin/python -c 'import httpx, imageio_ffmpeg, keyring, segno' 2>/dev/null; then
  echo "正在安装本地依赖…"
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python launcher.py "$@"
