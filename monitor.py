import json
import os
import re
import sys
import uuid
import tempfile
import threading
import time
from pathlib import Path

if os.name == "nt":
    from keyring.backends.Windows import WinVaultKeyring

    def Keyring():
        backend = WinVaultKeyring()
        backend.persist = "local machine"
        return backend
else:
    from keyring.backends.macOS import Keyring

import migration
import portable
import removal
import storage
import updates
from archive import (
    cache,
    connect,
    guarded,
    media_directory,
    open_library,
    refresh_comments,
    refresh_danmaku,
    stamp,
    update_metadata,
    verify_video,
)
from bili import BV, QUALITIES, Bili, Problem, new_qr, poll_qr, reason
from danmaku import requested
from inventory import sync_folders
from locations import available, check_storage_paths, old_directories, reconcile
from subscriptions import (
    TABLES,
    check_sources,
    creator_jobs,
    finish_review,
    remove_creator,
    review_plan,
)
from transfer import Transfer
from volumes import mounted_path, volume

DEFAULT = {
    "folder": "",
    "folders": [],
    "creators": [],
    "interval": 30,
    "enabled": False,
    "history": False,
    "danmaku_xml": True,
    "danmaku_ass": True,
    "limit": 0,
    "quality": list(QUALITIES.values()),
    "codec": ["AV1", "HEVC", "AVC"],
}
STATE = """
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS sources (uid INTEGER, fid INTEGER, last TEXT, PRIMARY KEY(uid, fid));
CREATE TABLE IF NOT EXISTS known (uid INTEGER, fid INTEGER, bv TEXT, added INTEGER, PRIMARY KEY(uid,fid,bv));
CREATE TABLE IF NOT EXISTS dismissed (uid INTEGER, fid INTEGER, bv TEXT, added INTEGER, PRIMARY KEY(uid,fid,bv));
CREATE TABLE IF NOT EXISTS jobs (uid INTEGER, fid INTEGER, bv TEXT, title TEXT, error TEXT, PRIMARY KEY(uid,fid,bv));
CREATE TABLE IF NOT EXISTS cache_exclusions (bv TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS skip_excluded_downloads BEFORE INSERT ON jobs
WHEN EXISTS (SELECT 1 FROM cache_exclusions WHERE bv=NEW.bv)
BEGIN
    SELECT RAISE(IGNORE);
END;
CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY, date TEXT, level TEXT, text TEXT);
"""
SERVICE = "com.local.shicang.bilibili"


def credential_error(action, exc):
    """Report OSStatus only. Keychain errors may contain private data."""
    if sys.platform != "darwin":
        return f"无法{action}登录信息，请检查系统凭据库访问权限"
    cause = exc.__cause__ or exc
    status = cause.args[0] if cause.args and type(cause.args[0]) is int else None
    suffix = f"（{status}）" if status is not None else ""
    if status in (-128, -25293):
        hint = "钥匙串未授权。请确认提示来自 Bili时光机的 BiliService，再重新扫码。"
    elif status == -25308:
        hint = "请解锁登录钥匙串，并在主窗口重新扫码。"
    elif status in (-34018, -67030):
        hint = "请从「应用程序」打开完整的 Bili时光机安装包，再重新扫码。"
    else:
        hint = "请检查登录钥匙串是否已解锁，然后重新扫码。"
    return f"无法{action}登录信息{suffix}。{hint}"


def check_directory(value):
    if not isinstance(value, str) or not value.strip() or any(c in value for c in "\r\n\0"):
        raise Problem("请填写有效的文件夹路径")
    try:
        path = Path(value).expanduser()
        if not path.is_absolute():
            example = r"D:\BiliTimeMachine" if os.name == "nt" else "~/Movies/拾藏"
            raise Problem(f"请使用完整路径，例如 {example}")
        path = path.resolve(strict=True)
        if not path.is_dir():
            raise Problem("请选择文件夹，不能选择单个文件")
        # Check actual write access, including macOS privacy and removable-volume permissions.
        with tempfile.NamedTemporaryFile(dir=path, prefix=".shicang-check-"):
            pass
        return path
    except FileNotFoundError as exc:
        raise Problem("目录不存在或磁盘未连接。可在「选择文件夹」中创建目录。") from exc
    except (OSError, RuntimeError) as exc:
        raise Problem("无法写入该目录，请检查磁盘空间和文件夹权限") from exc


def validate(cfg):
    if not isinstance(cfg, dict) or cfg.keys() != DEFAULT.keys():
        raise Problem("配置项不完整")
    if not isinstance(cfg["folder"], str) or len(cfg["folder"]) > 120:
        raise Problem("收藏夹名称无效")
    cfg["folder"] = cfg["folder"].strip()
    check_sources(cfg)
    for field, low, high in (("interval", 1, 43200), ("limit", 0, 1000000)):
        if type(cfg[field]) != int or not low <= cfg[field] <= high:
            raise Problem(f"请输入 {low} 到 {high} 之间的整数")
    for field in ("enabled", "history", "danmaku_xml", "danmaku_ass"):
        if type(cfg[field]) != bool:
            raise Problem("开关设置无效")
    for field in ("quality", "codec"):
        if not isinstance(cfg[field], list) or sorted(cfg[field]) != sorted(DEFAULT[field]):
            raise Problem("优先级设置无效")
    return cfg


def plan(state, library, uid, fid, videos, history, formats=(), redownload=()):
    # Commit the complete baseline and retry queue together, only after all pages succeeded.
    with connect(library) as db:
        done = {
            bv
            for bv, parts in db.execute(
                "SELECT bvid,parts_json FROM videos WHERE comments_pending=0 AND cover_path IS NOT NULL"
            )
            if not formats or all(p.get(fmt) for p in json.loads(parts) for fmt in formats)
        }
    with connect(state) as db:
        done.difference_update(redownload)
        args = (uid, fid)
        first = not db.execute("SELECT 1 FROM sources WHERE uid=? AND fid=?", args).fetchone()
        seen = dict(db.execute("SELECT bv,added FROM known WHERE uid=? AND fid=?", args))
        db.execute("DELETE FROM known WHERE uid=? AND fid=?", args)
        db.executemany(
            "INSERT INTO known VALUES(?,?,?,?)",
            ((uid, fid, bv, t) for bv, (t, _) in videos.items()),
        )
        db.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?)", (*args, stamp()))
        # Preserve the original one-favorite behavior for deletions made before the checkbox.
        db.execute(
            """DELETE FROM dismissed WHERE uid=? AND fid=? AND NOT EXISTS (
            SELECT 1 FROM known k WHERE k.uid=dismissed.uid AND k.fid=dismissed.fid
            AND k.bv=dismissed.bv AND k.added=dismissed.added)""",
            args,
        )
        done.update(
            r[0] for r in db.execute("SELECT bv FROM dismissed WHERE uid=? AND fid=?", args)
        )
        for bv, (added, title) in videos.items():
            if bv not in done and (history or (not first and (bv not in seen or added > seen[bv]))):
                db.execute("INSERT OR IGNORE INTO jobs VALUES(?,?,?,?,'')", (*args, bv, title))
        db.executemany(
            "DELETE FROM jobs WHERE uid=? AND fid=? AND bv=?",
            ((*args, bv) for bv in done),
        )
        jobs = db.execute(
            "SELECT bv,title FROM jobs WHERE uid=? AND fid=? ORDER BY rowid", args
        ).fetchall()
    return first, jobs


class Stopped(Exception):
    pass


class Monitor:
    def __init__(self, root, private):
        # A missing registered root may be a disconnected mount, including on restart.
        if not (private / "monitor.sqlite3").exists():
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
        private.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.default_root = root.resolve()
        private = private.resolve()
        check_storage_paths(private, [self.default_root])
        self.library = open_library(private, self.default_root)
        self.state = private / "monitor.sqlite3"
        with connect(self.state) as db:
            db.executescript(STATE + TABLES)
            saved = db.execute("SELECT value FROM settings WHERE id=1").fetchone()
        value = json.loads(saved[0]) if saved else {}
        if not saved and not root.exists():
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root = Path(value.get("cache_path", self.default_root))
        self.old_roots = [Path(path) for path in value.get("old_paths", [])]
        self.location_revision = 0
        self.volumes = value.get("volumes", {})
        self.blocked = set()
        self.move_result = ""
        self.move_preview = None
        self.delete_preview = None
        self.maintenance = None
        self.maintenance_result = ""
        self.cfg = {**DEFAULT, **value.get("cfg", {})}
        if self.cfg["folder"] and not self.cfg["folders"]:
            self.cfg["folders"] = [{"id": 0, "name": self.cfg["folder"]}]
            self.cfg["folder"] = ""
        self.transfer = Transfer()
        self.reviews_only = False
        self.manual_review = None
        self.review_due = 0
        self.review_stats = {}
        self.user = value.get("user")
        self.last = value.get("last", "")
        self.status = value.get("status", "")
        # Older settings used "last" for both collection scans and background updates.
        self.last_scan = value.get("last_scan", self.last if self.status.startswith("检查 ") else "")
        self.due = value.get("due", 0)
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.busy = False
        self.progress = ""
        self.key = None
        self.jar = None
        self.credential_account = value.get("credential_account", "session")
        self.login_warning = ""
        if self.user:
            try:
                if not re.fullmatch(r"session(?:-[a-f0-9]{32})?", self.credential_account):
                    raise ValueError("Invalid session reference")
                data = Keyring().get_password(SERVICE, self.credential_account)
                jar = json.loads(data)
                if not isinstance(jar, dict):
                    raise ValueError("Invalid session data")
                self.jar = jar
            except Exception as exc:
                self.login_warning = credential_error("读取", exc)
                self.log("warn", self.login_warning)
                self.user = None
        if self.user and self.cfg["enabled"] and not self.due:
            self.due = time.time()

        self.timed_only = False
        self.resume_updates = 0
        updates.initialize(self.state)
        self.disks = storage.Registry(self, value)
        self.locate()
        self.folder_index(recover_time="last_scan" not in value and bool(self.last))

    def folder_index(self, *, recover_time=False):
        if not self.user:
            return
        uid = self.user["uid"]
        scans = {}
        with connect(self.state) as db:
            for f in self.cfg["folders"]:
                fid = f["id"]
                last = db.execute(
                    "SELECT last FROM sources WHERE uid=? AND fid=?", (uid, fid)
                ).fetchone()
                if last:
                    videos = {
                        bv: (t, None)
                        for bv, t in db.execute(
                            "SELECT bv,added FROM known WHERE uid=? AND fid=?",
                            (uid, fid),
                        )
                    }
                    scans[fid] = (f["name"], last[0], videos)
        if recover_time and not self.last_scan and scans:
            self.last_scan = max(scan[1] for scan in scans.values())
        with connect(self.library) as db:
            sync_folders(db, uid, scans)

    def resolve_volumes(self):
        roots = [self.root, *self.old_roots]
        self.remapped = 0
        updated = []
        saved = {}
        blocked = set()
        for root in roots:
            info = self.volumes.get(str(root), {})
            actual = mounted_path(root, info)
            if actual is not None:
                try:
                    check_storage_paths(self.library.parent, [actual])
                except (Problem, OSError, RuntimeError):
                    # An older setting or a redirected directory can now overlap the database.
                    actual = None
            if actual is None:
                blocked.add(root)
                actual = root
            elif actual != root or not info:
                current = volume(actual)
                if current.get("volume_uuid") or not info:
                    info = current
            if root != actual:
                with connect(self.library) as db:
                    self.remapped += db.execute(
                        "SELECT count(*) FROM videos WHERE storage_root=?", (str(root),)
                    ).fetchone()[0]
                self.disks.remap(root, actual)
            status = self.disks.probe(actual, root in blocked)
            if status in ("offline", "mismatch"):
                blocked.add(actual)
            if info:
                saved[str(actual)] = info
            updated.append(actual)
        moved = set(roots) != set(updated)
        self.blocked = blocked | (set(roots) - set(updated))
        if saved != self.volumes or roots != updated:
            self.root, *self.old_roots = updated
            self.volumes = saved
            if roots != updated or any("relative" in info for info in saved.values()):
                self.store()
            self.location_revision += 1
        with connect(self.library) as db:
            for path, info in saved.items():
                if Path(path) not in blocked and info.get("volume_name"):
                    db.execute(
                        "UPDATE videos SET volume_name=?,volume_uuid=? WHERE storage_root=? AND volume_uuid IS NULL",
                        (info["volume_name"], info.get("volume_uuid"), path),
                    )

        if self.disks.changed:
            self.location_revision += 1
            self.store()
        self.disks.check_at = time.monotonic() + 12
        return moved

    def writable(self, root):
        return (
            root in [self.root, *self.old_roots]
            and root not in self.blocked
            and self.disks.valid(root, True)
        )

    def locate(self, only=None):
        if self.resolve_volumes() or self.disks.changed:
            only = None
        storage.unpark(self)
        copies = [] if not only else None
        with connect(self.state) as db:
            known = {(bv, path) for bv, path in db.execute("SELECT bv,root FROM replicas")}
            pinned = set()
        with connect(self.library) as db:
            rows = db.execute("SELECT bvid,storage_root FROM videos").fetchall()
        offline = set()
        for bv, path in rows:
            rec = self.disks.records.get(path, {})
            if rec.get("status") == "offline":
                offline.add(bv)
            if rec.get("status") in ("offline", "mismatch") or (
                rec.get("status") == "removed" and (bv, path) in known
            ):
                pinned.add(bv)
        summary = reconcile(
            self.library,
            self.root,
            self.old_roots,
            only=only,
            blocked=self.blocked,
            copies=copies,
            pinned=pinned,
        )
        summary["moved"] += self.remapped
        if copies is not None:
            storage.index_copies(self, copies)
            if self.disks.policy["fallback"]:
                for bv, path, _ in copies:
                    if bv in offline and self.writable(Path(path)):
                        try:
                            if storage.select_copy(self, bv, path, automatic=True):
                                offline.remove(bv)
                        except (OSError, Problem, ValueError, KeyError, TypeError, OverflowError):
                            self.log("warn", f"{bv} · 副本校验失败，保留暂停状态")
        if summary["added"]:
            self.folder_index()
        updates.sync(self.state, self.library)
        portable.sync(self, only)
        if self.disks.policy["resume"] == "skip":
            for path in self.disks.returning:
                self.disks.skip(path)
        self.disks.returning.clear()
        portable.sync(self, only, export=True)
        self.disks.changed = False
        self.schedule_reviews()
        if summary["added"] or summary["moved"]:
            self.location_revision += 1
            self.log(
                "info",
                f"缓存库识别 · 找回 {summary['moved']} 个，新增 {summary['added']} 个",
            )
        return summary

    def media_folder(self, bv, file):
        folder = media_directory(self.library, bv)
        if not folder:
            return None
        if not self.disks.valid(folder.parent) or not available(folder):
            with self.lock:
                if not self.busy and file == "index.html":
                    self.locate(bv)
                    folder = media_directory(self.library, bv)
                if not folder or not self.disks.valid(folder.parent) or not available(folder):
                    with connect(self.state) as db:
                        for root, name in db.execute(
                            "SELECT root,folder FROM replicas WHERE bv=?", (bv,)
                        ):
                            other = Path(root) / name
                            if self.disks.valid(other.parent) and available(other):
                                return other
                    return None
        return folder

    def schedule_reviews(self):
        uid = self.user["uid"] if self.user else None
        self.update_info, self.disabled_reviews = updates.schedule(
            self.state, uid, self.cfg["creators"], requested(self.cfg), self.disks.paused()
        )
        self.review_stats, queue = review_plan(
            self.state, uid, self.cfg["creators"], self.disabled_reviews
        )
        self.review_due = queue[0][0] if queue else 0

    def settings_value(self, cache_path=None, old_paths=None):
        return {
            **self.disks.config(),
            "credential_account": self.credential_account,
            "cache_path": str(cache_path or self.root),
            "volumes": self.volumes,
            "old_paths": [
                str(path) for path in (self.old_roots if old_paths is None else old_paths)
            ],
            "cfg": self.cfg,
            "user": self.user,
            "last": self.last,
            "last_scan": self.last_scan,
            "status": self.status,
            "due": self.due,
        }

    def store(self, cache_path=None, old_paths=None):
        value = self.settings_value(cache_path, old_paths)
        with connect(self.state) as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (json.dumps(value),))

    def log(self, level, message):
        with connect(self.state) as db:
            db.execute(
                "INSERT INTO log(date,level,text) VALUES(?,?,?)",
                (stamp(), level, message),
            )
            db.execute("DELETE FROM log WHERE id <= (SELECT max(id)-500 FROM log)")

    def snapshot(self):
        with self.lock:
            try:
                primary_available = self.writable(self.root)
            except OSError:
                primary_available = False
            with connect(self.library) as db:
                count, size, pending = db.execute(
                    "SELECT count(*),sum(file_bytes),sum(comments_pending) FROM videos"
                ).fetchone()
            return {
                **self.disks.overview(),
                "login_warning": self.login_warning,
                "user": self.user,
                "cfg": self.cfg,
                "default_quality": DEFAULT["quality"].copy(),
                "last": self.last,
                "last_scan": self.last_scan,
                "scanning": self.busy and not self.reviews_only and self.maintenance is None,
                "status": self.status,
                "due": self.due,
                "busy": self.busy,
                "progress": self.progress,
                "maintenance": self.maintenance,
                "maintenance_result": self.maintenance_result,
                "move_result": self.move_result,
                "transfer": self.transfer.snapshot(),
                "reviews": self.review_stats,
                "updates": self.update_info,
                "count": count,
                "size": size or 0,
                "pending": pending or 0,
                "path": str(self.root),
                "default_path": str(self.default_root),
                "trash_name": removal.TRASH_NAME,
                "library_path": str(self.library),
                "path_available": primary_available,
                "location_revision": self.location_revision,
                "old_paths": [
                    {
                        "path": str(path),
                        "available": path not in self.blocked and available(path),
                    }
                    for path in self.old_roots
                ],
            }

    def idle(self):
        if self.busy:
            raise Problem("扫描正在进行，请先停止或等待完成")

    def save_settings(self, cfg):
        if self.user:
            removed = {c["uid"] for c in self.cfg["creators"]} - {
                c["uid"] for c in cfg["creators"]
            }
            for mid in removed:
                remove_creator(self.state, self.user["uid"], int(mid))
        if any(self.cfg[k] != cfg[k] for k in ("folder", "folders", "creators")):
            self.last = self.last_scan = self.status = ""
        self.cfg = cfg
        if cfg["creators"]:
            portable.sync(self)
        self.schedule_reviews()
        self.due = time.time() if cfg["enabled"] and self.user else 0
        self.store()
        self.log(
            "info",
            "已保存设置" + ("，自动扫描已开启" if cfg["enabled"] else "，自动扫描已关闭"),
        )

    def discard_credential(self, ring, account):
        try:
            ring.delete_password(SERVICE, account)
        except Exception as exc:
            self.log("warn", credential_error("清理旧的", exc))

    def save_login(self, user, jar):
        # The macOS keyring backend deletes before adding. Stage each QR login
        # under a fresh account so an inaccessible legacy item cannot block it.
        staged = sys.platform == "darwin"
        account = "session-" + uuid.uuid4().hex if staged else "session"
        data = json.dumps(jar)
        try:
            ring = Keyring()
            ring.set_password(SERVICE, account, data)
        except Exception as exc:
            raise Problem(credential_error("保存", exc)) from exc
        if staged:
            try:
                if ring.get_password(SERVICE, account) != data:
                    raise ValueError("Keychain verification failed")
            except Exception as exc:
                self.discard_credential(ring, account)
                raise Problem(credential_error("验证", exc)) from exc

        old_account, old_user, old_jar = self.credential_account, self.user, self.jar
        previous = self.cfg["enabled"], self.last, self.last_scan, self.status, self.due
        try:
            if not old_user or user["uid"] != old_user["uid"]:
                self.cfg["enabled"] = False
                self.last = self.last_scan = self.status = ""
            self.credential_account, self.user, self.jar = account, user, jar
            self.due = time.time() if self.cfg["enabled"] else 0
            self.store()
        except Exception as exc:
            self.credential_account, self.user, self.jar = old_account, old_user, old_jar
            self.cfg["enabled"], self.last, self.last_scan, self.status, self.due = previous
            if staged:
                self.discard_credential(ring, account)
            raise Problem("未能保存登录设置，请检查本地数据库和磁盘空间") from exc

        # Never touch a legacy item the current process could not read.
        if staged and old_jar is not None and old_account != account:
            self.discard_credential(ring, old_account)
        self.login_warning = ""
        portable.sync(self)
        self.schedule_reviews()
        self.log("info", f"已连接账号 · {user['name']}")

    def action(self, name, payload):
        with self.lock:
            if name == "stop":
                self.cancel.set()
                return {}
            if name == "monitoring":
                # A menu click must not overwrite other settings or interrupt an active download.
                if not isinstance(payload, dict) or type(payload.get("enabled")) is not bool:
                    raise Problem("监测开关无效")
                enabled = payload["enabled"]
                if not self.user:
                    raise Problem("请先扫码登录")
                if enabled and not (self.cfg["folders"] or self.cfg["creators"]):
                    raise Problem("请先选择收藏夹或添加 UP 主")
                if self.maintenance:
                    self.idle()
                if enabled != self.cfg["enabled"]:
                    previous, due = self.cfg["enabled"], self.due
                    self.cfg["enabled"] = enabled
                    # Resume at the next interval. Only an explicit manual scan should run now.
                    self.due = time.time() + self.cfg["interval"] * 60 if enabled else 0
                    try:
                        self.store()
                    except Exception:
                        self.cfg["enabled"], self.due = previous, due
                        raise
                    self.log("info", "已恢复自动监测" if enabled else "已暂停自动监测")
                return {"enabled": enabled, "due": self.due}
            self.idle()
            if name == "recovery":
                self.disks.options(payload)
                return self.locate()
            if name == "library":
                return self.disks.manage(payload)
            if name == "select-copy":
                storage.select_copy(self, payload.get("bvid"), payload.get("path"))
                return self.locate()
            if name == "release-holds":
                for rec in self.disks.records.values():
                    if rec.get("status") == "removed":
                        rec["protect"] = False
                self.store()
                with connect(self.state) as db:
                    db.execute("DELETE FROM download_holds")
                return {}
            if name in ("preview-delete", "delete-caches"):
                self.resolve_volumes()
                if name == "preview-delete":
                    return removal.preview(self, payload.get("bvids"))
                result = removal.execute(
                    self, payload.get("token"), payload.get("never_cache", True)
                )
                count, failed = len(result["removed"]), len(result["failed"])
                if count:
                    self.location_revision += 1
                    self.schedule_reviews()
                self.log(
                    "warn" if failed else "info",
                    f"缓存删除 · 移到{removal.TRASH_NAME} {count} 部，失败 {failed} 部",
                )
                return result
            if name == "preview-move":
                self.move_preview = None
                self.locate()
                preview, token, *_ = migration.prepare(self, payload)
                self.move_preview = (payload.copy(), token)
                return dict(preview, token=token)
            if name == "move-libraries":
                if not self.move_preview or self.move_preview[1] != payload.get("token"):
                    raise Problem("请先预览迁移范围")
                args = self.move_preview
                self.move_preview = None
                self.cancel.clear()
                self.maintenance = "move"
                self.maintenance_result = ""
                self.busy = True
                self.progress = "准备迁移缓存库"
                threading.Thread(target=self.move_libraries, args=args, daemon=True).start()
                return {}
            if name == "save-preset":
                updates.save_preset(self.state, payload.get("plan"))
                self.schedule_reviews()
                return {}
            if name in ("set-updates", "delete-preset"):
                if name == "set-updates":
                    if not isinstance(payload.get("plan"), dict):
                        raise Problem("请选择更新方案")
                    if self.resolve_volumes() or self.disks.changed:
                        self.locate()
                    scope = payload.get("scope", "all")
                    available_paths = {str(p) for p in [self.root, *self.old_roots]}
                    if scope == "online":
                        available_paths = {p for p in available_paths if self.writable(Path(p))}
                    elif scope == "selected":
                        paths = payload.get("paths")
                        if (
                            not isinstance(paths, list)
                            or not paths
                            or not all(isinstance(p, str) and p in available_paths for p in paths)
                        ):
                            raise Problem("请选择有效的缓存库")
                        available_paths = set(paths)
                    elif scope != "all":
                        raise Problem("请选择应用范围")
                    with connect(self.library) as db:
                        targets = {
                            bv
                            for bv, path in db.execute("SELECT bvid,storage_root FROM videos")
                            if path in available_paths
                        }
                    updates.sync(
                        self.state,
                        self.library,
                        change=payload.get("plan", {}),
                        apply_existing=payload.get("apply_existing"),
                        targets=targets,
                        deferred=set(self.disks.paused()),
                    )
                    if payload["apply_existing"]:
                        portable.sync(self, export=True)
                    self.log(
                        "info",
                        "已保存更新方案 · "
                        + payload["plan"]["name"]
                        + (" · 包含已有视频" if payload["apply_existing"] else " · 仅新缓存"),
                    )
                else:
                    updates.delete_preset(self.state, payload.get("name"))
                self.schedule_reviews()
                self.location_revision += 1
                return {}
            if name in ("verify", "metadata"):
                bv = payload.get("bvid")
                if bv is not None and (not isinstance(bv, str) or not BV.fullmatch(bv)):
                    raise Problem("视频编号无效")
                if not bv and payload.get("all") is not True:
                    raise Problem("请选择视频")
                self.cancel.clear()
                self.busy = True
                self.progress = "正在读取缓存记录"
                self.maintenance = name
                self.maintenance_result = ""
                threading.Thread(target=self.maintain, args=(name, bv), daemon=True).start()
                return {}
            if name == "rescan-paths":
                return self.locate()
            if name == "set-path":
                raw = payload.get("path")
                path = (
                    self.root
                    if raw == str(self.root) and not self.writable(self.root)
                    else check_directory(raw)
                )
                old = old_directories(
                    payload.get(
                        "old_paths", [str(p) for p in [self.root, *self.old_roots] if p != path]
                    ),
                    path,
                    [self.root, *self.old_roots],
                )
                check_storage_paths(self.library.parent, [path, *old])
                if path != self.root or old != self.old_roots:
                    self.disks.prepare([path, *old], payload.get("removals", {}))
                    self.store(cache_path=path, old_paths=old)
                    self.root, self.old_roots = path, old
                    self.log("info", f"主缓存位置 · {path} · 旧缓存库 {len(old)} 个")
                return self.locate()
            elif name == "save":
                self.save_settings(validate(payload))
            elif name == "scan":
                if not isinstance(payload, dict) or (
                    "history" in payload and type(payload["history"]) is not bool
                ):
                    raise Problem("本次扫描范围无效")
                cfg = validate(payload["cfg"]) if "cfg" in payload else None
                self.start(history=payload.get("history"), cfg=cfg)
            elif name == "refresh-comments":
                bv = payload.get("bvid")
                if not isinstance(bv, str) or not BV.fullmatch(bv):
                    raise Problem("视频编号无效")
                self.check_disk(bv)
                self.start(reviews_only=True, manual_review=bv)
            elif name == "qr":
                self.key, png = new_qr()
                return {"png": png}
            elif name == "poll":
                if not self.key:
                    return {"state": "expired"}
                state, jar = poll_qr(self.key)
                if jar:
                    api = Bili(jar)
                    try:
                        user = api.account()
                    finally:
                        api.close()
                    self.key = None  # The QR token has already been consumed.
                    self.save_login(user, jar)
                return {"state": state}
            elif name == "logout":
                try:
                    keyring = Keyring()
                    if self.user and keyring.get_password(SERVICE, self.credential_account):
                        keyring.delete_password(SERVICE, self.credential_account)
                except Exception as ex:
                    raise Problem(credential_error("清除", ex)) from ex
                self.credential_account = "session"
                self.login_warning = ""
                self.user, self.jar, self.key = None, None, None
                self.schedule_reviews()
                self.cfg["enabled"] = False
                self.due = 0
                self.last = self.last_scan = self.status = ""
                self.store()
                self.log("info", "已清除本地登录信息")
            elif name == "folders":
                if not self.user:
                    raise Problem("请先扫码登录")
                api = Bili(self.jar)
                try:
                    return {"folders": api.folders(self.user["uid"])}
                finally:
                    api.close()
            else:
                raise Problem("操作无效")
            return {}

    def move_libraries(self, payload, token):
        level = "warn"
        try:
            count, kept = migration.execute(self, payload, token)
        except Stopped:
            result = "已取消迁移，原缓存库保持不变"
        except Exception as exc:  # noqa: BLE001 - report errors without leaving the service locked
            result = "迁移未完成 · " + reason(exc)
        else:
            result = f"迁移完成 · {count} 个视频"
            level = "ok"
            if kept:
                result += f"，{kept} 个原目录未完全清理，请查看日志"
                level = "warn"
            try:
                self.locate()
                self.folder_index()
                updates.sync(self.state, self.library)
                self.schedule_reviews()
            except Exception as exc:  # noqa: BLE001 - the data and both database updates are committed
                result += " · 更新计划需重新加载 · " + reason(exc)
                level = "warn"
        finally:
            with self.lock:
                self.move_result = result
                self.maintenance_result = result
                self.maintenance = None
                self.busy = False
                self.progress = ""
                self.log(level, result)

    def maintain(self, name, bv):
        api = None
        label = "文件校验" if name == "verify" else "资料更新"
        result = ""
        bad = 0
        success = 0
        try:
            self.locate(bv)
            with connect(self.library) as db:
                rows = db.execute(
                    "SELECT * FROM videos" + (" WHERE bvid=?" if bv else ""),
                    (bv,) if bv else (),
                ).fetchall()
            if not rows:
                raise Problem("没有匹配的缓存记录")
            if name == "metadata":
                api = Bili(self.jar or {})
                if self.user and api.account()["uid"] != self.user["uid"]:
                    raise Problem("当前账号与登录记录不一致")
            for i, row in enumerate(rows, 1):
                prefix = f"{label} {i}/{len(rows)} · {row['bvid']} · "
                self.report(prefix + "读取中")
                try:
                    if not self.writable(Path(row["storage_root"])) and not bv:
                        continue
                    self.check_disk(row["bvid"])
                    if name == "verify":
                        with self.writing(row["bvid"]):
                            note = verify_video(
                                self.library,
                                row,
                                lambda msg, label=prefix: self.report(label + msg),
                            )
                    else:
                        with self.writing(row["bvid"]):
                            note = update_metadata(api, self.library, dict(row))
                        portable.sync(self, row["bvid"], export=True, force=True)
                    result = label + " · " + note
                    success += 1
                except Stopped:
                    raise
                except Exception as exc:
                    bad += 1
                    result = label + " · " + reason(exc)
                    self.log("warn", prefix + reason(exc))
                    if isinstance(exc, Problem) and exc.code in (-101, -352, -412):
                        raise
                if i < len(rows) and api:
                    self.cancel.wait(1.5)
            if not bv:
                result = f"{label} · 完成 {success} 个，异常 {bad} 个"
        except Stopped:
            result = f"{label}已停止，已完成 {success} 个"
        except Exception as exc:  # noqa: BLE001 - release the worker on unexpected errors
            result = label + " · " + reason(exc)
            bad += 1
        finally:
            if api:
                api.close()
            with self.lock:
                self.maintenance_result = result
                self.busy = False
                self.progress = ""
                self.maintenance = None
                self.location_revision += 1
                self.log("warn" if bad else "info", result)

    def schedule(self):
        while True:
            time.sleep(1)
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001 - keep monitoring after a transient disk error
                self.log("warn", "调度检查 · " + reason(exc))
                time.sleep(30)

    def tick(self):
        with self.lock:
            if self.busy:
                return
            if time.monotonic() >= self.disks.check_at and (
                self.resolve_volumes() or self.disks.changed
            ):
                self.locate()
            if not self.user:
                return
            now = time.time()
            download = self.cfg["enabled"] and 0 < self.due <= now and self.writable(self.root)
            if download and self.disks.policy["downloads_first"]:
                self.start()
            elif 0 < self.update_info["next"] <= now and self.resume_updates <= now:
                self.start(reviews_only=True, timed=True)
            elif self.cfg["enabled"] and 0 < self.review_due <= now:
                self.start(reviews_only=True)
            elif download:
                self.start()

    def start(self, reviews_only=False, manual_review=None, timed=False, *, history=None, cfg=None):
        self.idle()
        if not self.user:
            raise Problem("请先扫码登录")
        settings = self.cfg if cfg is None else cfg
        if not reviews_only and not any(settings[k] for k in ("folder", "folders", "creators")):
            raise Problem("请先选择收藏夹或添加 UP 主")
        if cfg is not None:
            # Save and start under the same lock so the scheduler cannot start a second scan.
            self.save_settings(cfg)
        self.timed_only = timed
        self.manual_review = manual_review
        self.reviews_only = reviews_only
        self.transfer = Transfer()
        self.busy, self.progress = True, "验证登录状态"
        if not reviews_only:
            self.due = 0
        self.cancel.clear()
        threading.Thread(target=self.run, kwargs={"history": history}, daemon=True).start()

    def report(self, text):
        if self.cancel.is_set():
            raise Stopped()
        self.progress = text

    def check_disk(self, bv):
        folder = media_directory(self.library, bv)
        root = folder.parent if folder else self.root
        if not self.writable(root) or (folder and not available(folder)):
            raise Problem("缓存库不可写或视频目录不可用")
        if bv in self.disks.conflicts:
            raise Problem(self.disks.conflicts[bv])
        if folder:
            portable.assert_current(self, bv, folder)
        return root

    def writing(self, bv):
        root = self.check_disk(bv)

        def check():
            if not self.writable(root):
                raise Problem("原缓存磁盘离线或写入权限已变化")

        return guarded(check)

    def interrupted(self, bv):
        try:
            self.check_disk(bv)
            return False
        except (Problem, OSError, ValueError, KeyError, AttributeError):
            self.resolve_volumes()
            folder = media_directory(self.library, bv)
            if folder and self.writable(folder.parent):
                self.disks.conflicts.setdefault(bv, "目录或进度已变化，请重新识别")
            self.schedule_reviews()
            return True

    def scan(self, api, *, history=None):
        if self.reviews_only:
            if self.resolve_volumes() or self.disks.changed:
                self.locate()
        elif (
            self.old_roots
            or self.volumes.get(str(self.root), {}).get("relative")
            or not self.writable(self.root)
        ):
            self.report("识别已移动的缓存视频")
            self.locate()
        if not self.reviews_only:
            if not self.writable(self.root):
                raise Problem("主位置不可写，请连接原磁盘或接管写入")
            check_storage_paths(self.library.parent, [check_directory(str(self.root))])
        cfg = self.cfg
        uid = api.account()["uid"]
        if uid != self.user["uid"]:
            raise Problem("当前账号与登录记录不一致，请重新扫码", -101)
        if self.timed_only:
            return self.run_updates(api)
        if self.manual_review:
            self.check_disk(self.manual_review)
            self.report(f"更新评论 · {self.manual_review}")
            with self.writing(self.manual_review):
                refresh_comments(api, self.library, self.manual_review, cfg["limit"], self.report)
            portable.sync(self, self.manual_review, export=True, force=True)
            return f"{self.manual_review} · 评论已更新", 0
        if self.reviews_only:
            return self.update_reviews(api, uid)
        targets = cfg["folders"] or ([{"id": 0, "name": cfg["folder"]}] if cfg["folder"] else [])
        include_history = cfg["history"] if history is None else history
        todo = {}
        checked = failures = 0

        with connect(self.library) as db:
            redownload = {
                bv
                for bv, path in db.execute("SELECT bvid,storage_root FROM videos")
                if self.disks.records.get(path, {}).get("protect") is False
                and self.disks.records[path]["status"] == "removed"
            }

        def add(fid, label, jobs):
            for bv, title in jobs:
                todo.setdefault(bv, (title, {}))[1][fid] = label

        def failed(label, ex):
            nonlocal failures
            if isinstance(ex, Stopped) or isinstance(ex, Problem) and ex.code in (-101, -352, -412):
                raise ex
            failures += 1
            self.log("warn", label + " · " + reason(ex))

        try:
            available = api.folders(uid) if targets else []
        except Exception as ex:  # noqa: BLE001 - isolate a source failure
            failed("读取收藏夹", ex)
            targets = []
        for target in targets:
            name = target["name"]
            try:
                matches = [
                    i
                    for i in available
                    if (i["id"] == target["id"] if target["id"] else i["name"] == name)
                ]
                if len(matches) != 1:
                    raise Problem("未找到唯一匹配的收藏夹，请重新勾选")
                fid, name = matches[0]["id"], matches[0]["name"]
                if cfg["folders"] and (target["id"] != fid or target["name"] != name):
                    with self.lock:
                        target.update(id=fid, name=name)
                videos = api.favorites(fid, lambda s, label=name: self.report(label + " · " + s))
                checked += len(videos)
                first, jobs = plan(
                    self.state,
                    self.library,
                    uid,
                    fid,
                    videos,
                    include_history,
                    requested(cfg),
                    redownload,
                )
                if first and not include_history:
                    self.log(
                        "info",
                        f"已记录「{name}」的 {len(videos)} 个已有视频，本次仅扫描新增收藏",
                    )
                add(fid, name, jobs)
            except Exception as ex:  # noqa: BLE001 - isolate a source failure
                failed(name, ex)
        for sub in cfg["creators"]:
            mid = int(sub["uid"])
            try:
                name, jobs, first = creator_jobs(self.state, api, uid, mid, self.report)
                if first:
                    self.log("info", f"已记录 UP 主 {name}（{mid}）现有投稿，之后只缓存新增")
                add(-mid, f"UP 主 {name}（{mid}）", jobs)
            except Exception as ex:  # noqa: BLE001 - isolate a source failure
                failed(f"UP 主 {mid}", ex)
        completed = 0
        for n, (bv, (title, sources)) in enumerate(todo.items(), 1):
            prefix = f"{n}/{len(todo)} · {title[:32]} · "
            self.report(prefix + "获取详情")
            try:
                if not self.writable(self.root):
                    self.resolve_volumes()
                    break
                storage.park(self, bv)
                if self.interrupted(bv):
                    continue
                with self.writing(bv):
                    error = cache(
                        api,
                        bv,
                        self.root,
                        self.library,
                        dict(cfg, folder="、".join(sources.values()), _meter=self.transfer),
                        lambda s, label=prefix: self.report(label + s),
                    )
            except Stopped:
                raise
            except Exception as ex:
                if self.interrupted(bv):
                    continue
                if isinstance(ex, Problem) and ex.code in (-101, -352, -412):
                    raise
                error = reason(ex)
            ready = not error
            if error and any(fid < 0 for fid in sources):
                with connect(self.library) as db:
                    ready = (
                        db.execute(
                            "SELECT 1 FROM videos WHERE bvid=? AND comments_pending=0",
                            (bv,),
                        ).fetchone()
                        is not None
                    )
            with connect(self.state) as db:
                for fid in sources:
                    if error:
                        db.execute(
                            "UPDATE jobs SET error=? WHERE uid=? AND fid=? AND bv=?",
                            (error, uid, fid, bv),
                        )
                    else:
                        db.execute(
                            "DELETE FROM jobs WHERE uid=? AND fid=? AND bv=?",
                            (uid, fid, bv),
                        )
                    if ready and fid < 0:
                        db.execute(
                            "INSERT OR IGNORE INTO reviews(uid,mid,bv,updated) VALUES(?,?,?,?)",
                            (uid, -fid, bv, time.time()),
                        )
            portable.downloaded(self, bv)
            failures += bool(error)
            completed += not error
            self.log(
                "warn" if error else "ok",
                f"{bv} · {title[:60]} · " + (error or "已归档"),
            )
            if n < len(todo):
                self.cancel.wait(1.5)
        self.folder_index()
        updates.sync(self.state, self.library, new_download=True)
        self.schedule_reviews()
        message = f"检查 {checked} 个收藏、{len(cfg['creators'])} 位 UP 主，完成 {completed} 个视频"
        if failures:
            message += f"，待重试 {failures} 项"
        if cfg["creators"]:
            note, errors = self.update_reviews(api, uid)
            if note:
                message += " · " + note
            failures += errors
        return message, failures

    def update_reviews(self, api, uid):
        _, queue = review_plan(self.state, uid, self.cfg["creators"], self.disabled_reviews)
        done = failed = 0
        for when, mid, bv, count, maximum in queue[:20] if self.disks.policy["batch"] else queue:
            if when > time.time():
                break
            self.report(f"更新评论 · {bv} · {count + 1}/{maximum}")
            try:
                with self.writing(bv):
                    refresh_comments(
                        api, self.library, bv, self.cfg["limit"], self.report, fetch_metadata=False
                    )
            except Stopped:
                raise
            except Exception as ex:
                if self.interrupted(bv):
                    continue
                finish_review(self.state, uid, mid, bv, False)
                if isinstance(ex, Problem) and ex.code in (-101, -352, -412):
                    raise
                self.log("warn", f"{bv} · 保留上次评论 · " + reason(ex))
                failed += 1
            else:
                finish_review(self.state, uid, mid, bv, True)
                portable.sync(self, bv, export=True, force=True)
                self.log("ok", f"{bv} · 已更新评论 {count + 1}/{maximum}")
                done += 1
        return (f"更新评论 {done} 个，失败 {failed} 个" if done + failed else ""), failed

    def run_updates(self, api):
        tasks = updates.due_tasks(self.state, time.time())
        if self.disks.policy["batch"]:
            tasks = tasks[:60]
        done = failed = 0
        previous = None
        total = None
        for i, task in enumerate(tasks, 1):
            bv, kind = task["bv"], task["kind"]
            if previous != bv:
                if (
                    previous
                    and self.disks.policy["downloads_first"]
                    and self.cfg["enabled"]
                    and 0 < self.due <= time.time()
                    and self.writable(self.root)
                ):
                    break
                if previous:
                    self.cancel.wait(1.5)
                total = None
                previous = bv
            label = f"定期更新 {i}/{len(tasks)} · {bv} · {updates.LABELS[kind]}"
            self.report(label)

            def progress(text, prefix=label):
                self.report(prefix + " · " + text)

            try:
                with self.writing(bv):
                    if kind == "comments":
                        refresh_comments(
                            api,
                            self.library,
                            bv,
                            self.cfg["limit"],
                            progress,
                            fetch_metadata=False,
                            total=total,
                        )
                    elif kind == "danmaku":
                        refresh_danmaku(api, self.library, bv, requested(self.cfg), progress)
                    else:
                        with connect(self.library) as db:
                            row = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
                        if not row:
                            raise Problem("找不到视频记录")
                        m = dict(row)
                        update_metadata(api, self.library, m)
                        latest = json.loads(m.get("latest_json") or "{}")
                        if latest.get("time") == m["checked_at"]:
                            total = latest.get("reply")
            except Stopped:
                raise
            except Exception as exc:
                if self.interrupted(bv):
                    continue
                updates.finish(self.state, task, False)
                portable.sync(self, bv, export=True)
                self.log("warn", label + " · " + reason(exc))
                if isinstance(exc, Problem) and exc.code in (-101, -352, -412):
                    raise
                failed += 1
            else:
                updates.finish(self.state, task, True)
                portable.sync(self, bv, export=True, force=True)
                self.log("ok", label + " · 已完成")
                done += 1
        return f"定期更新 · 完成 {done} 项，失败 {failed} 项", failed

    def run(self, *, history=None):
        api = None
        interrupted = True
        try:
            api = Bili(self.jar)
            message, failures = self.scan(api, history=history)
            interrupted = False
            level = "warn" if failures else "ok"
        except Stopped:
            level, message = "info", "本次扫描已停止，未完成任务将在下次扫描继续"
        except Exception as ex:  # noqa: BLE001 - Restore the scheduler after any worker failure.
            level, message = "warn", reason(ex)
            if isinstance(ex, Problem) and ex.code == -101:
                self.cfg["enabled"] = False
                self.user, self.jar = None, None
        finally:
            if api:
                api.close()
        with self.lock:
            self.last, self.status, self.busy, self.progress = (
                stamp(),
                message,
                False,
                "",
            )
            if not self.reviews_only:
                self.last_scan = self.last
            if not self.cfg["enabled"]:
                self.due = 0
            elif not self.reviews_only:
                self.due = time.time() + self.cfg["interval"] * 60
            if self.timed_only:
                self.location_revision += 1
                # A failed individual task already has its own retry. Throttle the
                # whole worker only after cancellation or a fatal login/API error.
                self.resume_updates = time.time() + 300 if interrupted else 0
            if not self.reviews_only and level != "ok":
                updates.sync(self.state, self.library, new_download=True)
            self.timed_only = False
            self.reviews_only = False
            self.manual_review = None
            self.schedule_reviews()
            if self.review_due and self.review_due <= time.time() and level != "ok":
                self.review_due = time.time() + 300
            self.store()
            self.log(level, message)
