"""Build a self-contained Windows directory with a bundled Python service."""

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from PyInstaller.utils.win32.icon import CopyIcons_FromIco

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / "build"
OUT = ROOT / "dist" / "BiliTimeMachine"
ICON = ROOT / "static" / "tray.ico"


def service():
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller", "--name", "BiliService",
            "--distpath", BUILD / "service", "--workpath", BUILD / "temp",
            "--specpath", BUILD, "--icon", ICON, "--console",
            "--add-data", f"{ROOT / 'static'};static", "--add-data", f"{ROOT / 'demo'};demo",
            "--collect-data", "imageio_ffmpeg", "--copy-metadata", "keyring", ROOT / "app.py",
        ],
        cwd=ROOT, check=True,
    )


def assemble(archive=None):
    if OUT.exists():
        raise SystemExit(f"请先停止程序并移走旧的构建目录 {OUT}")
    if archive:
        module = HERE / "node_modules" / "electron"
        version = json.loads((HERE / "package.json").read_bytes())["devDependencies"]["electron"]
        name = f"electron-v{version}-win32-x64.zip"
        expected = json.loads((module / "checksums.json").read_bytes())[name]
        with open(archive, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise SystemExit("Electron 运行包校验失败")
            with zipfile.ZipFile(f) as z:
                z.extractall(OUT)
    else:
        binary = subprocess.check_output(["node", "-p", "require('electron')"], cwd=HERE, text=True)
        shutil.copytree(Path(binary.strip().splitlines()[-1]).parent, OUT)
    exe = OUT / "BiliTimeMachine.exe"
    (OUT / "electron.exe").rename(exe)
    install_app(exe)


def install_app(exe):
    CopyIcons_FromIco(str(exe), [str(ICON)])
    resources = OUT / "resources"
    (resources / "default_app.asar").unlink(missing_ok=True)
    app = resources / "app"
    app.mkdir()
    for name in ("package.json", "main.js", "preload.js", "settings.js"):
        shutil.copyfile(HERE / name, app / name)
    shutil.copyfile(ICON, app / ICON.name)
    shutil.copytree(BUILD / "service" / "BiliService", resources / "BiliService")
    print(exe)


if __name__ == "__main__":
    service()
    assemble(sys.argv[1] if len(sys.argv) > 1 else None)
