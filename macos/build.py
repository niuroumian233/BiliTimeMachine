"""Create an ad-hoc signed Apple Silicon app and a drag-to-install disk image."""
import hashlib
import importlib.metadata
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "macos"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
VERSION = re.search(r'^VERSION = "([0-9.]+)"', (ROOT / "release.py").read_text(), re.M)[1]
NAME = f"BiliTimeMachine-v{VERSION}-macOS-arm64"
FF = BUILD / "ffmpeg-7.1.2"


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def build_service():
    # Include only the shipped demo and static files, never local test screenshots.
    files = subprocess.check_output(["git", "ls-files", "-z", "demo", "static"], cwd=ROOT)
    data = []
    for path in files.decode().split("\0"):
        if path and not path.endswith(".ico"):
            data += ["--add-data", f"{ROOT / path}:{Path(path).parent}"]
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir",
        "--name", "BiliService", "--paths", ROOT, "--distpath", BUILD / "backend",
        "--workpath", BUILD / "pyi", "--specpath", BUILD,
        "--target-architecture", "arm64", "--copy-metadata", "keyring",
        "--hidden-import", "keyring.backends.macOS.api", *data, MAC / "service.py")


def notices(dest):
    dest.mkdir()
    shutil.copy(FF / "COPYING.LGPLv2.1", dest / "FFmpeg-LGPL-2.1.txt")
    shutil.copy(MAC / "ffmpeg.sh", dest / "ffmpeg-build.txt")
    shutil.copy(Path(os.__file__).parent / "LICENSE.txt", dest / "Python.txt")
    (dest / "FFmpeg.txt").write_text(
        "FFmpeg 7.1.2 © the FFmpeg developers. LGPL v2.1 or later.\n"
        "Unmodified source and build instructions for the bundled standalone executable:\n"
        "https://ffmpeg.org/releases/ffmpeg-7.1.2.tar.xz\n"
        "https://github.com/niuroumian233/BiliTimeMachine/releases/tag/v" + VERSION + "\n"
        "See ffmpeg-build.txt for the complete configuration and build steps.\n")
    for package in importlib.metadata.distributions():
        if package.name.lower() == "pip":
            continue
        for file in package.files or []:
            if ".dist-info/" in str(file) and file.name.lower().startswith(("license", "copying")):
                shutil.copy(package.locate_file(file), dest / f"{package.name}-{package.version}-{file.name}")


def login_helper(contents):
    helper = contents / "Library/LoginItems/BiliLogin.app"
    binary = helper / "Contents/MacOS/BiliLogin"
    binary.parent.mkdir(parents=True)
    (helper / "Contents/Info.plist").write_bytes(plistlib.dumps(dict(
        CFBundleName="Bili时光机登录助手", CFBundleExecutable="BiliLogin",
        CFBundleIdentifier="com.github.niuroumian233.BiliTimeMachine.LoginItem",
        CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION, CFBundlePackageType="APPL",
        LSMinimumSystemVersion="13.0", LSBackgroundOnly=True)))
    run("swiftc", "-O", "-target", "arm64-apple-macos13.0", MAC / "LoginItem.swift", "-o", binary)
    run("codesign", "--force", "--sign", "-", helper)


def assemble(root):
    app = root / "Bili时光机.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    bin_dir = contents / "MacOS"
    bin_dir.mkdir(parents=True)
    resources.mkdir()
    shutil.copytree(BUILD / "backend/BiliService", resources / "Service", symlinks=True)
    notices(resources / "Licenses")
    iconset = BUILD / "Bili.iconset"
    iconset.mkdir(exist_ok=True)
    run("swift", MAC / "icon.swift", ROOT / "static/mark.svg", iconset)
    run("iconutil", "-c", "icns", iconset, "-o", resources / "Bili.icns")
    (contents / "Info.plist").write_bytes(plistlib.dumps(dict(
        CFBundleName="Bili时光机", CFBundleDisplayName="Bili时光机", CFBundleExecutable="BiliTimeMachine",
        CFBundleIdentifier="com.github.niuroumian233.BiliTimeMachine", CFBundlePackageType="APPL",
        CFBundleIconFile="Bili.icns", CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION,
        CFBundleDevelopmentRegion="zh_CN", LSMinimumSystemVersion="13.0",
        LSUIElement=True, NSHighResolutionCapable=True, NSPrincipalClass="NSApplication",
        NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
        NSRemovableVolumesUsageDescription="读取和更新你选择的移动硬盘缓存库。",
        NSDownloadsFolderUsageDescription="将导出的归档和媒体保存到你选择的位置。",
        NSDocumentsFolderUsageDescription="访问你在文稿目录中选择的缓存库。",
        NSDesktopFolderUsageDescription="访问你在桌面上选择的缓存库。")))
    login_helper(contents)
    for src, name in [(ROOT / "ChooseFolder.swift", "ChooseFolder"),
                      (MAC / "MoveToTrash.swift", "MoveToTrash"), (MAC / "main.swift", "BiliTimeMachine")]:
        other = [MAC / "MenuBar.swift"] if name == "BiliTimeMachine" else []
        run("swiftc", "-O", "-target", "arm64-apple-macos13.0", src, *other, "-o", bin_dir / name)
    shutil.copy(FF / "ffmpeg", bin_dir)
    for helper in ("ffmpeg", "ChooseFolder", "MoveToTrash"):
        run("codesign", "--force", "--sign", "-", bin_dir / helper)
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    return app


def main():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("此构建脚本需要 Apple Silicon Mac")
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    if not (FF / "ffmpeg").is_file():
        run("sh", MAC / "ffmpeg.sh")
    build_service()
    target = DIST / (NAME + ".dmg")
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        stage = Path(temp)
        assemble(stage)
        (stage / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-ov", "-volname", "Bili时光机 macOS", "-format", "UDZO",
            "-fs", "HFS+", "-srcfolder", stage, target)
    checksum = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".dmg.sha256").write_text(f"{checksum}  {target.name}\n")
    print(target, checksum)


if __name__ == "__main__":
    main()
