"""Local files, offline HTML and dashboard database."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import urlsplit

import httpx
import imageio_ffmpeg

from bili import BV, HEADERS, QUALITIES, Partial, Problem, codec, reason
from danmaku import merge_snapshots, parse, playback_track, render_ass, requested
from inventory import (
    EXTRA_SCHEMA,
    FIELDS,
    append_history,
    capture,
    legacy_history,
    unavailable,
    validate_detail,
)
from replies import ASSET, image_urls, merge_comments, profile, render_comment
from volumes import directory_link, volume

COVER_TYPES = {
    "cover.jpg": "image/jpeg",
    "cover.png": "image/png",
    "cover.webp": "image/webp",
    "cover.gif": "image/gif",
    "cover.avif": "image/avif",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    bvid TEXT PRIMARY KEY, aid INTEGER UNIQUE NOT NULL, title TEXT NOT NULL,
    uploader_uid INTEGER NOT NULL, uploader_name TEXT NOT NULL, description TEXT,
    published_at TEXT NOT NULL, uploaded_at TEXT NOT NULL, cached_at TEXT NOT NULL,
    play_count INTEGER, danmaku_count INTEGER, favorite_folder TEXT NOT NULL,
    quality TEXT, codec TEXT, file_bytes INTEGER, html_path TEXT, parts_json TEXT,
    comment_count INTEGER, comment_status TEXT, comments_pending INTEGER NOT NULL,
    storage_root TEXT NOT NULL, cover_path TEXT
);
CREATE INDEX IF NOT EXISTS by_date ON videos(cached_at);
CREATE INDEX IF NOT EXISTS by_owner ON videos(uploader_uid);
"""
LIBRARY_VIEW = """
CREATE VIEW IF NOT EXISTS 缓存记录 AS SELECT bvid AS BV号,aid AS AV号,title AS 标题,
uploader_uid AS 上传者UID,uploader_name AS 上传者名称,description AS 视频简介,
published_at AS 发布时间, uploaded_at AS 上传时间,cached_at AS 缓存时间,
play_count AS 缓存时播放量,danmaku_count AS 缓存时弹幕量,favorite_folder AS 收藏夹,
quality AS 清晰度, codec AS 视频编码,comment_count AS 已保存评论数,
comment_status AS 评论状态,html_path AS 离线网页,storage_root AS 缓存目录,cover_path AS 封面路径,
like_count AS 缓存时点赞数,coin_count AS 缓存时投币数,favorite_count AS 缓存时收藏数,
share_count AS 缓存时分享数,reply_count AS 缓存时评论总数,duration AS 时长秒,
category AS 分区,tags_json AS 标签,CASE copyright WHEN 1 THEN '自制' WHEN 2 THEN '转载' END AS 版权类型,
uploader_avatar AS UP主头像,uploader_sign AS UP主签名,uploader_followers AS 缓存时粉丝数,
profile_at AS 资料采集时间,video_status AS 视频状态,checked_at AS 状态检查时间,
latest_json AS 最近统计,volume_name AS 卷名,volume_uuid AS 卷标识,
verification AS 文件检查结果,verified_at AS 文件检查时间,
(SELECT group_concat(name,'、') FROM video_folders f WHERE f.bvid=videos.bvid AND active=1) AS 最近所属收藏夹
FROM videos;
"""


def stamp(t=None):
    # A naive astimezone() can probe the previous day for DST, outside Windows'
    # supported time range for comments dated near the Unix epoch.
    d = datetime.now(timezone.utc) if t is None else datetime.fromtimestamp(t, timezone.utc)
    return d.astimezone().isoformat(timespec="seconds")


@contextmanager
def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def open_library(private, default_root):
    """Publish a verified upgrade once, keeping a pre-upgrade SQLite snapshot."""
    path = private / "archive.sqlite3"
    legacy = default_root / path.name
    if path.is_symlink():
        raise Problem("归档数据库不能是符号链接")
    if path.exists() or not (legacy.exists() or legacy.is_symlink()):
        init_library(path, default_root)
        return path

    if legacy.is_symlink() or not legacy.is_file():
        raise Problem("旧数据库路径异常，已停止迁移")
    original = legacy.stat()
    backups = private / "Backups"
    backups.mkdir(mode=0o700, exist_ok=True)
    with connect(legacy) as source:
        columns = {r["name"] for r in source.execute("PRAGMA table_info(videos)")}
        if not {"bvid", "aid", "html_path", "cached_at", "parts_json"} <= columns:
            raise Problem("无法识别旧版归档数据库，已保留原文件")
        count = source.execute("SELECT count(*) FROM videos").fetchone()[0]
        snapshot = Path(tempfile.mkdtemp(prefix="before-database-move-", dir=backups)) / path.name
        with connect(snapshot) as saved:
            source.backup(saved)
            if saved.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise Problem("数据库备份未通过完整性校验，已保留原文件")

    with tempfile.TemporaryDirectory(dir=private) as temp:
        staged = Path(temp) / path.name
        shutil.copyfile(snapshot, staged)
        staged.chmod(0o600)
        init_library(staged, default_root)
        with connect(staged) as db:
            if (
                db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or db.execute("PRAGMA foreign_key_check").fetchone()
                or db.execute("SELECT count(*) FROM videos").fetchone()[0] != count
            ):
                raise Problem("数据库迁移校验失败，已保留原文件")
        current = legacy.lstat()
        if (
            not os.path.samestat(original, current)
            or original.st_mtime_ns != current.st_mtime_ns
            or any(legacy.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal"))
        ):
            raise Problem("旧数据库正在使用或已发生变化，请关闭其他程序后重试")
        # Installing a hard link never overwrites a concurrent launcher's database.
        os.link(staged, path)
    legacy.unlink()
    return path


def init_library(path, default_root=None):
    with connect(path) as db:
        db.executescript("BEGIN IMMEDIATE;" + SCHEMA)
        columns = {r["name"] for r in db.execute("PRAGMA table_info(videos)")}
        if not {"storage_root", "cover_path", *FIELDS} <= columns:
            db.execute("DROP VIEW IF EXISTS 缓存记录")
        if "storage_root" not in columns:
            # Before selectable storage all archives lived next to the database.
            db.execute("ALTER TABLE videos ADD COLUMN storage_root TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE videos SET storage_root=?", (str(default_root or path.parent),))
        if "cover_path" not in columns:
            db.execute("ALTER TABLE videos ADD COLUMN cover_path TEXT")
        for field, kind in FIELDS.items():
            if field not in columns:
                db.execute(f"ALTER TABLE videos ADD COLUMN {field} {kind}")
        if "statistics_json" not in columns:
            db.execute("""UPDATE videos SET statistics_json=json_array(json(latest_json))
             WHERE latest_json IS NOT NULL AND json_valid(latest_json)""")
        if "history_json" not in columns:
            for bv, count, status in db.execute(
                "SELECT bvid, comment_count, comment_status FROM videos"
            ):
                db.execute(
                    "UPDATE videos SET history_json=? WHERE bvid=?",
                    (legacy_history(count, status), bv),
                )
        history_columns = {r["name"] for r in db.execute("PRAGMA table_info(评论更新历史)")}
        if history_columns and "历史留存数" not in history_columns:
            db.execute("DROP VIEW 评论更新历史")
        for statement in EXTRA_SCHEMA.split(";"):
            if statement.strip():
                db.execute(statement)
        db.execute(LIBRARY_VIEW)


def video_folder_name(bv, title):
    # Normalize only the filename, before counting the 60 visible title characters.
    safe = " ".join(title.split())[:60]
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", safe)
    safe = safe.rstrip(" .")
    return f"{bv}_{safe or '未命名'}"


def folder_bvid(name):
    prefix = name.partition("_")[0]
    return prefix if BV.fullmatch(prefix) and "/" not in name else None


def record_folder(record):
    bv = record["bvid"]
    name = (record["html_path"] or "").partition("/")[0]
    return Path(record["storage_root"]) / (name if folder_bvid(name) == bv else bv)


def media_directory(library, bv):
    with connect(library) as db:
        row = db.execute(
            "SELECT bvid,storage_root,html_path FROM videos WHERE bvid=?", (bv,)
        ).fetchone()
    return record_folder(row) if row else None


def download_folder(root, bv, title):
    folder = root / video_folder_name(bv, title)
    # Reuse unfinished parts even if the uploader changed the title between attempts.
    partial = []
    for candidate in root.iterdir():
        if folder_bvid(candidate.name) != bv:
            continue
        if directory_link(candidate) or not candidate.is_dir():
            raise Problem("视频目录无效，请检查缓存保存位置")
        if (candidate / "index.html").exists():
            raise Problem("目标文件夹已有同名归档，请先重新识别缓存库")
        if candidate != folder and (candidate / "parts.json").is_file():
            if folder.exists() and candidate.samefile(folder):
                continue
            partial.append(candidate)
    check_writer()
    if partial:
        if len(partial) > 1 or folder.exists() or directory_link(folder):
            raise Problem("存在同一 BV 号的多个未完成目录，请检查缓存位置")
        partial[0].rename(folder)
    check_writer()
    folder.mkdir(exist_ok=True)
    return folder


guard = ContextVar("archive_guard", default=None)


@contextmanager
def guarded(check):
    token = guard.set(check)
    try:
        check()
        yield
        check()
    finally:
        guard.reset(token)


def check_writer():
    if guard.get():
        guard.get()()


def write(path, data):
    check_writer()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        with tmp.open("wb") as stream:
            stream.write(data if isinstance(data, bytes) else data.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        check_writer()
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def cover_filename(data):
    # The CDN may return a different format from the URL extension.
    if data.startswith(b"\xff\xd8\xff") and data.rstrip().endswith(b"\xff\xd9"):
        return "cover.jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in data[-16:]:
        return "cover.png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "cover.webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "cover.gif"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "cover.avif"
    raise Problem("未收到有效的封面图片")


def save_cover(folder, url):
    if not url:
        return ""
    data = fetch_picture(url, httpx.stream)
    name = cover_filename(data)
    write(folder / name, bytes(data))
    return f"{folder.name}/{name}"


def fetch_picture(url, stream):
    source = urlsplit(url)
    if (
        source.scheme not in ("", "http", "https")
        or not source.hostname
        or not source.hostname.endswith((".hdslb.com", ".biliimg.com", ".bilibili.com"))
        or source.username is not None
        or source.port not in (None, 443)
    ):
        raise Problem("图片地址无效")
    # Keep original bytes, without sending the authenticated API client's cookies.
    data = bytearray()
    with stream(
        "GET", source._replace(scheme="https").geturl(), headers=HEADERS, timeout=15
    ) as res:
        res.raise_for_status()
        if res.status_code != 200:
            raise Problem("图片下载不完整")
        for chunk in res.iter_bytes(65536):
            if len(data) + len(chunk) > 32 * 1024 * 1024:
                raise Problem("图片文件超过 32 MB")
            data.extend(chunk)
    return bytes(data)


def save_assets(folder, rows, report):
    urls = list(dict.fromkeys(url for row in rows for url in image_urls(row)))
    if not urls:
        return 0
    dest = folder / "assets"
    if directory_link(dest):
        raise Problem("评论图片目录无效")
    check_writer()
    dest.mkdir(exist_ok=True)
    existing = {
        path.stem: path.name
        for path in dest.iterdir()
        if path.is_file() and not path.is_symlink() and path.stat().st_size
    }
    saved = {}
    with httpx.Client(timeout=15, follow_redirects=False) as client:

        def fetch(url):
            key = hashlib.sha256(url.encode()).hexdigest()
            try:
                if key in existing:
                    return "assets/" + existing[key]
                data = fetch_picture(url, client.stream)
                filename = key + Path(cover_filename(data)).suffix
                write(dest / filename, data)
                return "assets/" + filename
            except (ValueError, Problem, httpx.HTTPError, OSError):
                return None

        ctx = copy_context()
        with ThreadPoolExecutor(max_workers=4) as workers:
            for i in range(0, len(urls), 16):
                report(f"缓存评论图片 · {i}/{len(urls)}")
                batch = urls[i : i + 16]
                for url, path in zip(
                    batch, workers.map(lambda url: ctx.copy().run(fetch, url), batch)
                ):
                    if path:
                        saved[url] = path
    for row in rows:
        row["assets"] = {url: saved[url] for url in image_urls(row) if url in saved}
    return len(urls) - len(saved)


def with_assets(folder, rows, note, report):
    missing = save_assets(folder, rows, report)
    return note + (f" · {missing} 张图片未能保存" if missing else "")


def download(stream, file, report, meter=None, index=0):
    urls = [stream.get("baseUrl") or stream.get("base_url")]
    urls.extend(stream.get("backupUrl") or stream.get("backup_url") or [])
    error = "没有可用的媒体地址"
    for url in filter(None, urls):
        if url.startswith("http://"):
            url = "https://" + url[7:]
        if urlsplit(url).scheme != "https":
            continue
        try:
            with httpx.stream(
                "GET",
                url,
                headers={**HEADERS, "Accept-Encoding": "identity"},
                timeout=40,
                follow_redirects=True,
            ) as res:
                res.raise_for_status()
                size = int(res.headers.get("content-length", 0))
                full_range = re.fullmatch(
                    r"bytes 0-(\d+)/(\d+)", res.headers.get("content-range", "")
                )
                complete = full_range and int(full_range[1]) + 1 == int(full_range[2]) == size
                if res.status_code != 200 and not (res.status_code == 206 and complete):
                    raise Problem("视频流不完整")
                count = 0
                if meter:
                    meter.update(index, 0, size)
                check_writer()
                with file.open("wb") as out:
                    for chunk in res.iter_bytes(128 * 1024):
                        out.write(chunk)
                        count += len(chunk)
                        if meter:
                            meter.update(index, count, size)
                        report(f"{count / size:.0%}" if size else f"{count / 1048576:.1f} MB")
                if not count or (size and count != size):
                    raise Problem("下载距离预期大小有差异")
                if meter:
                    meter.update(index, count, count)
                return
        except (httpx.HTTPError, Problem) as ex:
            error = reason(ex)
    raise Problem("媒体下载失败 · " + error)


def merge(video, audio, destination, encoding):
    args = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-nostdin",
        "-loglevel",
        "error",
        "-xerror",
        "-y",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-i",
        str(video),
    ]
    if audio:
        args += [
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
        ]
    else:
        args += ["-map", "0:v:0"]
    args += ["-c", "copy", "-movflags", "+faststart"]
    if encoding == "HEVC":
        args += ["-tag:v", "hvc1"]
    tmp = destination.with_suffix(".tmp.mp4")
    try:
        check_writer()
        run = subprocess.run(
            args + [str(tmp)], check=False, capture_output=True, timeout=3600,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if run.returncode or not tmp.stat().st_size:
            raise Problem("FFmpeg 音视频合并失败，请检查剩余空间和视频格式")
        check_writer()
        tmp.replace(destination)
    finally:
        tmp.unlink(missing_ok=True)


def save_parts(api, item, folder, cfg, report):
    parts = []
    manifest = folder / "parts.json"
    old = (
        {p["cid"]: p for p in json.loads(manifest.read_text(encoding="utf8"))}
        if manifest.exists()
        else {}
    )
    pages = item["pages"]
    if len(pages) != item.get("videos", len(pages)):
        raise Problem("分 P 信息不完整")
    for idx, page in enumerate(pages, 1):
        cid = int(page["cid"])
        prefix = f"分 P {idx}/{len(pages)}"
        target = folder / f"P{idx:03d}-{cid}.mp4"
        cached = old.get(cid)
        if (
            cached
            and cached["file"] == target.name
            and not target.is_symlink()
            and target.exists()
            and target.stat().st_size == cached["size"]
        ):
            digest = checksum(target, report, prefix)
            if cached.get("sha256") and cached["sha256"] != digest:
                raise Problem(prefix + " · 已下载文件校验不符，请检查文件")
            cached["sha256"] = digest
            parts.append(cached)
            continue
        report(prefix + " · 获取视频流")
        v, a = api.streams(item, page, cfg)
        quality = QUALITIES.get(v["id"], str(v["id"]))
        enc = codec(v)
        video, audio = folder / "video.part", folder / "audio.part"
        meter = cfg.get("_meter")
        if meter:
            meter.begin(
                f"{item['title']} · {prefix} · {quality}",
                [v, a] if a else [v],
                page.get("duration") or (item.get("duration", 0) if len(pages) == 1 else 0),
            )
        try:
            success = False
            try:
                download(
                    v,
                    video,
                    lambda n, label=f"{prefix} · {quality} {enc} · 视频 ": report(label + n),
                    meter,
                )
                if a:
                    download(
                        a,
                        audio,
                        lambda n, label=prefix: report(label + " · 音频 " + n),
                        meter,
                        1,
                    )
                success = True
            finally:
                if meter:
                    meter.end(success)
            report(prefix + " · 合并音视频")
            merge(video, audio if a else None, target, enc)
        finally:
            video.unlink(missing_ok=True)
            audio.unlink(missing_ok=True)
        parts.append(
            {
                "cid": cid,
                "title": page["part"],
                "file": target.name,
                "quality": quality,
                "codec": enc,
                "width": v.get("width"),
                "height": v.get("height"),
                "size": target.stat().st_size,
                "sha256": checksum(target, report, prefix),
            }
        )
        write(manifest, json.dumps(parts, ensure_ascii=False))
    write(manifest, json.dumps(parts, ensure_ascii=False))
    return parts


def save_danmaku(api, folder, parts, formats, report):
    errors = []
    for idx, part in enumerate(parts, 1):
        if not formats:
            break
        cid = int(part["cid"])
        base = folder / f"P{idx:03d}-{cid}"
        xml, ass = base.with_suffix(".xml"), base.with_suffix(".ass")
        if all(part.get(fmt) and base.with_suffix("." + fmt).is_file() for fmt in formats):
            continue
        report(f"分 P {idx}/{len(parts)} · 保存弹幕")
        try:
            # Reuse an earlier XML snapshot when adding ASS later.
            raw = xml.read_bytes() if xml.exists() else api.danmaku(cid)
            nodes = parse(raw, cid)
            if "xml" in formats:
                if not xml.exists():
                    write(xml, raw)
                part["xml"] = xml.name
            if "ass" in formats:
                if not ass.exists():
                    write(ass, render_ass(nodes, part.get("width"), part.get("height")))
                part["ass"] = ass.name
        except (Problem, httpx.HTTPError, OSError, ValueError) as exc:
            if isinstance(exc, Problem) and exc.code in (-101, -352, -412):
                raise
            errors.append(f"P{idx} · {reason(exc)}")
    return "弹幕待补抓 · " + "，".join(errors[:3]) if errors else ""


def offline(m, parts, rows, folder=None):
    def e(x):
        return escape(str(x))

    def date(iso):
        return e(iso[:16].replace("T", " "))

    def asset(name):
        return (Path(__file__).parent / "static" / name).read_text(encoding="utf-8")

    tracks = [playback_track(folder, part) for part in parts]
    # Plain JSON in a non-executable data block. Even a literal closing script tag stays text.
    data = json.dumps(tracks, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    cover = Path(m.get("cover_path") or "").name
    poster = f' poster="{cover}"' if cover in COVER_TYPES else ""
    cover_link = (
        f'<a class="button" download href="{cover}"><svg><use href="#i-download"/></svg>下载封面</a>'
        if poster
        else ""
    )
    files, choices = [], []
    for i, (p, track) in enumerate(zip(parts, tracks)):
        part_title = f"P{i + 1} · {e(p['title'])}"
        choices.append(f'<a href="{track["file"]}" data-part="{i}">{part_title}</a>')
        downloads = "".join(
            f'<a download href="{name}">{name.split(".")[-1].upper()} 弹幕</a>'
            for name in track["files"]
        )
        files.append(
            f'<div class="toolbar" data-files="{i}"><strong>{part_title}</strong>'
            f"<span>{e(p['quality'])} / {e(p['codec'])} · {p['size'] / 1048576:.1f} MB</span>"
            f'<a download href="{track["file"]}">MP4 视频</a>{downloads}</div>'
        )
    blocks = [render_comment(r, date(stamp(r["time"]))) for r in rows]
    demo = m.get("demo")
    heading = e(m["title"])
    author = e(m["uploader_name"])
    if not demo:
        if BV.fullmatch(m["bvid"]):
            heading = (
                f'<a id="originalVideo" href="https://www.bilibili.com/video/{m["bvid"]}/" '
                f'target="_blank" rel="noopener noreferrer" title="在 B 站打开原视频">{heading}</a>'
            )
        author = profile(m["uploader_uid"], author, "uploader")
    identity = "本地演示" if demo else f"{e(m['bvid'])}　·　av{e(m['aid'])}"
    details = []
    if m.get("favorite_folder"):
        details.append("来源　" + e(m["favorite_folder"]))
    if m.get("uploaded_at"):
        details.append("上传　" + date(m["uploaded_at"]))
    details.append("缓存　" + date(m["cached_at"]))
    for key, label in (
        ("like_count", "点赞"),
        ("coin_count", "投币"),
        ("favorite_count", "收藏"),
        ("share_count", "分享"),
        ("reply_count", "评论总数"),
        ("uploader_followers", "UP 主粉丝"),
    ):
        if m.get(key) is not None:
            details.append(f"{label}　{e(m[key])}")
    for value in (
        m.get("category"),
        {1: "自制", 2: "转载"}.get(m.get("copyright")),
        " · ".join(json.loads(m.get("tags_json") or "[]")),
    ):
        if value:
            details.append(e(value))
    avatar = m.get("uploader_avatar") or ""
    return Template(asset("player.html")).substitute(
        css=asset("offline.css"),
        logo=asset("mark.svg"),
        code=asset("player.js"),
        title=e(m["title"]),
        heading=heading,
        first=tracks[0]["file"],
        poster=poster,
        cover_link=cover_link,
        count=len(parts),
        parts_hidden="hidden" if len(parts) == 1 else "",
        choices="".join(choices),
        views=e(m["play_count"]),
        danmaku=e(m["danmaku_count"]),
        identity=identity,
        initial=f'<img alt="" src="{avatar}">'
        if ASSET.fullmatch(avatar)
        else e(m["uploader_name"][:1]),
        signature=f"<small>{e(m['uploader_sign'])}</small>" if m.get("uploader_sign") else "",
        author=author,
        owner="" if demo else f"UID {e(m['uploader_uid'])}",
        published=date(m["published_at"]),
        description=e(m["description"] or "暂无简介"),
        cached=date(m["cached_at"]),
        details="".join(f"<span>{d}</span>" for d in details),
        files="".join(files),
        comment_count=len(rows),
        status=e(m["comment_status"]),
        comments="".join(blocks) or "<p class='empty'>本地暂无评论</p>",
        tracks=data,
    )


def cached_player(library, folder, bv):
    # Rebuild in memory for older archives too, without modifying their saved snapshots.
    with connect(library) as db:
        record = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
    comments = folder / "comments.json"
    if not record or not comments.is_file() or comments.is_symlink():
        return None
    try:
        if record_folder(record) != folder:
            from locations import recover

            record = recover(folder)
        return offline(
            dict(record),
            json.loads(record["parts_json"]),
            json.loads(comments.read_text(encoding="utf-8")),
            folder,
        )
    except (OSError, ValueError, TypeError, KeyError, Problem):
        return None


def archived_comments(folder, incoming, when, history):
    current = folder / "comments.json"
    backup = folder / "comments.initial.json"
    if current.is_symlink() or backup.is_symlink():
        raise Problem("评论文件路径无效，保留原归档")
    original = current.read_bytes()
    previous = json.loads(original)
    if not isinstance(previous, list):
        raise Problem("原评论文件异常，已停止更新")
    if backup.is_file() and not (history and "retained" in history[-1]):
        # The previous version overwrote comments.json. Recover any IDs left only
        # in the initial backup on the first merge after an upgrade.
        initial = json.loads(backup.read_bytes())
        if not isinstance(initial, list):
            raise Problem("评论备份格式异常，已停止更新")
        previous = merge_comments(initial, previous, when)
    elif previous and not backup.exists():
        write(backup, original)
    return merge_comments(previous, incoming, when)


def publish(folder, dbfile, m, parts, rows, note, pending, event=None, total=None):
    when = stamp()
    if event:
        history = json.loads(m.get("history_json") or "[]")
        rows = archived_comments(folder, rows, when, history)
        retained = sum(bool(row.get("retained_since")) for row in rows)
        if retained:
            note += f" · 本次获取 {len(rows) - retained} 条 · 历史留存 {retained} 条"
    m.update(comment_count=len(rows), comment_status=note, comments_pending=pending)
    if event:
        append_history(m, rows, event, when, total)
    page = offline(m, parts, rows, folder)
    write(folder / "comments.json", json.dumps(rows, ensure_ascii=False))
    write(folder / "index.html", page)
    portable_metadata(folder, m)
    with connect(dbfile) as db:
        db.execute(
            f"INSERT INTO videos ({','.join(m)}) VALUES ({','.join('?' for _ in m)}) "
            "ON CONFLICT(bvid) DO UPDATE SET "
            + ",".join(f"{k}=excluded.{k}" for k in m if k != "bvid"),
            tuple(m.values()),
        )


def portable_metadata(folder, m, progress=None):
    portable = {
        k: v
        for k, v in m.items()
        if k
        not in (
            "storage_root",
            "parts_json",
            "html_path",
            "cover_path",
            "volume_uuid",
            "volume_name",
            "verified_at",
            "verification",
        )
    }
    path = folder / "shicang.json"
    if path.is_symlink():
        raise Problem("归档元数据路径异常")
    if progress is None and path.exists():
        progress = json.loads(path.read_text(encoding="utf8")).get("progress")
    if progress:
        portable["progress"] = progress
    write(path, json.dumps(portable, ensure_ascii=False))


def cache(api, bv, root, dbfile, cfg, report):
    assert BV.fullmatch(bv)
    with connect(dbfile) as db:
        existing = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
    item = None
    if existing:
        folder = record_folder(existing)
        if directory_link(folder) or not folder.is_dir():
            raise Problem("原缓存目录不可用，请检查磁盘连接和目录位置")
        m = dict(existing)
        parts = json.loads(m["parts_json"])
    else:
        item = api.view(bv)
        folder = download_folder(root, bv, item["title"])
        parts = save_parts(api, item, folder, cfg, report)
        report("记录播放、弹幕、评论、收藏、投币和点赞数据")
        item = api.view(bv)
        stat, owner = item["stat"], item["owner"]
        m = {
            "bvid": bv,
            "cover_path": None,
            "storage_root": str(root),
            "aid": item["aid"],
            "title": item["title"],
            "description": item["desc"],
            "uploader_uid": owner["mid"],
            "uploader_name": owner["name"],
            "published_at": stamp(item["pubdate"]),
            "uploaded_at": stamp(item.get("ctime") or item["pubdate"]),
            "cached_at": stamp(),
            "play_count": stat["view"],
            "danmaku_count": stat["danmaku"],
            "favorite_folder": cfg["folder"],
            "html_path": f"{folder.name}/index.html",
            "file_bytes": sum(p["size"] for p in parts),
            "parts_json": json.dumps(parts, ensure_ascii=False),
            "quality": " / ".join(dict.fromkeys(p["quality"] for p in parts)),
            "codec": " / ".join(dict.fromkeys(p["codec"] for p in parts)),
        }
        m.update(disk_fields(root), verification="已建立基准", verified_at=stamp())
        report("记录标签与 UP 主资料")
        enrich(api, m, folder, item)
    cover_error = ""
    if m["cover_path"] is None:
        report("保存视频封面")
        try:
            item = item or api.view(bv)
            m["cover_path"] = save_cover(folder, item.get("pic"))
        except (Problem, httpx.HTTPError, OSError, ValueError) as exc:
            if isinstance(exc, Problem) and exc.code in (-101, -352, -412):
                raise
            cover_error = "封面待补抓 · " + reason(exc)
    if not existing:
        # Make the video available immediately, even for very long comment threads.
        publish(folder, dbfile, m, parts, [], "评论待抓取", 1)
        record_memberships(api, dbfile, m)
    dm_error = save_danmaku(api, folder, parts, requested(cfg), report)
    extras_error = "；".join(filter(None, (cover_error, dm_error)))
    updated = json.dumps(parts, ensure_ascii=False)
    parts_changed = updated != m["parts_json"]
    if parts_changed:
        m["parts_json"] = updated
        write(folder / "parts.json", updated)
    if parts_changed or (existing and m["cover_path"] != existing["cover_path"]):
        saved_rows = json.loads((folder / "comments.json").read_text(encoding="utf-8"))
        publish(
            folder,
            dbfile,
            m,
            parts,
            saved_rows,
            m["comment_status"],
            m["comments_pending"],
        )
    if not m["comments_pending"]:
        return extras_error
    total = (item or api.view(bv))["stat"].get("reply")
    expected = total or 0
    try:
        rows, note = api.comments(m["aid"], cfg["limit"], report, expected)
        pending = 0
    except Partial as ex:
        rows, note, pending = ex.rows, "评论待补抓 · " + str(ex), 1
        if not existing or rows:
            note = with_assets(folder, rows, note, report)
            publish(folder, dbfile, m, parts, rows, note, pending, "部分保存", total)
        if isinstance(ex.__cause__, Problem) and ex.__cause__.code in (
            -101,
            -352,
            -412,
        ):
            raise ex.__cause__
        return "；".join(filter(None, (extras_error, note)))
    note = with_assets(folder, rows, note, report)
    publish(
        folder,
        dbfile,
        m,
        parts,
        rows,
        note,
        pending,
        "补抓" if existing else "首次缓存",
        total,
    )
    return extras_error


def refresh_comments(api, library, bv, limit, report, *, fetch_metadata=True, total=None):
    with connect(library) as db:
        record = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
    if not record:
        raise Problem("找不到原视频记录")
    folder = record_folder(record)
    if directory_link(folder) or not folder.is_dir():
        raise Problem("缓存目录不可用")
    try:
        rows, note = api.comments(record["aid"], limit, report, record["comment_count"])
    except Partial as ex:
        if isinstance(ex.__cause__, Problem):
            raise ex.__cause__
        raise Problem(str(ex)) from ex
    if "关闭或不可见" in note or (record["comment_count"] and not rows):
        raise Problem("评论暂不可见")
    note = with_assets(folder, rows, note, report)
    m = dict(record)
    if fetch_metadata:
        report("读取视频当前统计")
        try:
            total = enrich(api, m, folder)
        except (httpx.HTTPError, Problem, ValueError, TypeError, KeyError):
            pass
    report("保存更新后的评论")
    publish(
        folder,
        library,
        m,
        json.loads(record["parts_json"]),
        rows,
        note + " · 更新于 " + stamp()[:16].replace("T", " "),
        0,
        "更新",
        total,
    )


def disk_fields(root):
    info = volume(root)
    return {key: info.get(key) for key in ("volume_uuid", "volume_name")}


def checksum(path, report, label):
    if path.is_symlink() or not path.is_file():
        raise Problem("视频文件不可用")
    digest = hashlib.sha256()
    before = path.stat()
    with path.open("rb") as src:
        while True:
            report(f"{label} · SHA-256 · {src.tell() * 100 // max(1, before.st_size)}%")
            chunk = src.read(4 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ):
        raise Problem("校验期间文件发生变化，请重试")
    return digest.hexdigest()


def verify_video(library, m, report):
    folder = record_folder(m)
    if directory_link(folder) or not folder.is_dir():
        raise Problem("缓存目录不可用")
    parts = json.loads(m["parts_json"])
    if not parts:
        raise Problem("缺少分 P 记录")
    baseline = False
    errors = []
    for i, p in enumerate(parts, 1):
        file = f"P{i:03d}-{int(p['cid'])}.mp4"
        path = folder / file
        if p["file"] != file or path.is_symlink() or not path.is_file():
            errors.append(f"P{i} 文件缺失或无效")
        elif path.stat().st_size != int(p["size"]):
            errors.append(f"P{i} 大小不符")
        else:
            actual = checksum(path, report, f"分 P {i}/{len(parts)}")
            if not p.get("sha256"):
                baseline = True
                p["sha256"] = actual
            elif actual != p["sha256"]:
                errors.append(f"P{i} 校验不符")
    check_writer()
    result = "、".join(errors) if errors else ("已建立基准" if baseline else "校验通过")
    with connect(library) as db:
        db.execute(
            "UPDATE videos SET verified_at=?,verification=?,parts_json=? WHERE bvid=?",
            (
                stamp(),
                result,
                m["parts_json"] if errors else json.dumps(parts, ensure_ascii=False),
                m["bvid"],
            ),
        )
    if errors:
        raise Problem(result)
    if baseline:
        write(folder / "parts.json", json.dumps(parts, ensure_ascii=False))
    return result


def enrich(api, m, folder, initial_item=None):
    initial = initial_item is not None
    bv = m["bvid"]
    try:
        data = validate_detail(api.detail(bv), bv)
    except (Problem, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        if not initial:
            if isinstance(exc, Problem) and unavailable(exc.code):
                m.update(video_status=unavailable(exc.code), checked_at=stamp())
                return None
            raise
        data = {}
    when = m["cached_at"] if initial else stamp()
    avatar = capture(m, initial_item if initial else data["View"], data, when, initial)
    if folder and avatar and isinstance(avatar, str) and not m.get("uploader_avatar"):
        dest = folder / "assets"
        try:
            if not directory_link(dest):
                check_writer()
                dest.mkdir(exist_ok=True)
                blob = fetch_picture(avatar, httpx.stream)
                name = hashlib.sha256(blob).hexdigest() + Path(cover_filename(blob)).suffix
                write(dest / name, blob)
                m["uploader_avatar"] = "assets/" + name
                m["profile_at"] = m.get("profile_at") or when
        except (OSError, ValueError, Problem, httpx.HTTPError):
            pass
    return json.loads(m["latest_json"])["reply"]


def record_memberships(api, library, m):
    uid = getattr(api, "uid", None)
    if type(uid) is not int or not uid:
        return
    try:
        folders = api.memberships(m["aid"])
    except (Problem, httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, Problem) and exc.code in (-101, -352, -412):
            raise
        return  # Keep the last complete observation if membership is not available.
    bv = m["bvid"]
    when = stamp()
    with connect(library) as db:
        db.execute(
            "UPDATE video_folders SET active=0,scanned_at=? WHERE uid=? AND bvid=?", (when, uid, bv)
        )
        db.executemany(
            """INSERT INTO video_folders(bvid,uid,fid,name,scanned_at,active) VALUES(?,?,?,?,?,1)
                       ON CONFLICT(bvid,uid,fid) DO UPDATE SET name=excluded.name,
                       scanned_at=excluded.scanned_at,active=1""",
            ((bv, uid, fid, name, when) for fid, name in folders.items()),
        )


def update_metadata(api, library, m):
    folder = record_folder(m)
    local = not directory_link(folder) and folder.is_dir()
    before = (
        m.get("uploader_avatar"),
        m.get("uploader_sign"),
        m.get("category"),
        m.get("tags_json"),
    )
    enrich(api, m, folder if local else None)
    check_writer()
    keys = [k for k in FIELDS if k in m]
    with connect(library) as db:
        db.execute(
            "UPDATE videos SET " + ",".join(k + "=?" for k in keys) + " WHERE bvid=?",
            [m[k] for k in keys] + [m["bvid"]],
        )
    record_memberships(api, library, m)
    if local:
        portable_metadata(folder, m)
        if before == (
            m.get("uploader_avatar"),
            m.get("uploader_sign"),
            m.get("category"),
            m.get("tags_json"),
        ):
            return m["video_status"]
        page = cached_player(library, folder, m["bvid"])
        if page:
            write(folder / "index.html", page)
    return m["video_status"]


def refresh_danmaku(api, library, bv, formats, report):
    """Validate all parts before publishing fresh sidecars. Never touch the MP4 files."""
    if not formats:
        raise Problem("请先启用 XML 或 ASS 弹幕文件")
    with connect(library) as db:
        record = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
    if not record:
        raise Problem("找不到原视频记录")
    folder = record_folder(record)
    if directory_link(folder) or not folder.is_dir():
        raise Problem("缓存目录不可用")
    parts = json.loads(record["parts_json"])
    if not parts:
        raise Problem("没有可用的分 P")
    history = folder / "danmaku-history"
    if directory_link(history):
        raise Problem("弹幕备份目录无效")
    check_writer()
    with tempfile.TemporaryDirectory(dir=folder, prefix=".dm-") as pending:
        stage = Path(pending)
        for i, part in enumerate(parts, 1):
            cid = int(part["cid"])
            base = f"P{i:03d}-{cid}"
            if part["file"] != base + ".mp4":
                raise Problem("分 P 文件名不匹配")
            report(f"分 P {i}/{len(parts)}")
            raw = api.danmaku(cid)
            nodes = parse(raw, cid)
            if not nodes and playback_track(folder, part)["events"]:
                raise Problem("未返回弹幕，保留上次快照")
            nodes = merge_snapshots(folder, part, nodes)
            part["dm_history"] = True
            for fmt in formats:
                name = base + "." + fmt
                file = folder / name
                if file.is_symlink():
                    raise Problem("弹幕文件路径无效")
                data = (
                    raw
                    if fmt == "xml"
                    else render_ass(nodes, part.get("width"), part.get("height")).encode()
                )
                if file.is_file():
                    old = file.read_bytes()
                    if old == data:
                        part[fmt] = name
                        continue
                    check_writer()
                    history.mkdir(exist_ok=True)
                    backup = history / (base + "." + hashlib.sha256(old).hexdigest() + "." + fmt)
                    if not backup.exists():
                        write(backup, old)
                write(stage / name, data)
                part[fmt] = name
            part["dm_prefer"] = "xml" if "xml" in formats else "ass"
        report("保存弹幕与离线页面")
        for path in stage.iterdir():
            check_writer()
            path.replace(folder / path.name)
    manifest = json.dumps(parts, ensure_ascii=False)
    write(folder / "parts.json", manifest)
    with connect(library) as db:
        db.execute("UPDATE videos SET parts_json=? WHERE bvid=?", (manifest, bv))
    html = cached_player(library, folder, bv)
    if html:
        write(folder / "index.html", html)
