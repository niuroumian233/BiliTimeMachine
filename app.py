"""Local dashboard and media server for macOS and Windows."""

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from archive import COVER_TYPES, cached_player, connect
from bili import Problem, reason
from launcher import directories
from locations import available
from monitor import Monitor
from release import PROJECT, RELEASES, VERSION, check_release
from replies import ASSET
from subscriptions import creator_id
from updates import attach_status

HOST = "127.0.0.1"
PORT = 17861
STATIC = Path(__file__).resolve().parent / "static"
PLAYER_HASH = base64.b64encode(
    hashlib.sha256((STATIC / "player.js").read_text(encoding="utf-8").encode()).digest()
).decode()
PICKER_LOCK = threading.Lock()
MAC_PICKER = None


def choose_directory(current, old=False, move=False):
    if not PICKER_LOCK.acquire(blocking=False):
        raise Problem("已有一个文件夹选择窗口，请先完成选择")
    try:
        if os.name == "nt":
            script = """
Add-Type -AssemblyName System.Windows.Forms
$picker=New-Object System.Windows.Forms.FolderBrowserDialog
$picker.SelectedPath=$env:BTM_FOLDER
if ($picker.ShowDialog() -eq 'OK') {
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    [Console]::Write($picker.SelectedPath)
}
"""
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
                env={**os.environ, "BTM_FOLDER": str(current)},
                creationflags=subprocess.CREATE_NO_WINDOW,
                capture_output=True,
                timeout=300,
                check=True,
            )
            return result.stdout.decode("utf-8-sig") or None
        command = (
            [str(MAC_PICKER)]
            if MAC_PICKER
            else ["/usr/bin/swift", str(STATIC.parent / "ChooseFolder.swift")]
        )
        if current.is_dir():
            command.append(str(current))
        if old:
            command.append("--old")
        if move:
            command.append("--move")
        response = subprocess.run(command, capture_output=True, check=True, timeout=300)
        return response.stdout.decode("utf-8") or None
    except subprocess.TimeoutExpired as exc:
        raise Problem("选择超时，请重新选择文件夹") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise Problem("未能打开系统选择窗口，也可以直接输入完整路径") from exc
    finally:
        PICKER_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def check(self):
        host = f"{HOST}:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise Problem("仅允许本地访问")
        if self.command == "POST" and (
            self.headers.get("Origin") != "http://" + host or self.headers.get("X-Shicang") != "1"
        ):
            raise Problem("请求来源无效")
        return self.server.monitor

    def headers_for(self, status, mime, size, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'self'; script-src 'self' 'sha256-{PLAYER_HASH}'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def respond(self, value, status=200):
        blob = json.dumps(value, ensure_ascii=False).encode()
        self.headers_for(status, "application/json; charset=utf-8", len(blob))
        self.wfile.write(blob)

    def stream(self, path, mime, extra=None):
        if not path.is_file():
            self.send_error(404)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        extra = extra or {}
        status = 200
        if mime == "video/mp4":
            extra["Accept-Ranges"] = "bytes"
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if match and any(match.groups()):
                a, b = match.groups()
                start = int(a) if a else max(0, size - int(b))
                end = min(int(b), size - 1) if a and b else size - 1
                if start > end:
                    return self.headers_for(416, mime, 0, {"Content-Range": f"bytes */{size}"})
                extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                status = 206
        remain = end - start + 1
        with path.open("rb") as f:
            f.seek(start)
            self.headers_for(status, mime, remain, extra)
            while remain > 0:
                chunk = f.read(min(256 * 1024, remain))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remain -= len(chunk)

    def do_GET(self):
        try:
            m = self.check()
            url = urlsplit(self.path)
            path = url.path
            files = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/metrics.js": ("metrics.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css"),
                "/box.svg": ("box.svg", "image/svg+xml"),
                "/mark.svg": ("mark.svg", "image/svg+xml"),
            }
            if path in files:
                file, mime = files[path]
                return self.stream(STATIC / file, mime)
            samples = {
                "/demo/index.html": "text/html; charset=utf-8",
                "/demo/cover.jpg": "image/jpeg",
                "/demo/P001-1.mp4": "video/mp4",
                "/demo/P001-1.xml": "application/xml; charset=utf-8",
                "/demo/P001-1.ass": "text/x-ssa; charset=utf-8",
                "/demo/P002-2.mp4": "video/mp4",
                "/demo/P002-2.ass": "text/x-ssa; charset=utf-8",
            }
            if path in samples:
                return self.stream(STATIC.parent / "demo" / Path(path).name, samples[path])
            if path == "/api/state":
                return self.respond(dict(m.snapshot(), version=VERSION, project=PROJECT, releases=RELEASES))
            if path == "/api/tasks":
                with m.lock:
                    return self.respond(m.disks.tasks())
            if path == "/api/logs":
                with connect(m.state) as db:
                    return self.respond(
                        [
                            dict(r)
                            for r in db.execute("SELECT * FROM log ORDER BY id DESC LIMIT 150")
                        ]
                    )
            if path == "/api/catalog":
                with connect(m.library) as db:
                    rows = db.execute(
                        """SELECT bvid,aid,title,uploader_name,uploader_uid,cached_at,quality,codec,file_bytes,
                        cover_path,favorite_folder,tags_json,category,video_status,storage_root,
                        play_count,danmaku_count,reply_count,favorite_count,coin_count,like_count,latest_json,
                        (SELECT group_concat(name,'、') FROM video_folders f WHERE f.bvid=videos.bvid AND active=1) AS folders
                        FROM videos ORDER BY julianday(cached_at) DESC,rowid DESC"""
                    )
                    items = [dict(row) for row in rows]
                    m.disks.annotate(items)
                    return self.respond(items)
            if path == "/api/videos":
                query = parse_qs(url.query)
                term = query.get("q", [""])[0][:150].strip()
                page = max(1, min(1000000, int(query.get("page", [1])[0])))
                where = """ WHERE instr(lower(title||' '||bvid||' av'||aid||' '||uploader_name||' '||uploader_uid||' '||favorite_folder||' '||ifnull(tags_json,'')||' '||ifnull(category,'')),lower(?))>0
                   OR EXISTS(SELECT 1 FROM video_folders f WHERE f.bvid=videos.bvid AND active=1 AND instr(lower(f.name),lower(?))>0)"""
                args = (term, term)
                if "bvid" in query:
                    where = " WHERE bvid=?"
                    args = (query["bvid"][0],)
                with connect(m.library) as db:
                    count = db.execute("SELECT count(*) FROM videos" + where, args).fetchone()[0]
                    rows = db.execute(
                        "SELECT * FROM videos"
                        + where
                        + " ORDER BY cached_at DESC,rowid DESC LIMIT 20 OFFSET ?",
                        (*args, (page - 1) * 20),
                    )
                    items = [dict(r) for r in rows]
                    for item in items:
                        item["folders"] = [
                            dict(r)
                            for r in db.execute(
                                "SELECT name,active,scanned_at FROM video_folders WHERE bvid=? ORDER BY active DESC,name",
                                (item["bvid"],),
                            )
                        ]
                    attach_status(m.state, items)
                    m.disks.annotate(items)
                    with connect(m.state) as runtime:
                        for item in items:
                            item["copies"] = [
                                r[0]
                                for r in runtime.execute(
                                    "SELECT root FROM replicas WHERE bv=?", (item["bvid"],)
                                )
                            ]
                    return self.respond({"count": count, "items": items})
            if path == "/archive.sqlite3":
                with tempfile.TemporaryDirectory() as temp:
                    out = Path(temp) / "archive.sqlite3"
                    with connect(m.library) as db, connect(out) as dest:
                        db.backup(dest)
                    return self.stream(
                        out,
                        "application/vnd.sqlite3",
                        {"Content-Disposition": 'attachment; filename="archive.sqlite3"'},
                    )
            # Older dashboard tabs use the stored relative file path instead of the stable BV URL.
            path = re.sub(r"^/media/(BV[A-Za-z0-9]{10})_[^/]+/", r"/media/\1/", path)
            asset = re.fullmatch(r"/media/(BV[A-Za-z0-9]{10})/(assets/.*)", path)
            if asset and ASSET.fullmatch(asset[2]):
                folder = m.media_folder(asset[1], asset[2])
                if folder and available(folder) and available(folder / "assets"):
                    target = folder / asset[2]
                    if target.is_file() and not target.is_symlink():
                        return self.stream(target, COVER_TYPES["cover" + target.suffix])
                return self.send_error(404)
            match = re.fullmatch(
                r"/media/(BV[A-Za-z0-9]{10})/(index\.html|cover\.[a-z]+|P\d+-\d+\.(?:mp4|xml|ass))",
                path,
            )
            if match:
                bv, file = match.groups()
                if file.startswith("cover.") and file not in COVER_TYPES:
                    return self.send_error(404)
                folder = m.media_folder(bv, file)
                if folder and available(folder) and file == "index.html":
                    rendered = cached_player(m.library, folder, bv)
                    if rendered is not None:
                        blob = rendered.encode("utf-8")
                        self.headers_for(200, "text/html; charset=utf-8", len(blob))
                        self.wfile.write(blob)
                        return
                if folder and available(folder) and (folder / file).is_file():
                    target = folder / file
                    if target.is_symlink():
                        return self.send_error(404)
                    if file in COVER_TYPES:
                        return self.stream(target, COVER_TYPES[file])
                    if file.endswith((".ass", ".xml")):
                        mime = "application/xml" if file.endswith(".xml") else "text/x-ssa"
                        return self.stream(
                            target,
                            mime + "; charset=utf-8",
                            {"Content-Disposition": f'attachment; filename="{file}"'},
                        )
                    return self.stream(
                        target, "video/mp4" if file.endswith("mp4") else "text/html; charset=utf-8"
                    )
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as ex:  # noqa: BLE001 - Only send sanitized errors to the browser.
            self.respond({"error": reason(ex)}, 400)

    def do_POST(self):
        try:
            m = self.check()
            length = int(self.headers["Content-Length"])
            limit = 2 * 1024 * 1024 if self.path == "/api/preview-delete" else 16384
            if not 0 < length < limit or not self.path.startswith("/api/"):
                raise Problem("无效请求")
            payload = json.loads(self.rfile.read(length))
            name = self.path[5:]
            if name == "check-release":
                return self.respond(check_release())
            if name == "creator-id":
                return self.respond({"uid": creator_id(payload.get("input", ""))})
            if name == "shutdown":
                with m.lock:
                    m.idle()
                    m.due = 0
                    self.respond({"ok": True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
            if name == "open":
                if not m.disks.valid(m.root):
                    raise Problem("缓存目录不可用，请连接磁盘或更改路径")
                if os.name == "nt":
                    os.startfile(m.root)
                else:
                    subprocess.run(["/usr/bin/open", str(m.root)], check=True)
                return self.respond({})
            if name == "choose-path":
                if payload.get("move") is True:
                    return self.respond({"path": choose_directory(m.root.parent, move=True)})
                return self.respond({"path": choose_directory(m.root, payload.get("old") is True)})
            result = m.action(name, payload)
            self.respond(result)
        except Exception as ex:  # noqa: BLE001 - Only send sanitized errors to the browser.
            self.respond({"error": reason(ex)}, 400)


def main():
    os.umask(0o077)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    m = Monitor(*directories())
    server.monitor = m
    threading.Thread(target=m.schedule, daemon=True).start()
    print(f"Bili时光机 · http://{HOST}:{server.server_port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
