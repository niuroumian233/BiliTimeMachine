"""SQLite extensions and snapshots shared by the downloader and library recovery."""

import json

from bili import Problem

FIELDS = {
    "like_count": "INTEGER",
    "coin_count": "INTEGER",
    "favorite_count": "INTEGER",
    "share_count": "INTEGER",
    "reply_count": "INTEGER",
    "duration": "INTEGER",
    "category": "TEXT",
    "copyright": "INTEGER",
    "tags_json": "TEXT",
    "uploader_avatar": "TEXT",
    "uploader_sign": "TEXT",
    "uploader_followers": "INTEGER",
    "profile_at": "TEXT",
    "video_status": "TEXT",
    "checked_at": "TEXT",
    "latest_json": "TEXT",
    "statistics_json": "TEXT",
    "history_json": "TEXT",
    "volume_name": "TEXT",
    "volume_uuid": "TEXT",
    "verified_at": "TEXT",
    "verification": "TEXT",
}

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS video_folders(
 bvid TEXT NOT NULL REFERENCES videos(bvid) ON DELETE CASCADE,
 uid INTEGER NOT NULL, fid INTEGER NOT NULL, name TEXT NOT NULL,
 added INTEGER, scanned_at TEXT NOT NULL, active INTEGER NOT NULL,
 PRIMARY KEY(bvid, uid, fid));
CREATE INDEX IF NOT EXISTS by_folder ON video_folders(uid,fid);
CREATE VIEW IF NOT EXISTS 收藏夹关联 AS
 SELECT bvid AS BV号, uid AS 账号UID, fid AS 收藏夹ID, name AS 收藏夹,
 added AS 收藏时间戳, scanned_at AS 最后扫描, active AS 仍在收藏夹 FROM video_folders;
CREATE VIEW IF NOT EXISTS 视频统计历史 AS
 SELECT v.bvid AS BV号, h.key+1 AS 序号,
 json_extract(h.value,'$.time') AS 采集时间,json_extract(h.value,'$.view') AS 播放量,
 json_extract(h.value,'$.danmaku') AS 弹幕量,json_extract(h.value,'$.coin') AS 投币数,
 json_extract(h.value,'$.like') AS 点赞数,json_extract(h.value,'$.favorite') AS 收藏数,
 json_extract(h.value,'$.share') AS 分享数,json_extract(h.value,'$.reply') AS 评论总数,
 json_extract(h.value,'$.followers') AS 粉丝数
 FROM videos v,json_each(v.statistics_json) h;
CREATE VIEW IF NOT EXISTS 评论更新历史 AS
 SELECT v.bvid AS BV号, h.key+1 AS 序号,
 json_extract(h.value,'$.time') AS 更新时间,json_extract(h.value,'$.kind') AS 类型,
 json_extract(h.value,'$.count') AS 已保存评论数,json_extract(h.value,'$.replies') AS 楼中楼数,
 json_extract(h.value,'$.likes') AS 评论获赞合计,json_extract(h.value,'$.total') AS 平台评论总数,
 json_extract(h.value,'$.status') AS 状态,
 json_extract(h.value,'$.fetched') AS 本次获取数,json_extract(h.value,'$.retained') AS 历史留存数
 FROM videos v,json_each(v.history_json) h;
CREATE VIEW IF NOT EXISTS 分P校验 AS
 SELECT v.bvid AS BV号, json_extract(p.value,'$.file') AS 文件,
 json_extract(p.value,'$.size') AS 字节数,json_extract(p.value,'$.sha256') AS SHA256,
 v.verified_at AS 最近检查,v.verification AS 视频检查结果 FROM videos v,json_each(v.parts_json) p;
"""


def sync_folders(db, uid, scans):
    """Use only fully read folders. Keep historical associations when a favorite disappears."""
    for fid, (name, scanned, videos) in scans.items():
        db.execute(
            "UPDATE video_folders SET active=0, name=?,scanned_at=? WHERE uid=? AND fid=? AND julianday(scanned_at)<=julianday(?)",
            (name, scanned, uid, fid, scanned),
        )
        db.executemany(
            """
          INSERT INTO video_folders(bvid,uid,fid,name,added,scanned_at,active)
          SELECT bvid,?,?,?,?,?,1 FROM videos WHERE bvid=?
          ON CONFLICT(bvid,uid,fid) DO UPDATE SET name=excluded.name,
          added=excluded.added,scanned_at=excluded.scanned_at,active=1
          WHERE julianday(video_folders.scanned_at)<=julianday(excluded.scanned_at)""",
            ((uid, fid, name, added, scanned, bv) for bv, (added, _) in videos.items()),
        )


def legacy_history(count, status):
    return json.dumps(
        [{"kind": "旧库记录", "time": None, "count": count, "status": status}],
        ensure_ascii=False,
    )


def append_history(m, rows, kind, when, total):
    history = json.loads(m.get("history_json") or "[]")
    retained = sum(bool(row.get("retained_since")) for row in rows)
    history.append(
        {
            "time": when,
            "kind": kind,
            "count": len(rows),
            "fetched": len(rows) - retained,
            "retained": retained,
            "total": total,
            "replies": sum(bool(row.get("parent")) for row in rows),
            "likes": sum(int(row.get("likes") or 0) for row in rows),
            "status": m["comment_status"],
        }
    )
    m["history_json"] = json.dumps(history, ensure_ascii=False)


def number(n):
    return n if type(n) is int and n >= 0 else None


def video_status(item):
    state = item.get("state")
    if state == -100:
        return "已删除"
    if state == -50:
        return "仅自己可见"
    if state in (-4, -2, -1):
        return "不可见"
    return "可访问" if item.get("pages") else "状态未知"


def unavailable(code):
    return {
        62002: "不可见",
        62004: "审核中",
        -404: "失效或不存在",
        -403: "访问受限",
    }.get(code)


def capture(m, item, detail, when, initial=False):
    """Keep the first snapshot immutable. Later observations have their own timestamp."""
    stat = item.get("stat") or {}
    card = detail.get("Card") or {}
    profile = card.get("card") or {}
    if str(profile.get("mid") or m["uploader_uid"]) != str(m["uploader_uid"]):
        card, profile = {}, {}
    followers = number(card.get("follower", profile.get("fans")))
    counts = {
        k: number(stat.get(k))
        for k in ("like", "coin", "favorite", "share", "reply", "view", "danmaku")
    }
    if initial:
        # The view and detail responses can omit different engagement counters.
        extra = (detail.get("View") or {}).get("stat") or {}
        for key in ("coin", "favorite", "like", "reply", "share"):
            if counts[key] is None:
                counts[key] = number(extra.get(key))
    current = dict(counts, followers=followers, time=when)
    history = json.loads(m.get("statistics_json") or "[]")
    if not history or history[-1] != current:
        history.append(current)
    m["statistics_json"] = json.dumps(history)
    if initial:
        m.update({k + "_count": counts[k] for k in ("like", "coin", "favorite", "share", "reply")})
        m["uploader_followers"] = followers
    if m.get("uploader_sign") is None and isinstance(profile.get("sign"), str):
        m.update(uploader_sign=profile["sign"], profile_at=when)
    if m.get("tags_json") is None and isinstance(detail.get("Tags"), list):
        tags = [
            t["tag_name"]
            for t in detail["Tags"]
            if isinstance(t, dict) and isinstance(t.get("tag_name"), str)
        ]
        m["tags_json"] = json.dumps(list(dict.fromkeys(tags)), ensure_ascii=False)
    m.update(
        duration=m.get("duration") or number(item.get("duration")),
        category=m.get("category") or item.get("tname_v2") or item.get("tname"),
        copyright=m.get("copyright") or number(item.get("copyright")),
        latest_json=json.dumps(current),
        checked_at=when,
        video_status=video_status(item),
    )
    return profile.get("face") or (item.get("owner") or {}).get("face")


def portable_fields(data):
    values = {}
    for field, kind in FIELDS.items():
        v = data.get(field)
        if v is None or field in (
            "volume_name",
            "volume_uuid",
            "verified_at",
            "verification",
        ):
            continue
        if kind == "INTEGER" and number(v) is None or kind == "TEXT" and not isinstance(v, str):
            continue
        if field.endswith("_json"):
            try:
                decoded = json.loads(v)
            except ValueError:
                continue
            if field == "latest_json":
                if not isinstance(decoded, dict):
                    continue
            elif not isinstance(decoded, list) or not all(
                isinstance(r, str if field == "tags_json" else dict) for r in decoded
            ):
                continue
        values[field] = v
    return values


def validate_detail(data, bv):
    if not isinstance(data, dict) or (data.get("View") or {}).get("bvid") != bv:
        raise Problem("视频详情不完整")
    return data
