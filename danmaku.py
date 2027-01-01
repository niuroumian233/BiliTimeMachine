"""Bilibili XML snapshots and player-compatible ASS sidecars."""

import math
import re
import unicodedata
from xml.etree import ElementTree

from bili import Problem
from volumes import directory_link

FORMATS = ("xml", "ass")


def requested(cfg):
    return tuple(fmt for fmt in FORMATS if cfg.get("danmaku_" + fmt))


def parse(raw, cid):
    # Reject HTML/error payloads before saving. Never reserialize the original XML.
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise Problem("弹幕 XML 含有无效声明")
    try:
        clean = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", raw)
        root = ElementTree.fromstring(clean.decode("utf-8-sig"))
    except (UnicodeError, ElementTree.ParseError) as exc:
        raise Problem("弹幕接口未返回有效 XML") from exc
    if root.tag != "i" or root.findtext("chatid", str(cid)).strip() != str(cid):
        raise Problem("弹幕与当前分 P 不匹配")
    if root.findtext("state", "0").strip() != "0":
        raise Problem("该分 P 的弹幕暂不可用")
    return root.findall("d")


def merge_snapshots(folder, part, nodes):
    """Prefer current text for each row ID. Keep the downloaded XML byte-for-byte."""
    name = part["file"]
    if not re.fullmatch(r"P[0-9]+-[0-9]+[.]mp4", name):
        raise Problem("分 P 文件名无效")
    path = (folder / name).with_suffix(".xml")
    history = folder / "danmaku-history"
    snapshots = [path]
    if not directory_link(history) and history.is_dir():
        snapshots += sorted(history.glob(path.stem + ".*.xml"), key=lambda p: p.name)
    result = []
    seen = set()

    def add(group):
        for node in group:
            raw = node.get("p", "")
            fields = raw.split(",")
            key = (
                fields[7]
                if len(fields) > 7 and fields[7].isdigit() and int(fields[7])
                else (raw, node.text)
            )
            if key not in seen:
                seen.add(key)
                result.append(node)

    add(nodes)
    for file in snapshots:
        if file.is_symlink() or not file.is_file():
            continue
        try:
            add(parse(file.read_bytes(), part["cid"]))
        except (OSError, Problem):
            continue
    return result


def timestamp(cs):
    seconds, hundredths = divmod(cs, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{hundredths:02}"


def events(nodes, *, for_ass=True):
    # Modes 7–9 may contain animation data or code. They stay only in the XML.
    for node in nodes:
        fields = node.get("p", "").split(",")
        try:
            start = round(float(fields[0]) * 100)
            mode, size, rgb = map(int, fields[1:4])
        except (ValueError, OverflowError):
            continue
        text = " ".join((node.text or "").splitlines()).strip()
        if not text or mode not in range(1, 7) or not 0 <= start < 36000000:
            continue
        # Prevent user text from becoming ASS override tags or line breaks.
        if for_ass:
            text = text.translate(str.maketrans({"{": "｛", "}": "｝", chr(92): "＼"}))
        color = f"{rgb & 255:02X}{(rgb >> 8) & 255:02X}{(rgb >> 16) & 255:02X}"
        yield start, mode, min(58, max(24, round(min(size, 64) * 1.8))), color, text


def render_ass(nodes, width=1920, height=1080):
    if not width or not height or not 0.2 <= width / height <= 5:
        width, height = 1920, 1080
    # A square virtual pixel grid keeps the font and motion proportional in portrait videos.
    scale = 1080 / min(width, height)
    w, h = round(width * scale), round(height * scale)
    lines = [
        f"""[Script Info]
Title: Bilibili Danmaku
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: DM,PingFang SC,45,&H00FFFFFF,&H00FFFFFF,&H00101010,&H60000000,0,0,0,0,100,100,0,0,1,2,0,8,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""
    ]
    # Each track can be reused by a same-speed follower after the tail has entered.
    # Other directions and fixed text must wait until the entire track clears.
    lanes = [(0, 0, 0)] * ((h - 12) // 66)
    for start, mode, size, color, text in sorted(events(nodes), key=lambda row: row[0]):
        direction = -1 if mode <= 3 else 1 if mode == 6 else 0
        order = range(len(lanes) - 1, -1, -1) if mode == 4 else range(len(lanes))

        def available(i, motion=direction, now=start):
            previous, ready, clear = lanes[i]
            return max(now, ready if motion and motion == previous else clear)

        lane = min(order, key=available)
        y = 6 + lane * 66
        if direction:
            units = sum(1 if unicodedata.east_asian_width(c) in ("W", "F") else 0.65 for c in text)
            span = math.ceil(size * units * 1.08) + 24
            travel = round(720 * span / w)
            end = start + 720 + travel
            x1, x2 = w + span // 2, -span // 2
            if direction == 1:
                x1, x2 = x2, x1
            placement = rf"\move({x1},{y},{x2},{y})"
            ready = start + travel + 12
        else:
            end = ready = start + 450
            placement = rf"\pos({w // 2},{y})"
        lanes[lane] = (direction, ready, end)
        border = r"\3c&HFFFFFF&" if max(bytes.fromhex(color)) < 90 else ""
        tags = rf"{{{placement}\fs{size}\1c&H{color}&{border}}}"
        lines.append(f"Dialogue: 0,{timestamp(start)},{timestamp(end)},DM,,0,0,0,,{tags}{text}")
    return "\ufeff" + "\n".join(lines) + "\n"


def ass_time(value):
    h, m, s = value.strip().split(":")
    return round((int(h) * 3600 + int(m) * 60 + float(s)) * 100)


def ass_events(source):
    """Recover the timing and geometry of Shicang ASS, without executing override tags."""
    height = re.search(r"(?im)^PlayResY:\s*(\d+)", source)
    height = int(height[1]) if height else 1080
    for line in source.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        fields = line.split(",", 9)
        if len(fields) != 10:
            continue
        try:
            start, end = map(ass_time, fields[1:3])
        except (ValueError, OverflowError):
            continue
        body = fields[9]
        text = re.sub(r"\{[^}]*\}", "", body).replace(r"\N", " ").strip()
        if not text or not 0 <= start < end:
            continue
        motion = re.search(r"\\move\((-?\d+),-?\d+,(-?\d+),", body)
        fixed = re.search(r"\\pos\(-?\d+,(-?\d+)\)", body)
        if motion:
            mode = 1 if int(motion[1]) > int(motion[2]) else 6
        else:
            mode = 4 if fixed and int(fixed[1]) > height / 2 else 5
        size = re.search(r"\\fs(\d{1,3})", body)
        color = re.search(r"\\1?c&H([0-9a-fA-F]{6})&", body)
        yield (
            start,
            mode,
            int(size[1]) if size else 45,
            color[1] if color else "FFFFFF",
            text,
            end - start,
        )


def playback_track(folder, part):
    """Build a portable, script-free data set for one part, preferring the original XML."""
    name = part["file"]
    if not re.fullmatch(r"P\d+-\d+\.mp4", name):
        raise Problem("本地视频文件名无效")
    track = {"file": name, "format": "", "events": [], "files": []}
    if folder is None:
        return track
    formats = ("ass", "xml") if part.get("dm_prefer") == "ass" else FORMATS
    for fmt in formats:
        path = (folder / name).with_suffix("." + fmt)
        if path.is_symlink() or not path.is_file():
            continue
        track["files"].append(path.name)
        if track["events"]:
            continue
        try:
            if fmt == "xml":
                nodes = parse(path.read_bytes(), part["cid"])
                if part.get("dm_history"):
                    nodes = merge_snapshots(folder, part, nodes)
                source = ((*row, 0) for row in events(nodes, for_ass=False))
            else:
                source = ass_events(path.read_text(encoding="utf-8-sig"))
            rows = [
                (cs, mode, size, "#" + bgr[4:] + bgr[2:4] + bgr[:2], text, duration)
                for cs, mode, size, bgr, text, duration in source
            ]
            rows.sort(key=lambda row: row[0])
            track.update(format=fmt.upper(), events=rows)
        except (OSError, Problem, ValueError, OverflowError):
            # A damaged sidecar must not prevent video playback or the other format.
            continue
    return track
