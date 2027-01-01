"""Persistent library update schedules, anchored to each video's original cache time."""

import calendar
import json
import time
from datetime import datetime

from archive import connect
from bili import Problem

LABELS = {"metadata": "视频信息", "danmaku": "弹幕", "comments": "评论区"}
UNITS = {"minute": 1, "hour": 60, "day": 1440, "week": 10080, "month": 43200, "year": 518400}
DEFAULT_NAME = "默认方案"
_LONG_TERM_POINTS = [[1, "week"], [1, "month"], [6, "month"], [1, "year"], [2, "year"]]
_LEGACY_DEFAULT_POINTS = [[h, "hour"] for h in (1, 6, 12, 24, 48)] + _LONG_TERM_POINTS
DEFAULT_PLAN = {
    "name": DEFAULT_NAME,
    "comments": True,
    "danmaku": True,
    "metadata": True,
    "points": [[h, "hour"] for h in (1, 2, 4, 6, 12, 24, 48)] + _LONG_TERM_POINTS,
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS update_presets(name TEXT PRIMARY KEY, spec TEXT NOT NULL, active INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS video_plans(bv TEXT PRIMARY KEY, cached_at TEXT NOT NULL, spec TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS update_tasks(
 bv TEXT REFERENCES video_plans(bv) ON DELETE CASCADE, kind TEXT,
 due REAL NOT NULL, retry REAL DEFAULT 0, last REAL DEFAULT 0,
 paused INTEGER DEFAULT 0, PRIMARY KEY(bv,kind));
CREATE INDEX IF NOT EXISTS by_update_due ON update_tasks(paused,due);
"""


def validate_plan(plan, *, allow_legacy_default=False):
    if not isinstance(plan, dict) or set(plan) != {"name", "points", *LABELS}:
        raise Problem("请检查更新方案")
    name = plan["name"]
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 40
        or any(ord(c) < 32 for c in name)
    ):
        raise Problem("请输入 1 至 40 个字符的方案名称")
    if any(type(plan[k]) is not bool for k in LABELS):
        raise Problem("更新开关无效")
    points = plan["points"]
    if not isinstance(points, list) or not 1 <= len(points) <= 100:
        raise Problem("请设置 1 至 100 个更新时间点")
    seen = set()
    for point in points:
        if not isinstance(point, list) or len(point) != 2:
            raise Problem("更新时间点无效")
        n, unit = point
        if (
            type(n) is not int
            or not isinstance(unit, str)
            or unit not in UNITS
            or n < 1
            or n * UNITS[unit] > 52560000
        ):
            raise Problem("请输入正整数，更新时间最长为 100 年")
        key = (unit in ("month", "year"), n * UNITS[unit])
        if key in seen:
            raise Problem("存在重复的更新时间点")
        seen.add(key)
    points = sorted(points, key=lambda p: p[0] * UNITS[p[1]])
    if name.strip() == DEFAULT_NAME and points != DEFAULT_PLAN["points"]:
        if not allow_legacy_default or points != _LEGACY_DEFAULT_POINTS:
            raise Problem("默认方案的时间点固定，请另存为新方案")
    return dict(plan, name=name.strip(), points=points)


def timeline(cached_at, points):
    origin = datetime.fromisoformat(cached_at)
    local = origin.astimezone().replace(tzinfo=None)
    result = set()
    for n, unit in points:
        if unit in ("month", "year"):
            # Always calculate from the original date. Jan 31 -> Feb 28 -> Mar 31.
            year, mon = divmod(
                local.year * 12 + local.month - 1 + n * (12 if unit == "year" else 1), 12
            )
            day = min(local.day, calendar.monthrange(year, mon + 1)[1])
            result.add(local.replace(year=year, month=mon + 1, day=day).timestamp())
        else:
            result.add(origin.timestamp() + n * UNITS[unit] * 60)
    return sorted(result)


def next_time(cached_at, plan, after):
    return next((t for t in timeline(cached_at, plan["points"]) if t > after), 0)


def initialize(state):
    with connect(state) as db:
        db.executescript(SCHEMA)
        db.execute(
            "INSERT OR IGNORE INTO update_presets VALUES(?,?,1)",
            (DEFAULT_NAME, json.dumps(DEFAULT_PLAN)),
        )
        # Upgrade only the template. Each video owns its schedule and progress.
        row = db.execute("SELECT spec FROM update_presets WHERE name=?", (DEFAULT_NAME,)).fetchone()
        preset = json.loads(row["spec"])
        if preset["points"] == _LEGACY_DEFAULT_POINTS:
            preset["points"] = DEFAULT_PLAN["points"]
            db.execute(
                "UPDATE update_presets SET spec=? WHERE name=?",
                (json.dumps(preset, ensure_ascii=False), DEFAULT_NAME),
            )


def assign(db, bv, cached_at, spec, after):
    plan = json.loads(spec)
    try:
        due = next_time(cached_at, plan, after)
    except (TypeError, ValueError, OverflowError, OSError):
        # A malformed legacy timestamp should not prevent the library from opening.
        due = 0
    db.execute("DELETE FROM update_tasks WHERE bv=?", (bv,))
    db.execute(
        "INSERT INTO video_plans VALUES(?,?,?) ON CONFLICT(bv) DO UPDATE SET cached_at=excluded.cached_at,spec=excluded.spec",
        (bv, cached_at, spec),
    )
    db.executemany(
        "INSERT INTO update_tasks(bv,kind,due) VALUES(?,?,?)",
        ((bv, k, due) for k in LABELS if plan[k]),
    )


def sync(
    state,
    library,
    *,
    change=None,
    apply_existing=False,
    new_download=False,
    targets=None,
    deferred=(),
):
    """Freeze a private copy of the selected preset for every BV, independent of later edits."""
    now = time.time()
    with connect(library) as source:
        videos = dict(source.execute("SELECT bvid,cached_at FROM videos"))
    with connect(state) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT spec FROM update_presets WHERE active=1").fetchone()[0]
        existing = dict(db.execute("SELECT bv,cached_at FROM video_plans"))
        db.executemany(
            "DELETE FROM video_plans WHERE bv=?", ((bv,) for bv in existing.keys() - videos.keys())
        )
        spec = old
        if change is not None:
            plan = validate_plan(change)
            if type(apply_existing) is not bool:
                raise Problem("请选择是否应用到已有视频")
            spec = json.dumps(plan, ensure_ascii=False)
            db.execute("UPDATE update_presets SET active=0 WHERE active=1")
            db.execute("INSERT OR REPLACE INTO update_presets VALUES(?,?,1)", (plan["name"], spec))
        for bv, at in videos.items():
            if apply_existing and (targets is None or bv in targets):
                if bv in deferred:
                    if bv not in existing:
                        assign(db, bv, at, old, now)
                    db.execute(
                        "INSERT INTO portable_state(bv,pending) VALUES(?,?) ON CONFLICT(bv) DO UPDATE SET pending=excluded.pending",
                        (bv, spec),
                    )
                else:
                    assign(db, bv, at, spec, now)
                    db.execute("UPDATE portable_state SET pending=NULL WHERE bv=?", (bv,))
            elif existing.get(bv) != at:
                assign(db, bv, at, old, 0 if new_download else now)


def delete_preset(state, name):
    if not isinstance(name, str) or name == DEFAULT_NAME:
        raise Problem("不能删除默认方案")
    with connect(state) as db:
        if not db.execute("DELETE FROM update_presets WHERE name=? AND active=0", (name,)).rowcount:
            raise Problem("请先切换到其他方案")


def schedule(state, uid, creators, formats, suspended=None):
    with connect(state) as db:
        overrides = {int(sub["uid"]) for sub in creators if sub.get("custom", True)}
        custom = set()
        disabled = set()
        if uid and overrides:
            for row in db.execute(
                """SELECT r.mid,r.bv,p.spec FROM reviews r LEFT JOIN video_plans p ON p.bv=r.bv
                  WHERE r.uid=?""",
                (uid,),
            ):
                if row["mid"] in overrides:
                    custom.add(row["bv"])
                    if row["spec"] and not json.loads(row["spec"])["comments"]:
                        disabled.add(row["bv"])
        db.execute("UPDATE update_tasks SET paused=0 WHERE paused=1")
        db.executemany(
            "UPDATE update_tasks SET paused=1 WHERE bv=? AND kind='comments'",
            ((bv,) for bv in custom),
        )
        if not formats:
            db.execute("UPDATE update_tasks SET paused=1 WHERE kind='danmaku'")
        if suspended is not None:
            db.execute("DELETE FROM suspended")
            db.executemany("INSERT INTO suspended VALUES(?,?)", suspended.items())
            db.execute("UPDATE update_tasks SET paused=1 WHERE bv IN (SELECT bv FROM suspended)")
            disabled.update(suspended)
        pending, due = (
            db.execute("""SELECT count(DISTINCT bv), min(max(due,retry)) FROM update_tasks
               WHERE paused=0 AND due>0""").fetchone()
        )
        presets = db.execute("SELECT spec,active FROM update_presets ORDER BY rowid").fetchall()
        plans = [json.loads(r["spec"]) for r in presets]
        plans.sort(key=lambda p: p["name"] != DEFAULT_NAME)
        active = next(json.loads(r["spec"])["name"] for r in presets if r["active"])
    return {"presets": plans, "active": active, "next": due or 0, "pending": pending}, disabled


def due_tasks(state, now):
    with connect(state) as db:
        return db.execute(
            """SELECT t.bv,t.kind,t.due,t.retry,p.spec,p.cached_at FROM update_tasks t
            JOIN video_plans p ON p.bv=t.bv WHERE t.paused=0 AND t.due>0 AND max(t.due,t.retry)<=?
            ORDER BY t.bv, CASE t.kind WHEN 'metadata' THEN 0 WHEN 'danmaku' THEN 1 ELSE 2 END""",
            (now,),
        ).fetchall()


def finish(state, task, success):
    now = time.time()
    with connect(state) as db:
        key = (task["bv"], task["kind"])
        # Coalesce missed milestones into one observation after sleep or downtime.
        due = next_time(task["cached_at"], json.loads(task["spec"]), max(now, task["due"]))
        if success:
            db.execute(
                "UPDATE update_tasks SET due=?,retry=0,last=? WHERE bv=? AND kind=?",
                (due, now, *key),
            )
        elif not task["retry"] and (not due or due > now + 300):
            db.execute("UPDATE update_tasks SET retry=? WHERE bv=? AND kind=?", (now + 300, *key))
        else:
            # Don't poll deleted videos or closed comment sections forever.
            db.execute("UPDATE update_tasks SET due=?,retry=0 WHERE bv=? AND kind=?", (due, *key))


def attach_status(state, items):
    with connect(state) as db:
        for item in items:
            bv = item["bvid"]
            paused = db.execute("SELECT reason FROM suspended WHERE bv=?", (bv,)).fetchone()
            item["pause_reason"] = paused[0] if paused else ""
            row = db.execute("SELECT spec FROM video_plans WHERE bv=?", (bv,)).fetchone()
            if row:
                item["update_plan"] = json.loads(row[0])
                item["update_tasks"] = {
                    t["kind"]: dict(t)
                    for t in db.execute(
                        "SELECT kind,due,retry,last,paused FROM update_tasks WHERE bv=?", (bv,)
                    )
                }


def save_preset(state, plan):
    plan = validate_plan(plan)
    with connect(state) as db:
        result = db.execute(
            """INSERT INTO update_presets VALUES(?,?,0)
            ON CONFLICT(name) DO UPDATE SET spec=excluded.spec WHERE active=0""",
            (plan["name"], json.dumps(plan, ensure_ascii=False)),
        )
        if not result.rowcount:
            raise Problem("更改当前方案时，请选择应用范围")
