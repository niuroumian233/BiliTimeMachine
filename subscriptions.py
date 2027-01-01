"""Local subscriptions. Negative source IDs keep upload queues separate from favorites."""

import re
import time
from urllib.parse import urlsplit

from archive import connect
from bili import Problem

TABLES = """
CREATE TABLE IF NOT EXISTS creators (
 uid INTEGER, mid INTEGER, newest INTEGER, name TEXT, PRIMARY KEY(uid,mid));
CREATE TABLE IF NOT EXISTS reviews (
 uid INTEGER, mid INTEGER, bv TEXT, updated REAL, completed INTEGER DEFAULT 0,
 retry REAL DEFAULT 0, PRIMARY KEY(uid,mid,bv));
"""


def creator_id(value):
    raw = str(value).strip()
    if not re.fullmatch(r"[0-9]+", raw):
        try:
            url = urlsplit(raw if "://" in raw else "https://" + raw)
            if url.scheme not in ("http", "https") or url.netloc.lower() not in (
                "space.bilibili.com",
                "m.bilibili.com",
            ):
                raise ValueError
            match = (
                re.fullmatch(r"/([0-9]+)(?:/.*)?", url.path)
                if url.hostname == "space.bilibili.com"
                else re.fullmatch(r"/space/([0-9]+)(?:/.*)?", url.path)
            )
            raw = match[1] if match else ""
        except ValueError:
            raw = ""
    if not re.fullmatch("[0-9]{1,19}", raw) or not 0 < int(raw) < 2**63:
        raise Problem("请输入有效的 UID 或 B 站个人主页链接")
    return str(int(raw))


def check_sources(cfg):
    if not isinstance(cfg["folders"], list) or not isinstance(cfg["creators"], list):
        raise Problem("扫描来源格式错误")
    seen = set()
    for f in cfg["folders"]:
        if (
            not isinstance(f, dict)
            or set(f) != {"id", "name"}
            or type(f["id"]) is not int
            or not 0 <= f["id"] < 2**63
            or not isinstance(f["name"], str)
            or not f["name"].strip()
            or len(f["name"]) > 120
        ):
            raise Problem("收藏夹信息无效")
        key = f["id"] or f["name"]
        if key in seen:
            raise Problem("请勿重复勾选同一收藏夹")
        seen.add(key)
    seen.clear()
    for sub in cfg["creators"]:
        if (
            not isinstance(sub, dict)
            or set(sub) - {"custom"} != {"uid", "minutes", "maximum"}
            or type(sub.get("custom", True)) is not bool
        ):
            raise Problem("UP 主设置无效")
        sub["uid"] = creator_id(sub["uid"])
        if sub["uid"] in seen:
            raise Problem("该 UP 主已添加")
        seen.add(sub["uid"])
        if type(sub["minutes"]) is not int or not 1 <= sub["minutes"] <= 43200:
            raise Problem("评论更新间隔应为 1 至 43200 分钟")
        if type(sub["maximum"]) is not int or not 0 <= sub["maximum"] <= 10000:
            raise Problem("评论更新上限应为 0 至 10000 次")
    if cfg["enabled"] and not (cfg["folder"] or cfg["folders"] or cfg["creators"]):
        raise Problem("请先勾选收藏夹或添加 UP 主")


def remove_creator(state, uid, mid):
    with connect(state) as db:
        for table in ("creators", "reviews"):
            db.execute(f"DELETE FROM {table} WHERE uid=? AND mid=?", (uid, mid))
        for table in ("known", "jobs"):
            db.execute(f"DELETE FROM {table} WHERE uid=? AND fid=?", (uid, -mid))


def creator_jobs(state, api, uid, mid, report):
    with connect(state) as db:
        row = db.execute(
            "SELECT newest,name FROM creators WHERE uid=? AND mid=?", (uid, mid)
        ).fetchone()
    since = row["newest"] if row else None
    videos, name = api.uploads(mid, since, report)
    name = name or (row["name"] if row else "") or str(mid)
    newest = max([since or 0] + [v[0] for v in videos.values()])
    with connect(state) as db:
        for bv, (created, title) in videos.items():
            if created < (since or 0):
                continue
            known = db.execute(
                "INSERT OR IGNORE INTO known VALUES(?,?,?,?)", (uid, -mid, bv, created)
            )
            if row and known.rowcount:
                db.execute("INSERT OR IGNORE INTO jobs VALUES(?,?,?,?,'')", (uid, -mid, bv, title))
        db.execute("INSERT OR REPLACE INTO creators VALUES(?,?,?,?)", (uid, mid, newest, name))
        db.execute("DELETE FROM known WHERE uid=? AND fid=? AND added<?", (uid, -mid, newest))
        jobs = db.execute(
            "SELECT bv,title FROM jobs WHERE uid=? AND fid=? ORDER BY rowid", (uid, -mid)
        ).fetchall()
    return name, jobs, row is None


def review_plan(state, uid, creators, disabled=()):
    if not creators or not uid:
        return {}, []
    summary, queue = {}, []
    with connect(state) as db:
        for sub in creators:
            mid = int(sub["uid"])
            name = db.execute(
                "SELECT name FROM creators WHERE uid=? AND mid=?", (uid, mid)
            ).fetchone()
            stats = {"name": name[0] if name else "", "pending": 0, "completed": 0, "next": 0}
            for row in db.execute("SELECT * FROM reviews WHERE uid=? AND mid=?", (uid, mid)):
                stats["completed"] += row["completed"]
                if (
                    not sub.get("custom", True)
                    or row["bv"] in disabled
                    or row["completed"] >= sub["maximum"]
                ):
                    continue
                when = max(row["retry"], row["updated"] + sub["minutes"] * 60)
                queue.append((when, mid, row["bv"], row["completed"], sub["maximum"]))
                stats["pending"] += 1
                stats["next"] = min(stats["next"] or when, when)
            summary[str(mid)] = stats
    return summary, sorted(queue)


def finish_review(state, uid, mid, bv, success):
    with connect(state) as db:
        if success:
            db.execute(
                "UPDATE reviews SET completed=completed+1,updated=?,retry=0 WHERE uid=? AND mid=? AND bv=?",
                (time.time(), uid, mid, bv),
            )
        else:
            db.execute(
                "UPDATE reviews SET retry=? WHERE uid=? AND mid=? AND bv=?",
                (time.time() + 300, uid, mid, bv),
            )
