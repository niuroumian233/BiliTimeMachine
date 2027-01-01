"""Move only complete Shicang video directories, keeping source files through commit."""

import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path

from archive import connect, folder_bvid, record_folder, write
from bili import Problem
from locations import available, check_storage_paths, complete, plain, recover
from storage import MARKER, claim, read_marker
from volumes import directory_link, volume


def identity(path):
    s = path.lstat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def inventory(folder):
    files = {}

    def failed(exc):
        raise exc

    for directory, dirs, names in os.walk(folder, onerror=failed):
        for name in sorted(dirs + names):
            path = Path(directory) / name
            mode = path.lstat().st_mode
            if not (
                stat.S_ISREG(mode)
                or stat.S_ISDIR(mode) and not directory_link(path) and not os.path.ismount(path)
            ):
                raise Problem(f"归档内有链接、挂载点或特殊文件，无法迁移 · {name}")
            files[path.relative_to(folder)] = None if stat.S_ISDIR(mode) else identity(path)
    return files


def destinations(roots, selected, target, merge):
    if not selected or not selected.issubset(roots):
        raise Problem("请选择已配置的缓存库")
    if any(folder_bvid(p.name) and (p / "parts.json").exists() for p in [target, *target.parents]):
        raise Problem("请选择视频文件夹的上一级目录")
    mapped = {}
    used = set()
    for root in roots:
        if root not in selected:
            continue
        if not available(root) or root.resolve() != root:
            raise Problem(f"缓存库不可用 · {root}")
        if target.is_relative_to(root) and target != root:
            raise Problem("目标不能在待迁移的缓存库内")
        if merge:
            mapped[root] = target
        else:
            if root == target:
                raise Problem("独立迁移请选择新的目标目录")
            name = root.name or "Bili时光机"
            dest = target / name
            n = 2
            while dest.exists() or directory_link(dest) or dest.name.casefold() in used:
                dest = target / f"{name} ({n})"
                n += 1
            used.add(dest.name.casefold())
            mapped[root] = dest
    if all(k == v for k, v in mapped.items()):
        raise Problem("已位于该位置，请选择其他目标")
    # Preserve the primary role and relative order of unselected roots.
    result = list(dict.fromkeys(mapped.get(r, r) for r in roots))
    return mapped, result


def prepare(m, payload):
    raw = payload.get("sources")
    target = payload.get("target")
    merge = payload.get("merge")
    if (
        type(merge) is not bool
        or not isinstance(raw, list)
        or not all(isinstance(x, str) for x in raw)
        or not isinstance(target, str)
        or not target.strip()
        or any(c in target for c in "\r\n\0")
    ):
        raise Problem("请选择缓存库、目标路径和迁移方式")
    roots = [m.root, *m.old_roots]
    selected = {Path(x) for x in raw}
    if selected & m.blocked:
        raise Problem("请选择已连接的缓存库")
    if any(not m.writable(r) for r in selected):
        raise Problem("迁移前请先接管所选缓存库的写入权限")
    target = Path(target).expanduser()
    if not target.is_absolute() or not target.is_dir() or not os.access(target, os.W_OK):
        raise Problem("请选择已存在、可写的完整目标路径")
    target = target.resolve(strict=True)
    if target in m.blocked:
        raise Problem("目标位置的原磁盘未连接")
    if any(target != root and available(root) and target.samefile(root) for root in roots):
        raise Problem("该路径与已有缓存库相同，请使用已配置的路径")
    mapped, result = destinations(roots, selected, target, merge)
    check_storage_paths(m.library.parent, mapped.values())
    if merge and (target in roots or read_marker(target)) and not m.writable(target):
        raise Problem("目标缓存库请先添加并接管写入")
    target_disk = target.stat().st_dev
    with connect(m.library) as db:
        indexed = {r["bvid"]: r for r in db.execute("SELECT * FROM videos")}
    by_path = {record_folder(r): r for r in indexed.values()}
    reserved = set(indexed)
    for bv, row in indexed.items():
        if Path(row["storage_root"]) == target and not available(record_folder(row)):
            raise Problem(f"{bv} 的目标库记录已失效，请先重新识别")
    known = {folder_bvid(p.name) for p in target.iterdir()} if merge else set()
    entries = []
    layout = []
    size = required = 0
    for root, dest in mapped.items():
        count = 0
        if root != dest:
            if not os.access(root, os.W_OK):
                raise Problem(f"源目录无写入权限 · {root}")
            for path in sorted(root.iterdir()):
                bv = folder_bvid(path.name)
                if not bv:
                    continue
                if not available(path) or os.path.ismount(path):
                    raise Problem(f"源目录不是普通视频文件夹 · {path.name}")
                if merge and bv in known:
                    raise Problem(f"存在重复的 {bv}，未覆盖。请检查目标或选择保持独立。")
                known.add(bv)
                if not all(
                    plain(path / name) for name in ("index.html", "comments.json", "parts.json")
                ):
                    raise Problem(f"{bv} 缺少归档文件，补齐后再迁移")
                row = by_path.get(path)
                imported = None
                try:
                    if row is None:
                        imported = recover(path)
                        parts = json.loads(imported["parts_json"])
                    else:
                        parts = json.loads(row["parts_json"])
                        if not complete(path, parts):
                            raise ValueError
                except (KeyError, TypeError, ValueError, OverflowError) as exc:
                    raise Problem(f"{bv} 归档不完整，请检查视频和分 P 清单") from exc
                files = inventory(path)
                hashes = {p["file"]: p.get("sha256") for p in parts}
                amount = sum(v[2] for v in files.values() if v)
                size += amount
                if path.stat().st_dev != target_disk:
                    required += amount
                entries.append(
                    (
                        path,
                        dest / path.name,
                        files,
                        hashes,
                        imported if bv not in reserved else None,
                    )
                )
                reserved.add(bv)
                count += 1
            if any(p.parent == root and not available(p) for p in by_path):
                raise Problem(f"{root.name} 中有已登记但未找到的归档，请先重新识别")
        layout.append({"source": str(root), "dest": str(dest), "count": count})
    if required > shutil.disk_usage(target).free:
        raise Problem("目标磁盘剩余空间不足")
    summary = {
        "layout": layout,
        "count": len(entries),
        "size": size,
        "root": str(result[0]),
        "old_paths": [str(r) for r in result[1:]],
        "merge": merge,
    }
    signature = hashlib.sha256(json.dumps(summary, sort_keys=True).encode())
    for root in [*mapped, target]:
        signature.update(str(identity(root)[:2]).encode())
    for src, dest, files, _, _ in entries:
        signature.update(str(src).encode())
        for name, v in sorted(files.items()):
            signature.update(str((name, v)).encode())
    return summary, signature.hexdigest(), entries, target, result


def stage_file(src, dst, expected, progress):
    # On the same filesystem a second directory entry keeps the original inode
    # until both SQLite files have committed. Other devices use verified copies.
    try:
        os.link(src, dst, follow_symlinks=False)
    except OSError:
        digest = hashlib.sha256()
        with src.open("rb") as incoming, dst.open("xb") as out:
            while True:
                data = incoming.read(4 * 1024 * 1024)
                if not data:
                    break
                digest.update(data)
                out.write(data)
                progress(len(data))
            out.flush()
            os.fsync(out.fileno())
        if expected and digest.hexdigest() != expected:
            raise Problem(f"源视频 SHA-256 校验不符 · {src.name}")
        check = hashlib.sha256()
        with dst.open("rb") as copied:
            while True:
                data = copied.read(4 * 1024 * 1024)
                if not data:
                    break
                check.update(data)
                progress(0)
        if check.digest() != digest.digest():
            raise Problem(f"复制校验失败 · {src.name}")
        shutil.copystat(src, dst)
    else:
        progress(src.stat().st_size)


def commit(m, entries, roots, info):
    # One SQLite transaction switches both the central index and monitor settings.
    with connect(m.library) as db:
        db.execute("ATTACH DATABASE ? AS runtime", (str(m.state),))
        db.execute("BEGIN IMMEDIATE")
        for src, dst, _, _, imported in entries:
            bv = folder_bvid(src.name)
            disk = info.get(str(dst.parent), {})
            if imported is not None:
                imported.update(
                    storage_root=str(dst.parent),
                    volume_name=disk.get("volume_name"),
                    volume_uuid=disk.get("volume_uuid"),
                )
                db.execute(
                    f"INSERT INTO videos ({','.join(imported)}) VALUES ({','.join('?' for _ in imported)})",
                    tuple(imported.values()),
                )
            else:
                current = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
                if current and record_folder(current) == src:
                    db.execute(
                        """UPDATE videos SET storage_root=?,volume_name=?,volume_uuid=? WHERE bvid=?""",
                        (str(dst.parent), disk.get("volume_name"), disk.get("volume_uuid"), bv),
                    )
        config = m.settings_value(roots[0], roots[1:])
        config["volumes"] = info
        db.execute("INSERT OR REPLACE INTO runtime.settings VALUES(1,?)", (json.dumps(config),))


def remove_original(folder, files, dest, staged):
    # Never recursively remove the selected root or anything added since preview.
    if (
        not available(folder)
        or not available(dest)
        or inventory(folder) != files
        or inventory(dest) != staged
    ):
        return False
    for name, expected in sorted(files.items(), reverse=True):
        path = folder / name
        if expected is None:
            path.rmdir()
        elif identity(path) == expected and identity(dest / name) == staged[name]:
            path.unlink()
        else:
            return False
    folder.rmdir()
    return True


def execute(m, payload, token):
    preview, signature, entries, target, roots = prepare(m, payload)
    if signature != token:
        raise Problem("目录内容或路径已变化，请重新预览迁移")
    moved = 0
    published = []
    staged = {}
    created = []
    markers = {}
    previous = m.disks.records
    records = {str(r): dict(previous[str(r)]) for r in roots if str(r) in previous}
    layout = {Path(entry["source"]): Path(entry["dest"]) for entry in preview["layout"]}
    with tempfile.TemporaryDirectory(dir=target, prefix=".shicang-move-") as staging:
        for i, (src, dest, files, hashes, _) in enumerate(entries, 1):
            tmp = Path(staging) / str(i)
            tmp.mkdir()

            def progress(n, index=i):
                nonlocal moved
                moved += n
                m.report(
                    f"迁移缓存库 · {index}/{len(entries)} 个视频 · {moved * 100 // max(1, preview['size'])}%"
                )

            for name, expected in files.items():
                if expected is None:
                    (tmp / name).mkdir()
                else:
                    if identity(src / name) != expected:
                        raise Problem("源文件发生变化，请重试")
                    stage_file(src / name, tmp / name, hashes.get(str(name)), progress)
            staged[dest] = inventory(tmp)
            if files.keys() != staged[dest].keys():
                raise Problem("目标文件名存在冲突，请选择其他磁盘")
        m.report("正在核对目录和文件")
        for src, dest, files, _, _ in entries:
            if not available(src) or inventory(src) != files:
                raise Problem("源文件已变更，已取消迁移")
        try:
            if not preview["merge"]:
                for mapping in preview["layout"]:
                    root = Path(mapping["dest"])
                    root.mkdir()
                    created.append(root)
            for src, dst in layout.items():
                if not m.writable(src):
                    raise Problem("源缓存库状态已变化")
                if str(dst) in records:
                    continue
                if read_marker(dst):
                    raise Problem("目标缓存库标识已变化")
                if preview["merge"]:
                    uid = claim(dst, m.disks.device, None)
                    records[str(dst)] = {
                        "id": uid,
                        "name": dst.name,
                        "mode": "write",
                        "status": "online",
                    }
                else:
                    write(dst / MARKER, (src / MARKER).read_bytes())
                    records[str(dst)] = dict(previous[str(src)])
                markers[dst] = read_marker(dst)
            info = {str(r): m.volumes.get(str(r)) or volume(r) for r in roots}
            for i, (_, dest, _, _, _) in enumerate(entries, 1):
                if dest.exists() or directory_link(dest):
                    raise Problem("目标出现同名目录，已取消迁移")
                tmp = Path(staging) / str(i)
                tmp.rename(dest)
                published.append((tmp, dest))
            with m.lock:
                m.report("保存新的缓存库路径")
                for dst in layout.values():
                    marker = read_marker(dst)
                    if (
                        marker.get("id") != records[str(dst)]["id"]
                        or marker.get("writer") != m.disks.device
                    ):
                        raise Problem("目标写入权限已变化")
                m.disks.records = {
                    **{k: v for k, v in previous.items() if v["status"] == "removed"},
                    **records,
                }
                commit(m, entries, roots, info)
                m.root, *m.old_roots = roots
                m.volumes = info
                m.blocked.intersection_update(roots)
                m.location_revision += 1
        except BaseException:
            m.disks.records = previous
            for dst, marker in markers.items():
                if read_marker(dst) == marker:
                    (dst / MARKER).unlink()
            for tmp, dest in reversed(published):
                dest.rename(tmp)
            for root in reversed(created):
                root.rmdir()
            raise
    m.progress = "已切换到目标位置，清理原目录"
    kept = 0
    for src, dest, files, _, _ in entries:
        try:
            if (
                read_marker(src.parent).get("writer") == m.disks.device
                and m.writable(dest.parent)
                and remove_original(src, files, dest, staged[dest])
            ):
                continue
        except (Problem, OSError):
            pass
        m.log("warn", f"新归档已保存，原目录未完全清理 · {src}")
        kept += 1
    for src, dst in layout.items():
        if src == dst:
            continue
        with connect(m.state) as db:
            db.execute("DELETE FROM replicas WHERE root=?", (str(src),))
        if not preview["merge"] and not kept:
            try:
                if read_marker(src) == markers[dst] and m.writable(dst):
                    (src / MARKER).unlink()
            except (OSError, ValueError):
                m.log("warn", "原库标识未移除，请勿同时挂载两个相同标识的库")
    return len(entries), kept
