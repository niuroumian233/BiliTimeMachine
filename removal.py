"""Move selected indexed archives to the system Trash or Recycle Bin."""

import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

from archive import COVER_TYPES, connect, folder_bvid, record_folder
from bili import BV, Problem, reason
from locations import available, check_storage_paths
from migration import identity, inventory
from replies import ASSET
from volumes import volume

SIDECARS = {"comments.json", "comments.initial.json", "index.html", "parts.json", "shicang.json"}
MAC_TRASH = None
TRASH_NAME = "回收站" if os.name == "nt" else "废纸篓"
HISTORY = re.compile(r"danmaku-history/P[0-9]{3,}-[0-9]+\.[a-f0-9]{64}\.(?:xml|ass)")


def trash(folder):
    if os.name == "nt":
        # RECYCLEONDELETE requests a recycle operation. Do not fall back to unlink.
        from send2trash.win.modern import send2trash

        try:
            send2trash(str(folder))
        except OSError as exc:
            raise Problem("系统回收站不可用，已保留记录") from exc
        if os.path.lexists(folder):
            raise Problem("文件夹仍在原处，已保留记录")
        return
    if MAC_TRASH:
        command = [str(MAC_TRASH), str(folder)]
    elif Path("/usr/bin/trash").is_file():
        command = ["/usr/bin/trash", str(folder)]
    else:
        # Older macOS versions provide the same operation through Foundation.
        command = [
            "/usr/bin/swift",
            "-e",
            "import Foundation; try FileManager.default.trashItem(at: URL(fileURLWithPath: CommandLine.arguments.last!), resultingItemURL: nil)",
            str(folder),
        ]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=60)
        if os.path.lexists(folder):
            raise Problem("文件夹仍在原处，已保留记录")
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem("无法移到废纸篓，请检查磁盘、权限和系统工具") from exc


def inspect_archive(m, row):
    bv = row["bvid"]
    folder = record_folder(row)
    root = folder.parent
    if not m.writable(root):
        raise Problem("请连接原磁盘并确认已接管写入")
    if (
        folder_bvid(folder.name) != bv
        or row["html_path"] != folder.name + "/index.html"
        or not available(folder)
        or folder.resolve(strict=True) != folder
        or os.path.ismount(folder)
        or any(p.is_relative_to(folder) for p in (m.root, *m.old_roots))
    ):
        raise Problem("视频目录缺失、嵌套或路径异常，请重新识别")
    check_storage_paths(m.library.parent, [root])
    if (
        row["volume_uuid"]
        and root.is_relative_to("/Volumes")
        and volume(root).get("volume_uuid") != row["volume_uuid"]
    ):
        raise Problem("磁盘与缓存记录不一致")
    files = inventory(folder)
    if not all(files.get(Path(n)) for n in ("index.html", "parts.json")):
        raise Problem("缺少离线页或分 P 清单，无法确认归档")
    try:
        manifest = json.loads((folder / "parts.json").read_text(encoding="utf8"))
        parts = json.loads(row["parts_json"])
        expected = [f"P{i:03d}-{int(p['cid'])}" for i, p in enumerate(parts, 1)]
        if not expected or [p["file"] for p in manifest] != [n + ".mp4" for n in expected]:
            raise ValueError
        if (
            Path("shicang.json") in files
            and json.loads((folder / "shicang.json").read_text(encoding="utf8"))["bvid"] != bv
        ):
            raise ValueError
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise Problem("视频与归档清单不匹配") from exc
    allowed = (
        SIDECARS
        | set(COVER_TYPES)
        | {base + ext for base in expected for ext in (".mp4", ".xml", ".ass")}
    )
    digest = hashlib.sha256()
    digest.update(repr((folder, identity(folder), row["cached_at"], row["title"])).encode())
    size = 0
    for path, info in sorted(files.items()):
        name = path.as_posix()
        if info is None:
            safe = name in ("assets", "danmaku-history")
        else:
            size += info[2]
            safe = (
                name in allowed
                or path.name == ".DS_Store"
                or ASSET.fullmatch(name)
                or HISTORY.fullmatch(name)
            )
        if not safe:
            raise Problem(f"含有额外文件或目录，请先移出 · {name}")
        digest.update(repr((name, info)).encode())
    return folder, size, digest.digest()


def preview(m, ids):
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(b, str) and BV.fullmatch(b) for b in ids)
    ):
        raise Problem("请选择有效的缓存视频")
    entries, items, skipped = {}, [], []
    with connect(m.library) as db:
        for bv in dict.fromkeys(ids):
            row = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
            try:
                if not row:
                    raise Problem("缓存记录已变更，请刷新")
                folder, size, signature = inspect_archive(m, row)
            except (OSError, Problem, RuntimeError) as exc:
                skipped.append({"bvid": bv, "error": reason(exc)})
                continue
            entries[bv] = signature
            items.append({"bvid": bv, "title": row["title"], "path": str(folder), "size": size})
    token = secrets.token_urlsafe() if entries else None
    m.delete_preview = (token, time.monotonic(), entries) if entries else None
    return {"token": token, "items": items, "skipped": skipped}


def execute(m, token, never_cache):
    if type(never_cache) is not bool:
        raise Problem("请选择是否以后不再缓存此视频")
    if not m.delete_preview or not token or m.delete_preview[0] != token:
        raise Problem("请先确认要删除的视频")
    _, created, entries = m.delete_preview
    m.delete_preview = None
    if time.monotonic() - created > 300:
        raise Problem("确认已过期，请重新选择删除")
    removed, failed = [], []
    # Commit each successful move independently. Refused moves retain their records and jobs.
    with connect(m.library) as db:
        db.execute("ATTACH DATABASE ? AS runtime", (str(m.state),))
        for bv, signature in entries.items():
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
                    if not row:
                        raise Problem("缓存记录已变更")
                    folder, _, current = inspect_archive(m, row)
                    if current != signature:
                        raise Problem("视频目录已变更，请重新确认")
                    db.execute("DELETE FROM runtime.dismissed WHERE bv=?", (bv,))
                    if never_cache:
                        db.execute(
                            "INSERT OR IGNORE INTO runtime.cache_exclusions VALUES(?)", (bv,)
                        )
                    else:
                        db.execute("DELETE FROM runtime.cache_exclusions WHERE bv=?", (bv,))
                    for table in ("jobs", "reviews", "video_plans"):
                        db.execute(f"DELETE FROM runtime.{table} WHERE bv=?", (bv,))
                    db.execute("DELETE FROM videos WHERE bvid=?", (bv,))
                    db.execute(
                        "DELETE FROM runtime.replicas WHERE bv=? AND root=?",
                        (bv, str(folder.parent)),
                    )
                    if not m.writable(folder.parent):
                        raise Problem("写入权限已变化")
                    trash(folder)
                removed.append(bv)
            except (OSError, Problem, RuntimeError) as exc:
                failed.append({"bvid": bv, "error": reason(exc)})
    return {"removed": removed, "failed": failed}
