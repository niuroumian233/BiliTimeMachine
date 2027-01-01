"""Finder launcher. Runs the server independently of the browser and Terminal."""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
URL = "http://127.0.0.1:17861"
local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def directories():
    if os.name == "nt":
        return Path.home() / "Videos" / "BiliTimeMachine", Path(
            os.environ["LOCALAPPDATA"]
        ) / "BiliTimeMachine"
    return (
        Path.home() / "Movies" / "拾藏",
        Path.home() / "Library" / "Application Support" / "Shicang",
    )


def active():
    try:
        with local.open(URL + "/api/state", timeout=2) as response:
            info = json.load(response)
            if "cfg" not in info or "progress" not in info:
                sys.exit("端口 17861 已被其他程序占用。")
            return True
    except urllib.error.HTTPError:
        sys.exit("端口 17861 已被其他程序占用。")
    except OSError:
        return False


def main():
    os.umask(0o077)
    if "--stop" in sys.argv:
        if active():
            req = urllib.request.Request(
                URL + "/api/shutdown", data=b"{}", headers={"Origin": URL, "X-Shicang": "1"}
            )
            try:
                with local.open(req, timeout=5) as response:
                    response.read()
            except urllib.error.HTTPError as ex:
                sys.exit(json.load(ex)["error"])
        print("Bili时光机已停止。")
        return
    if not active():
        _, private = directories()
        private.mkdir(parents=True, exist_ok=True, mode=0o700)
        log = private / "server.log"
        with log.open("ab") as out:
            process = subprocess.Popen(
                [sys.executable, str(BASE / "app.py")],
                cwd=BASE,
                start_new_session=os.name != "nt",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
            )
        for _ in range(150):
            time.sleep(0.2)
            if active():
                break
            if process.poll() is not None:
                sys.exit(f"启动失败，请检查 {log}")
        else:
            sys.exit(f"启动等待超时，请检查系统凭据提示或 {log}")
    print(
        f"Bili时光机正在后台运行 · {URL}\n可以关闭终端窗口。双击「停止Bili时光机脚本」可结束服务。"
    )
    if "--headless" not in sys.argv:
        if os.name == "nt":
            os.startfile(URL)
        else:
            subprocess.run(["/usr/bin/open", URL], check=True)


if __name__ == "__main__":
    main()
