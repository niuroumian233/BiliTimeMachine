"""Find complete Shicang archives without moving files or following directory links."""

import json
import os
import re
import sqlite3
from datetime import datetime
from html import unescape
from pathlib import Path

from archive import (
    COVER_TYPES,
    connect,
    disk_fields,
    folder_bvid,
    record_folder,
    stamp,
    video_folder_name,
)
from bili import Problem
from inventory import legacy_history, portable_fields
from volumes import directory_link


def available(root):
    try:
        return not directory_link(root) and root.is_dir()
    except OSError:
        return False


def check_storage_paths(private, roots):
    """Keep both databases and their backups outside every media library."""
    for root in roots:
        path = root.resolve()
        if (
            path.is_relative_to(private)
            or private.is_relative_to(path)
            # Also catch macOS case variants and filesystem aliases.
            or (available(path) and any(path.samefile(p) for p in [private, *private.parents]))
            or any(available(p) and p.samefile(private) for p in path.parents)
        ):
            raise Problem("缓存库与Bili时光机的应用数据目录不能相同或相互包含，请选择其他文件夹")


def old_directories(paths, main, previous):
    if not isinstance(paths, list):
        raise Problem("旧缓存库路径列表无效")
    result = []
    for text in paths:
        if not isinstance(text, str) or not text.strip() or any(c in text for c in "\r\n\0"):
            raise Problem("请选择旧缓存库文件夹或填写完整路径")
        try:
            path = Path(text).expanduser()
            if not path.is_absolute():
                raise Problem("旧缓存库需要完整路径")
            if path not in previous or available(path):
                path = path.resolve(strict=True)
                if not path.is_dir():
                    raise Problem("请选择文件夹，不能选择单个文件")
                with os.scandir(path):
                    pass
                if folder_bvid(path.name) and (path / "parts.json").is_file():
                    raise Problem("请选择包含 BV 文件夹的上一级目录")
        except (OSError, RuntimeError, ValueError) as ex:
            raise Problem(f"无法读取旧缓存库，请检查目录和磁盘连接 · {text}") from ex
        if (
            path == main
            or path in result
            or (
                available(path)
                and any(available(other) and path.samefile(other) for other in [main, *result])
            )
        ):
            raise Problem("主位置和各旧缓存库不能重复")
        result.append(path)
    return result


def plain(path):
    return not path.is_symlink() and path.is_file()


def complete(folder, parts):
    if not available(folder) or not isinstance(parts, list) or not parts:
        return False
    for n, p in enumerate(parts, 1):
        name = f"P{n:03d}-{int(p['cid'])}.mp4"
        if p["file"] != name or int(p["size"]) <= 0:
            return False
        video = folder / name
        if not plain(video) or video.stat().st_size != int(p["size"]):
            return False
    return True


def legacy_metadata(folder):
    # Older archives have no portable metadata file. Read only Shicang's escaped HTML fields.
    with (folder / "index.html").open(encoding="utf8") as page:
        text = page.read(512 * 1024)
    title = re.search(r"<title>([^<]+) · (?:拾藏|Bili时光机)</title>", text)
    if not title:
        raise ValueError

    def find(pattern, default=""):
        m = re.search(pattern, text)
        return unescape(m[1]) if m else default

    def date(label, default):
        value = find(label + r"\s*(\d{4}-\d\d-\d\d \d\d:\d\d)")
        return datetime.fromisoformat(value).astimezone().isoformat() if value else default

    bv = folder_bvid(folder.name)
    aid = int(find(re.escape(bv) + r"\s*·\s*av(\d+)"))
    published = date("发布于", "")
    return {
        "bvid": bv,
        "aid": aid,
        "title": unescape(title[1]),
        "uploader_name": find(
            r'<div class="author">[^<]*<span[^>]*>[^<]*</span><b>(?:<a [^>]+>)?([^<]+)'
        ),
        "uploader_uid": int(find(r"<small>UID (\d+)</small>")),
        "play_count": int(find(r"(\d+) 播放</span>", "0")),
        "danmaku_count": int(find(r"(\d+) 弹幕</span>", "0")),
        "description": find(r"<h2>视频简介</h2>\s*<p>([^<]*)</p>"),
        "published_at": published,
        "uploaded_at": date("上传", published),
        "cached_at": date("缓存于?", stamp((folder / "index.html").stat().st_mtime)),
        "favorite_folder": find(r"<span>(?:来源|收藏夹)　([^<]+)</span>", "旧缓存库"),
    }


def recover(folder):
    bv = folder_bvid(folder.name)
    if not all(plain(folder / n) for n in ("parts.json", "comments.json", "index.html")):
        raise ValueError
    meta = folder / "shicang.json"
    data = json.loads(meta.read_text(encoding="utf8")) if plain(meta) else legacy_metadata(folder)
    parts = json.loads((folder / "parts.json").read_text(encoding="utf8"))
    if data["bvid"] != bv or not complete(folder, parts):
        raise ValueError
    rows = json.loads((folder / "comments.json").read_text(encoding="utf8"))
    if not isinstance(rows, list) or not all(
        isinstance(r, dict) and {"name", "uid", "text", "time", "likes", "parent"} <= r.keys()
        for r in rows
    ):
        raise ValueError
    values = {
        k: data[k]
        for k in (
            "bvid",
            "aid",
            "title",
            "uploader_name",
            "uploader_uid",
            "description",
            "published_at",
            "uploaded_at",
            "cached_at",
            "play_count",
            "danmaku_count",
            "favorite_folder",
        )
    }
    for k in ("aid", "uploader_uid", "play_count", "danmaku_count"):
        values[k] = int(values[k])
    for k in ("title", "uploader_name", "published_at", "uploaded_at", "cached_at"):
        if not isinstance(values[k], str) or not values[k]:
            raise ValueError
    for p in parts:
        if not isinstance(p.get("title"), str):
            raise TypeError
        for ext in ("xml", "ass"):
            name = Path(p["file"]).with_suffix("." + ext).name
            if plain(folder / name):
                p[ext] = name
            else:
                p.pop(ext, None)
    cover = next((name for name in COVER_TYPES if plain(folder / name)), None)
    values.update(
        storage_root=str(folder.parent),
        html_path=folder.name + "/index.html",
        cover_path=f"{folder.name}/{cover}" if cover else "",
        parts_json=json.dumps(parts, ensure_ascii=False),
        file_bytes=sum(int(p["size"]) for p in parts),
        quality=" / ".join(dict.fromkeys(p["quality"] for p in parts)),
        codec=" / ".join(dict.fromkeys(p["codec"] for p in parts)),
        comment_count=len(rows),
        comment_status=data.get("comment_status") or "已从旧缓存库识别",
        comments_pending=int(bool(data.get("comments_pending"))),
    )
    values.update(portable_fields(data))
    values.setdefault("history_json", legacy_history(len(rows), values["comment_status"]))
    return values


def update_location(db, record, folder, disk=None):
    disk = disk or disk_fields(folder.parent)
    cover = record["cover_path"]
    if cover:
        cover = f"{folder.name}/{Path(cover).name}"
    return db.execute(
        "UPDATE videos SET storage_root=?,html_path=?,cover_path=?,volume_uuid=?,volume_name=?,verified_at=NULL,verification=NULL WHERE bvid=? AND storage_root=? AND html_path IS ?",
        (
            str(folder.parent),
            f"{folder.name}/index.html",
            cover,
            disk["volume_uuid"],
            disk["volume_name"],
            record["bvid"],
            record["storage_root"],
            record["html_path"],
        ),
    ).rowcount


def rename_legacy(library):
    """One-time upgrade of complete, indexed BV-only folders while the service is stopped."""
    renamed = []
    try:
        with connect(library) as db:
            db.execute("BEGIN IMMEDIATE")
            for record in db.execute("SELECT * FROM videos").fetchall():
                old = record_folder(record)
                if (
                    old.name != record["bvid"]
                    or not complete(old, json.loads(record["parts_json"]))
                    or not plain(old / "index.html")
                ):
                    continue
                new = old.with_name(video_folder_name(record["bvid"], record["title"]))
                if new.exists() or directory_link(new):
                    raise Problem(f"{record['bvid']} 的目标目录已存在，未覆盖")
                old.rename(new)
                renamed.append((old, new))
                if not update_location(db, record, new):
                    raise Problem("缓存记录已变更，取消改名")
    except BaseException:
        for old, new in reversed(renamed):
            if not old.exists() and not directory_link(old):
                new.rename(old)
        raise
    return len(renamed)


def reconcile(library, main, old, *, only=None, blocked=(), copies=None, pinned=()):
    """Keep a working recorded location. Otherwise prefer main, then old roots in order."""
    roots = [root for root in (main, *old) if root not in blocked]
    summary = {"moved": 0, "added": 0, "skipped": 0, "offline": len({main, *old} & set(blocked))}
    with connect(library) as db:
        sql = "SELECT bvid,storage_root,html_path,cover_path,parts_json FROM videos"
        rows = db.execute(sql + " WHERE bvid=?", (only,)) if only else db.execute(sql)
        records = {r["bvid"]: r for r in rows}
    if only and only in records:
        record = records[only]
        try:
            if record_folder(record).parent in roots and complete(
                record_folder(record), json.loads(record["parts_json"])
            ):
                return summary
        except (ValueError, TypeError, KeyError, OSError):
            pass
    changes = {}
    imports = []
    seen = set()
    for root in roots:
        try:
            if not available(root):
                summary["offline"] += 1
                continue
            candidates = sorted(
                folder
                for folder in root.iterdir()
                if folder_bvid(folder.name) and (not only or folder_bvid(folder.name) == only)
            )
        except OSError:
            summary["offline"] += 1
            continue
        for folder in candidates:
            bv = folder_bvid(folder.name)
            try:
                if not available(folder):
                    summary["skipped"] += 1
                    continue
                if copies is not None:
                    manifest = folder / "parts.json"
                    if not plain(manifest) or not complete(
                        folder, json.loads(manifest.read_bytes())
                    ):
                        summary["skipped"] += 1
                        continue
                    copies.append((bv, str(root), folder.name))
                if bv in seen:
                    continue
                record = records.get(bv)
                if record:
                    previous = record_folder(record)
                    if previous == folder or bv in pinned:
                        continue
                    parts = json.loads(record["parts_json"])
                    if (
                        previous.parent in roots
                        and available(previous.parent)
                        and complete(previous, parts)
                    ):
                        seen.add(bv)
                        continue
                    if not complete(folder, parts):
                        summary["skipped"] += 1
                        continue
                    changes[bv] = folder
                elif not only:
                    imports.append(recover(folder))
                seen.add(bv)
            except (
                ValueError,
                TypeError,
                KeyError,
                OSError,
                OverflowError,
                AttributeError,
            ):
                summary["skipped"] += 1
    disks = {
        root: disk_fields(root)
        for root in {p.parent for p in changes.values()}
        | {Path(d["storage_root"]) for d in imports}
    }
    with connect(library) as db:
        for bv, folder in changes.items():
            summary["moved"] += update_location(db, records[bv], folder, disks[folder.parent])
        for data in imports:
            try:
                data.update(disks[Path(data["storage_root"])])
                result = db.execute(
                    f"INSERT OR IGNORE INTO videos ({','.join(data)}) VALUES ({','.join('?' for _ in data)})",
                    tuple(data.values()),
                )
                summary["added"] += result.rowcount
                summary["skipped"] += 1 - result.rowcount
            except (OverflowError, sqlite3.ProgrammingError):
                summary["skipped"] += 1
    return summary
