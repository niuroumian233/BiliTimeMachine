"""Rebuild the self-contained demo from the two bundled clips with PYTHONPATH=. python tests/build_demo.py."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET

from archive import offline
from danmaku import parse, render_ass

p = Path(__file__).resolve().parents[1] / "demo"
m = {
    "title": "山湖晨光｜一叶轻帆穿过晨雾",
    "uploader_name": "Bili时光机 · 演示短片",
    "demo": True,
    "play_count": "1,286",
    "comment_status": "演示数据 · 含 1 条楼中楼回复",
    "cover_path": "cover.jpg",
    "published_at": "2026-12-30T07:12:00",
    "cached_at": "2026-12-30T09:24:00",
    "description": "晨光照进山谷，风把小船送向湖心。留意第 11 秒，飞鸟会从太阳前掠过。\n\n这是一段 18 秒的原创无声动画，第二集是飞鸟特写。两集分别演示 XML 和 ASS 弹幕。播放量、弹幕和评论均为演示数据。",
}
white, yellow, mint, pink = 0xFFFFFF, 0xFFDF85, 0x99FFEB, 0xFFC5DC
clips = [
    (
        "山湖晨光",
        [
            (0.1, 5, yellow, "早安，山湖"),
            (0.3, 1, white, "这片湖也太安静了"),
            (1.1, 1, mint, "晨光洒在水面上"),
            (1.8, 1, white, "远处还有一层山"),
            (3.7, 1, white, "喜欢这片晨雾"),
            (4.6, 1, pink, "红帆好漂亮！"),
            (5.1, 1, white, "水面在发光"),
            (6.2, 1, yellow, "这帧可以当壁纸了"),
            (6.85, 1, white, "好想去湖边坐坐"),
            (8.1, 1, mint, "注意看太阳附近"),
            (8.9, 5, white, "飞鸟掠过晨光"),
            (10.0, 4, yellow, "等到了！"),
            (10.2, 1, white, "一群鸟飞过去啦"),
            (10.7, 1, pink, "光影真好看"),
            (11.4, 1, white, "慢慢悠悠的小船"),
            (13.4, 6, mint, "风从左边来"),
            (14.6, 1, white, "再看一遍"),
            (15.1, 5, yellow, "祝你今天也有好心情"),
        ],
    ),
    (
        "飞鸟特写",
        [
            (0.0, 5, yellow, "换个角度看日出"),
            (0.15, 1, white, "这里离太阳更近了"),
            (0.6, 1, mint, "看，鸟群来了"),
            (1.3, 1, white, "慢放也很美"),
            (2.0, 4, pink, "喜欢这一刻"),
            (3.2, 1, white, "下一次再见"),
        ],
    ),
]
m["danmaku_count"] = sum(len(events) for _, events in clips)
parts = []
for cid, (title, events) in enumerate(clips, 1):
    base = p / f"P{cid:03}-{cid}"
    mp4 = base.with_suffix(".mp4")
    part = {
        "file": mp4.name,
        "quality": "720P",
        "codec": "AVC",
        "cid": cid,
        "title": title,
        "size": mp4.stat().st_size,
        "width": 1280,
        "height": 720,
    }
    root = ET.Element("i")
    ET.SubElement(root, "chatid").text = str(cid)
    ET.SubElement(root, "state").text = "0"
    for i, (t, mode, color, text) in enumerate(events):
        ET.SubElement(root, "d", p=f"{t},{mode},25,{color},0,0,a,{i}").text = text
    data = ET.tostring(root, encoding="utf-8")
    if cid == 1:
        base.with_suffix(".xml").write_bytes(data)
        part["xml"] = base.with_suffix(".xml").name
    base.with_suffix(".ass").write_text(render_ass(parse(data, cid), 1280, 720), encoding="utf-8")
    part["ass"] = base.with_suffix(".ass").name
    parts.append(part)
rows = []
for i, (name, body, likes) in enumerate(
    [
        ("山野拾光", "水面上的光一点点亮起来，像是真的在湖边等日出。", 28),
        ("远方来信", "最喜欢红帆的倒影，船在晃，影子也在晃。", 16),
        ("Bili时光机 · 演示短片", "谢谢你注意到这个细节！", 5),
        ("林间风", "点击 00:11，看到鸟群飞过太阳。", 12),
        ("南岸", "想把这一帧存下来当桌面。", 8),
    ]
):
    rows.append(
        {
            "id": i + 1,
            "name": name,
            "text": body,
            "likes": likes,
            "uid": 10001 + i,
            "parent": 2 if i == 2 else 0,
            "time": 1798649400 - [0, 480, 360, 900, 1420][i],
        }
    )
for name, items in [("comments", rows), ("parts", parts)]:
    (p / (name + ".json")).write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
(p / "index.html").write_text(offline(m, parts, rows, p), encoding="utf-8")
