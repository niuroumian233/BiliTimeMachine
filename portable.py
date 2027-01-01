"""Mirror non-secret per-video progress. Local paths, accounts and retries stay local."""

import json
import math
import sqlite3
import time
from uuid import UUID, uuid4

import updates
from archive import connect, guarded, portable_metadata, record_folder
from bili import Problem
from locations import available, recover


def payload(db, bv):
    plan = db.execute("SELECT * FROM video_plans WHERE bv=?", (bv,)).fetchone()
    if not plan:
        return None
    tasks = {
        k: {"due": d, "last": t}
        for k, d, t in db.execute("SELECT kind,due,last FROM update_tasks WHERE bv=?", (bv,))
    }
    reviews = {}
    for mid, updated, count in db.execute(
        "SELECT mid,max(updated),max(completed) FROM reviews WHERE bv=? GROUP BY mid", (bv,)
    ):
        reviews[str(mid)] = {"updated": updated or 0, "completed": count}
    return {
        "cached_at": plan["cached_at"],
        "plan": json.loads(plan["spec"]),
        "tasks": tasks,
        "reviews": reviews,
    }


def check(remote, at):
    if (
        not isinstance(remote, dict)
        or remote.get("cached_at") != at
        or type(remote.get("revision")) != int
        or not 1 <= remote["revision"] < 2**62
    ):
        raise ValueError
    for key in ("archive", "token"):
        if not isinstance(remote[key], str) or UUID(remote[key]).hex != remote[key]:
            raise ValueError
    spec = updates.validate_plan(remote["plan"], allow_legacy_default=True)
    if set(remote["tasks"]) != {k for k in updates.LABELS if spec[k]}:
        raise ValueError

    def timestamp(t):
        return type(t) in (int, float) and math.isfinite(t) and 0 <= t <= 32503680000

    if not isinstance(remote["tasks"], dict) or not isinstance(remote["reviews"], dict):
        raise TypeError
    for task in remote["tasks"].values():
        if not timestamp(task["last"]) or not timestamp(task["due"]):
            raise ValueError
    for mid, item in remote["reviews"].items():
        if (
            not mid.isdigit()
            or not 0 < int(mid) < 2**63
            or not timestamp(item["updated"])
            or type(item["completed"]) != int
            or not 0 <= item["completed"] <= 10000
        ):
            raise ValueError


def restore_reviews(m, db, bv, remote):
    if not m.user:
        return
    for sub in m.cfg["creators"]:
        mid = sub["uid"]
        if mid in remote["reviews"]:
            info = remote["reviews"][mid]
            db.execute(
                """INSERT INTO reviews(uid,mid,bv,updated,completed) VALUES (?,?,?,?,?)
              ON CONFLICT(uid,mid,bv) DO UPDATE SET updated=max(updated,excluded.updated),
              completed=max(completed,excluded.completed),retry=CASE WHEN excluded.updated>updated THEN 0 ELSE retry END""",
                (m.user["uid"], int(mid), bv, info["updated"], info["completed"]),
            )


def import_progress(m, db, row, remote, local, folder):
    bv = row["bvid"]
    check(remote, row["cached_at"])
    if local and local["archive"]:
        if local["archive"] != remote["archive"] or local["revision"] > remote["revision"]:
            raise Problem("副本较旧或归档身份变化，请核对副本")
        if local["revision"] == remote["revision"]:
            if remote["token"] != local["token"]:
                raise Problem("归档修订冲突，请核对副本")
            restore_reviews(m, db, bv, remote)
            return
    # Fetch a fully validated record only when the portable revision has changed.
    values = recover(folder)
    if values["aid"] != row["aid"] or values["cached_at"] != row["cached_at"]:
        raise Problem("归档视频身份不匹配")
    for key in ("statistics_json", "history_json"):
        if not row[key]:
            continue
        before = json.loads(row[key])
        after = json.loads(values.get(key) or "[]")
        # Preserve observations made locally, including pre-upgrade history.
        known = {json.dumps(r, sort_keys=True) for r in after}
        combined = [
            r for r in before if r.get("time") and json.dumps(r, sort_keys=True) not in known
        ] + after
        combined.sort(key=lambda r: r.get("time") or "")
        values[key] = json.dumps(combined, ensure_ascii=False)
    db.execute(
        "UPDATE lib.videos SET " + ",".join(f"{key}=?" for key in values) + " WHERE bvid=?",
        (*values.values(), bv),
    )
    db.execute("UPDATE video_plans SET spec=? WHERE bv=?", (json.dumps(remote["plan"]), bv))
    db.execute("DELETE FROM update_tasks WHERE bv=?", (bv,))
    db.executemany(
        "INSERT INTO update_tasks(bv,kind,due,last) VALUES(?,?,?,?)",
        ((bv, k, v["due"], v["last"]) for k, v in remote["tasks"].items()),
    )
    restore_reviews(m, db, bv, remote)
    db.execute(
        """INSERT INTO portable_state(bv,archive,revision,token) VALUES(?,?,?,?)
     ON CONFLICT(bv) DO UPDATE SET archive=excluded.archive,revision=excluded.revision,token=excluded.token""",
        (bv, remote["archive"], remote["revision"], remote["token"]),
    )
    m.location_revision += 1


def read(folder, bv):
    path = folder / "shicang.json"
    if path.is_symlink():
        raise ValueError
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf8"))
    if data["bvid"] != bv:
        raise ValueError
    return data.get("progress")


def assert_current(m, bv, folder):
    with connect(m.state) as db:
        local = db.execute("SELECT * FROM portable_state WHERE bv=?", (bv,)).fetchone()
    remote = read(folder, bv)
    if (remote and (not local or remote.get("token") != local["token"])) or (
        local and local["archive"] and not remote
    ):
        raise Problem("归档进度已变化，请重新识别")


def export_one(m, db, row, folder, remote, force):
    bv = row["bvid"]
    data = payload(db, bv)
    if not data:
        return
    if remote:
        data["reviews"] = {**remote["reviews"], **data["reviews"]}
        if not force and all(remote.get(k) == v for k, v in data.items()):
            return
    data.update(
        archive=remote["archive"] if remote else uuid4().hex,
        revision=remote["revision"] + 1 if remote else 1,
        token=uuid4().hex,
    )
    if not m.disks.valid(folder.parent, True) or read(folder, bv) != remote:
        raise Problem("写入前缓存库状态已变化")

    def guard():
        if not m.disks.valid(folder.parent, True):
            raise Problem("原磁盘离线或写入权限已移交")

    with guarded(guard):
        portable_metadata(folder, dict(row), data)
    db.execute(
        "INSERT OR REPLACE INTO portable_state VALUES(?,?,?,?,NULL)",
        (bv, data["archive"], data["revision"], data["token"]),
    )


def sync(m, only=None, *, export=False, force=False):
    """Read newer revisions before applying pending local changes or publishing."""
    disks = m.disks
    with connect(m.state) as db:
        db.execute("ATTACH DATABASE ? AS lib", (str(m.library),))
        rows = db.execute(
            "SELECT * FROM lib.videos" + (" WHERE bvid=?" if only else ""), (only,) if only else ()
        ).fetchall()
        for row in rows:
            bv = row["bvid"]
            folder = record_folder(row)
            status = disks.records.get(row["storage_root"], {}).get("status")
            if status not in ("online", "readonly", "waiting") or not available(folder):
                continue
            try:
                db.execute("SAVEPOINT mirror")
                remote = read(folder, bv)
                local = db.execute("SELECT * FROM portable_state WHERE bv=?", (bv,)).fetchone()
                if remote is not None:
                    check(remote, row["cached_at"])
                if export:
                    if status != "online" or bv in disks.conflicts:
                        db.execute("RELEASE mirror")
                        continue
                    if (remote and (not local or local["token"] != remote["token"])) or (
                        not remote and local and local["archive"]
                    ):
                        raise Problem("检测到外部变更，请重新识别")
                    export_one(m, db, row, folder, remote, force)
                else:
                    if remote is not None:
                        import_progress(m, db, row, remote, local, folder)
                    elif local and local["archive"]:
                        raise Problem("归档进度缺失")
                    if status == "online" and local and local["pending"]:
                        updates.assign(db, bv, row["cached_at"], local["pending"], time.time())
                        db.execute("UPDATE portable_state SET pending=NULL WHERE bv=?", (bv,))
                    disks.conflicts.pop(bv, None)
                db.execute("RELEASE mirror")
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                Problem,
                sqlite3.IntegrityError,
                sqlite3.ProgrammingError,
            ) as exc:
                db.execute("ROLLBACK TO mirror")
                db.execute("RELEASE mirror")
                reason = (
                    str(exc) if isinstance(exc, Problem) else "归档无法同步，请检查磁盘及元数据"
                )
                if disks.conflicts.get(bv) != reason:
                    m.log("warn", bv + " · " + reason)
                disks.conflicts[bv] = reason


def downloaded(m, bv):
    """Publish progress per video so a later cancellation cannot lose this video's plan."""
    with connect(m.library) as lib:
        row = lib.execute("SELECT * FROM videos WHERE bvid=?", (bv,)).fetchone()
    if not row:
        return
    folder = record_folder(row)
    with connect(m.state) as db:
        if not db.execute("SELECT 1 FROM video_plans WHERE bv=?", (bv,)).fetchone():
            spec = db.execute("SELECT spec FROM update_presets WHERE active=1").fetchone()[0]
            updates.assign(db, bv, row["cached_at"], spec, 0)
        db.execute(
            "INSERT OR REPLACE INTO replicas VALUES(?,?,?)", (bv, row["storage_root"], folder.name)
        )
    sync(m, bv, export=True, force=True)
