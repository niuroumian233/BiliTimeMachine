"""Device-local library registry. A path alone never grants write permission."""

import json
import os
import time
from pathlib import Path
from uuid import UUID, uuid4

from archive import connect, record_folder, write
from bili import Problem
from locations import available

MARKER = ".bilitime-library.json"
DEFAULTS = {"resume": "merge", "batch": True, "downloads_first": True, "fallback": False}
SCHEMA = """
CREATE TABLE IF NOT EXISTS replicas(
 bv TEXT, root TEXT, folder TEXT, PRIMARY KEY(bv,root));
CREATE TABLE IF NOT EXISTS download_holds(root TEXT,bv TEXT,PRIMARY KEY(root,bv));
CREATE TRIGGER IF NOT EXISTS skip_held BEFORE INSERT ON jobs
 WHEN EXISTS(SELECT 1 FROM download_holds WHERE bv=NEW.bv)
 BEGIN SELECT RAISE(IGNORE); END;
CREATE TABLE IF NOT EXISTS detached_index(
 bv TEXT PRIMARY KEY, root TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS portable_state(
 bv TEXT PRIMARY KEY REFERENCES video_plans(bv) ON DELETE CASCADE,
 archive TEXT, revision INTEGER, token TEXT, pending TEXT);
CREATE TABLE IF NOT EXISTS suspended(bv TEXT PRIMARY KEY, reason TEXT);
"""


def read_marker(path):
    file = path / MARKER
    if file.is_symlink():
        raise ValueError
    try:
        with file.open(encoding="utf8") as stream:
            info = json.loads(stream.read(4097))
    except FileNotFoundError:
        return {}
    if not isinstance(info, dict) or info.get("version") != 1:
        raise ValueError
    for key in ("id", "writer"):
        if not isinstance(info.get(key), str) or UUID(info[key]).hex != info[key]:
            raise ValueError
    return info


def claim(path, device, expected):
    current = read_marker(path)
    if current.get("id") != expected:
        raise Problem("缓存库标识已变化，请重新识别")
    marker = {"version": 1, "id": expected or uuid4().hex, "writer": device}
    if marker != current:
        write(path / MARKER, json.dumps(marker))
    if read_marker(path) != marker:
        raise Problem("写入权限已变化，请重新识别")
    return marker["id"]


def purge(m, path, permanent, protect):
    """Only remove this computer's index. Never modify the removed device."""
    with connect(m.library) as db:
        db.execute("ATTACH DATABASE ? AS rt", (str(m.state),))
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM rt.download_holds WHERE root=?", (path,))
        if m.disks.valid(Path(path)):
            # A folder already moved before removal can be rediscovered in another library.
            db.execute(
                "DELETE FROM rt.replicas WHERE root=? AND bv IN (SELECT bvid FROM videos WHERE storage_root=?)",
                (path, path),
            )
            for row in db.execute("SELECT * FROM videos WHERE storage_root=?", (path,)).fetchall():
                folder = record_folder(row)
                if available(folder):
                    db.execute(
                        "INSERT OR REPLACE INTO rt.replicas VALUES(?,?,?)",
                        (row["bvid"], path, folder.name),
                    )
        if protect:
            db.execute(
                "INSERT OR IGNORE INTO rt.download_holds SELECT ?,bvid FROM videos WHERE storage_root=?",
                (path, path),
            )
            db.execute(
                "INSERT OR IGNORE INTO rt.download_holds SELECT root,bv FROM rt.replicas WHERE root=?",
                (path,),
            )
            db.execute("DELETE FROM rt.jobs WHERE bv IN (SELECT bv FROM rt.download_holds)")
        if not permanent:
            return
        for table in ("jobs", "reviews", "video_plans", "suspended"):
            db.execute(
                f"DELETE FROM rt.{table} WHERE bv IN (SELECT bvid FROM videos WHERE storage_root=?)",
                (path,),
            )
        db.execute("DELETE FROM videos WHERE storage_root=?", (path,))
        db.execute("DELETE FROM rt.replicas WHERE root=?", (path,))
        db.execute("DELETE FROM rt.detached_index WHERE root=?", (path,))


class Registry:
    def __init__(self, m, value):
        self.m = m
        self.device = value.get("device") or uuid4().hex
        self.records = value.get("libraries", {})
        self.policy = {**DEFAULTS, **value.get("recovery", {})}
        self.check_at = 0
        self.conflicts = {}
        self.returning = set()
        self.changed = True
        with connect(m.state) as db:
            db.executescript(SCHEMA)

    def config(self):
        return {"device": self.device, "libraries": self.records, "recovery": self.policy}

    def options(self, payload):
        if (
            set(payload) != set(DEFAULTS)
            or payload["resume"] not in ("merge", "skip", "ask")
            or any(type(payload[k]) is not bool for k in DEFAULTS if k != "resume")
        ):
            raise Problem("恢复策略无效")
        self.policy = payload.copy()
        self.m.store()

    def remap(self, old, new):
        old, new = str(old), str(new)
        if old == new:
            return
        if new in self.records:
            raise Problem("新挂载点已关联其他缓存库")
        if old in self.records:
            self.records[new] = self.records.pop(old)
        with connect(self.m.state) as db:
            for table in ("replicas", "download_holds", "detached_index"):
                db.execute(f"UPDATE OR REPLACE {table} SET root=? WHERE root=?", (new, old))
        with connect(self.m.library) as db:
            db.execute("UPDATE videos SET storage_root=? WHERE storage_root=?", (new, old))
        self.changed = True

    def detach(self, path, choice):
        mode = choice.get("mode", "keep")
        protect = choice.get("protect", True)
        if mode not in ("keep", "forget") or type(protect) is not bool:
            raise Problem("请选择移除方式")
        purge(self.m, path, mode == "forget", protect)
        if mode == "forget":
            self.records.pop(path, None)
        elif path in self.records:
            self.records[path].update(status="removed", protect=protect)
        self.changed = True

    def prepare(self, roots, choices):
        paths = [str(p) for p in roots]
        old = {str(p) for p in [self.m.root, *self.m.old_roots]}
        if not isinstance(choices, dict) or any(
            k not in old - set(paths) or not isinstance(v, dict) for k, v in choices.items()
        ):
            raise Problem("缓存库路径已变化，请刷新")
        for option in choices.values():
            if (
                option.get("mode", "keep") not in ("keep", "forget")
                or type(option.get("protect", True)) is not bool
            ):
                raise Problem("请选择移除方式")
        seen = set()
        changes = []
        for root in roots:
            if not available(root):
                continue
            try:
                uid = read_marker(root).get("id")
            except (ValueError, OSError) as e:
                if str(root) in old:
                    continue
                raise Problem("无法读取缓存库标识，请检查磁盘") from e
            if uid:
                if uid in seen:
                    raise Problem("检测到相同缓存库标识，不能同时添加克隆盘")
                seen.add(uid)
                for key, rec in list(self.records.items()):
                    if key != str(root) and rec.get("id") == uid:
                        if key in paths or available(Path(key)):
                            raise Problem("缓存库已在其他路径登记，请核对原磁盘")
                        changes.append((key, root))
        for key, root in changes:
            self.remap(key, root)
            old.discard(key)
        for path in old - set(paths):
            self.detach(path, choices.get(path, {}))
        with connect(self.m.state) as db:
            db.executemany("DELETE FROM download_holds WHERE root=?", ((p,) for p in paths))
        for root in roots:
            rec = self.records.get(str(root))
            if rec and root == roots[0]:
                rec["mode"] = "write"
        self.changed = True

    def probe(self, root, offline=False):
        """A foreign owner requires explicit takeover, even on the primary."""
        path = str(root)
        rec = self.records.setdefault(
            path, {"name": root.name or path, "mode": "write" if root == self.m.root else "read"}
        )
        previous = rec.get("status")
        status = "offline"
        if not offline and available(root):
            try:
                marker = read_marker(root)
                if (
                    rec.get("id")
                    and rec["id"] != marker.get("id")
                    or root.resolve(strict=True) != root
                ):
                    status = "mismatch"
                else:
                    if not marker and rec["mode"] == "write":
                        claim(root, self.device, None)
                        marker = read_marker(root)
                    if marker:
                        rec["id"] = marker["id"]
                    if (
                        rec["mode"] == "read"
                        or marker.get("writer") != self.device
                        or not os.access(root, os.W_OK)
                    ):
                        status = "readonly"
                    elif rec.get("waiting"):
                        status = "waiting"
                    else:
                        status = "online"
            except (ValueError, RuntimeError):
                status = "mismatch"
            except OSError:
                status = "offline"
        if status == "online" and previous in ("removed", "offline", "readonly", "mismatch"):
            if self.policy["resume"] == "ask":
                status = "waiting"
                rec["waiting"] = True
            else:
                self.returning.add(path)
        rec["status"] = status
        if previous != status:
            self.changed = True
            if previous:
                self.m.log("info", f"缓存库 · {rec['name']} · {LABELS[status]}")
        return status

    def valid(self, root, writing=False):
        rec = self.records.get(str(root), {})
        if rec.get("status") not in (("online",) if writing else ("online", "waiting", "readonly")):
            return False
        try:
            if not available(root) or root.resolve(strict=True) != root:
                return False
            marker = read_marker(root)
            return marker.get("id") == rec.get("id") and (
                not writing or (marker.get("writer") == self.device and os.access(root, os.W_OK))
            )
        except (OSError, ValueError, RuntimeError):
            return False

    def manage(self, payload):
        path = payload.get("path")
        rec = self.records.get(path)
        if not rec:
            raise Problem("缓存库未登记")
        root = Path(path)
        op = payload.get("op")
        if op == "rename":
            name = payload.get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
                raise Problem("名称应为 1 至 60 个字符")
            rec["name"] = name.strip()
        elif op == "forget" and rec["status"] == "removed":
            self.detach(path, {"mode": "forget", "protect": payload.get("protect", True)})
        elif op == "read" and root in self.m.old_roots:
            rec["mode"] = "read"
            rec.pop("waiting", None)
        elif op == "write" and self.valid(root):
            rec["id"] = claim(root, self.device, rec.get("id"))
            rec["mode"] = "write"
        elif op in ("merge", "skip") and rec["status"] == "waiting" and self.valid(root):
            if read_marker(root)["writer"] != self.device:
                raise Problem("请先接管写入")
            rec.pop("waiting", None)
            rec["status"] = "online"
            if op == "skip":
                self.m.locate()
                self.skip(path)
        else:
            raise Problem("当前状态下无法执行，请连接原磁盘并重新识别")
        self.changed = True
        self.m.store()
        return self.m.locate()

    def skip(self, path):
        import updates

        now = time.time()
        with connect(self.m.state) as db:
            db.execute("ATTACH DATABASE ? AS lib", (str(self.m.library),))
            for row in db.execute(
                """SELECT p.*,t.kind FROM video_plans p JOIN update_tasks t USING(bv)
                    JOIN lib.videos ON bv=bvid WHERE storage_root=? AND due>0 AND due<=?""",
                (path, now),
            ).fetchall():
                due = updates.next_time(row["cached_at"], json.loads(row["spec"]), now)
                db.execute(
                    "UPDATE update_tasks SET due=?,retry=0 WHERE bv=? AND kind=?",
                    (due, row["bv"], row["kind"]),
                )
            for sub in self.m.cfg["creators"]:
                db.execute(
                    """UPDATE reviews SET updated=?,retry=0 WHERE mid=? AND updated<=?
                    AND bv IN (SELECT bvid FROM lib.videos WHERE storage_root=?)""",
                    (now, int(sub["uid"]), now - sub["minutes"] * 60, path),
                )

    def paused(self):
        with connect(self.m.library) as db:
            return {
                bv: self.conflicts.get(bv)
                or LABELS.get(self.records.get(root, {}).get("status"), "已移除")
                for bv, root in db.execute("SELECT bvid,storage_root FROM videos")
                if bv in self.conflicts or self.records.get(root, {}).get("status") != "online"
            }

    def annotate(self, items):
        """Use the replica index for lists. File requests re-check the actual drive."""
        online = {
            p for p, r in self.records.items() if r["status"] in ("online", "waiting", "readonly")
        }
        alternate = set()
        with connect(self.m.state) as db:
            for bv, path in db.execute("SELECT bv,root FROM replicas"):
                if path in online:
                    alternate.add(bv)
        for item in items:
            item["unmounted"] = item["storage_root"] not in online and item["bvid"] not in alternate

    def tasks(self):
        with connect(self.m.state) as db:
            db.execute("ATTACH DATABASE ? AS lib", (str(self.m.library),))
            rows = [
                dict(row)
                for row in db.execute("""
            SELECT bvid,title,storage_root,kind,due,retry,last,paused,reason,pending
            FROM update_tasks t JOIN lib.videos ON bvid=t.bv
            LEFT JOIN suspended s ON s.bv=t.bv
            LEFT JOIN portable_state p ON p.bv=t.bv
            ORDER BY paused, due=0, due,bvid""")
            ]
            if self.m.user:
                for sub in self.m.cfg["creators"]:
                    if not sub.get("custom", True):
                        continue
                    for row in db.execute(
                        """SELECT r.*,title,storage_root,reason,spec FROM reviews r
                      JOIN lib.videos ON r.bv=bvid LEFT JOIN suspended s ON s.bv=r.bv
                      LEFT JOIN video_plans p ON p.bv=r.bv WHERE uid=? AND mid=?""",
                        (self.m.user["uid"], sub["uid"]),
                    ):
                        done = row["completed"] >= sub["maximum"]
                        reason = row["reason"] or (
                            "已关闭评论更新"
                            if row["spec"] and not json.loads(row["spec"])["comments"]
                            else ""
                        )
                        rows.append(
                            {
                                "bvid": row["bv"],
                                "title": row["title"],
                                "storage_root": row["storage_root"],
                                "kind": "creator",
                                "due": 0 if done else row["updated"] + 60 * sub["minutes"],
                                "last": row["updated"],
                                "retry": row["retry"],
                                "paused": bool(reason),
                                "reason": reason,
                                "count": row["completed"],
                                "limit": sub["maximum"],
                            }
                        )
            return rows

    def overview(self):
        with connect(self.m.state) as db:
            db.execute("ATTACH DATABASE ? AS lib", (str(self.m.library),))
            counts = {
                row["storage_root"]: dict(row)
                for row in db.execute("""
             SELECT storage_root,count(*) count,sum(file_bytes) size,sum(amount) tasks,sum(amount>0) pending
             FROM (SELECT storage_root,file_bytes,(SELECT count(*) FROM update_tasks WHERE bv=bvid AND due>0) amount FROM lib.videos)
             GROUP BY storage_root""")
            }
            due, retry = db.execute(
                "SELECT count(DISTINCT CASE WHEN max(due,retry)<=? THEN bv END),count(DISTINCT CASE WHEN retry>0 THEN bv END) FROM update_tasks WHERE due>0 AND paused=0",
                (time.time(),),
            ).fetchone()
            held = db.execute("SELECT count(DISTINCT bv) FROM download_holds").fetchone()[0]
            paused = db.execute(
                "SELECT count(DISTINCT bv) FROM update_tasks JOIN suspended USING(bv) WHERE due>0"
            ).fetchone()[0]
            conflicts = db.execute(
                "SELECT count(*) FROM (SELECT bv FROM replicas GROUP BY bv HAVING count(*)>1)"
            ).fetchone()[0]
        items = []
        active = [str(p) for p in [self.m.root, *self.m.old_roots]]
        for path in [*active, *(k for k in self.records if k not in active)]:
            rec = self.records.get(path)
            if not rec:
                continue
            data = {"count": 0, "size": 0, "tasks": 0, "pending": 0}
            data.update(counts.get(path, {}))
            items.append(
                dict(data, **rec, path=path, primary=path == active[0], label=LABELS[rec["status"]])
            )
        return {
            "libraries": items,
            "recovery": self.policy,
            "held": held,
            "overdue": due,
            "retrying": retry,
            "duplicates": conflicts,
            "paused_count": paused,
        }


LABELS = {
    "online": "正常更新",
    "offline": "离线暂停",
    "readonly": "只读",
    "removed": "已移除",
    "waiting": "待确认恢复",
    "mismatch": "磁盘标识不符",
}


def index_copies(m, copies):
    with connect(m.state) as db:
        db.executemany(
            "DELETE FROM replicas WHERE root=?",
            ((str(p),) for p in [m.root, *m.old_roots] if p not in m.blocked),
        )
        db.executemany("INSERT OR REPLACE INTO replicas VALUES(?,?,?)", copies)
        db.executemany(
            "DELETE FROM download_holds WHERE bv=? AND NOT EXISTS (SELECT 1 FROM replicas WHERE root=download_holds.root AND bv=download_holds.bv)",
            ((bv,) for bv, _, _ in copies),
        )


def select_copy(m, bv, root, *, automatic=False):
    import portable
    from locations import recover

    with connect(m.state) as db:
        found = db.execute(
            "SELECT folder FROM replicas WHERE bv=? AND root=?", (bv, root)
        ).fetchone()
    if not found or not m.disks.valid(Path(root), True):
        raise Problem("请选择已接管的在线副本")
    folder = Path(root) / found[0]
    if not available(folder):
        raise Problem("副本缺失")
    data = recover(folder)
    remote = portable.read(folder, bv)
    if remote is not None:
        portable.check(remote, data["cached_at"])
    if automatic:
        with connect(m.state) as db:
            current = db.execute("SELECT * FROM portable_state WHERE bv=?", (bv,)).fetchone()
        if (
            current
            and current["archive"]
            and (
                not remote
                or current["archive"] != remote["archive"]
                or current["revision"] > remote["revision"]
                or (
                    current["revision"] == remote["revision"]
                    and current["token"] != remote["token"]
                )
            )
        ):
            return False
    if data["bvid"] != bv:
        raise Problem("视频身份不符")
    with connect(m.library) as db:
        db.execute("ATTACH DATABASE ? AS rt", (str(m.state),))
        row = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
        if not row or data["aid"] != row["aid"]:
            raise Problem("视频身份不符")
        db.execute(
            "UPDATE videos SET "
            + ",".join(k + "=?" for k in data)
            + ",volume_name=NULL,volume_uuid=NULL,verified_at=NULL,verification=NULL WHERE bvid=?",
            (*data.values(), bv),
        )
        if not automatic:
            db.execute("DELETE FROM rt.portable_state WHERE bv=?", (bv,))
        db.execute("DELETE FROM rt.download_holds WHERE bv=? AND root=?", (bv, root))
    m.location_revision += 1
    return True


def park(m, bv):
    """A detached library can explicitly allow re-download. Keep its old plan in reserve."""
    with connect(m.library) as db:
        db.execute("ATTACH DATABASE ? AS rt", (str(m.state),))
        row = db.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
        if not row:
            return
        rec = m.disks.records.get(row["storage_root"], {})
        if rec.get("status") != "removed" or rec.get("protect", True):
            return
        saved = {"videos": [dict(row)]}
        for table in ("video_plans", "update_tasks", "portable_state", "reviews"):
            saved[table] = [
                dict(r) for r in db.execute(f"SELECT * FROM rt.{table} WHERE bv=?", (bv,))
            ]
        db.execute(
            "INSERT OR REPLACE INTO rt.detached_index VALUES (?,?,?)",
            (bv, row["storage_root"], json.dumps(saved)),
        )
        db.execute("DELETE FROM rt.video_plans WHERE bv=?", (bv,))
        db.execute("DELETE FROM rt.reviews WHERE bv=?", (bv,))
        db.execute("DELETE FROM videos WHERE bvid=?", (bv,))


def unpark(m):
    with connect(m.library) as db:
        db.execute("ATTACH DATABASE ? AS rt", (str(m.state),))
        for bv, root, data in db.execute(
            "SELECT * FROM rt.detached_index WHERE bv NOT IN (SELECT bvid FROM videos)"
        ).fetchall():
            if not m.disks.valid(Path(root)):
                continue
            saved = json.loads(data)
            for table in ("videos", "video_plans", "update_tasks", "portable_state", "reviews"):
                for row in saved[table]:
                    db.execute(
                        "INSERT OR IGNORE INTO "
                        + ("rt." if table != "videos" else "")
                        + table
                        + " VALUES("
                        + ",".join("?" for _ in row)
                        + ")",
                        tuple(row.values()),
                    )
            db.execute("DELETE FROM rt.detached_index WHERE bv=?", (bv,))
