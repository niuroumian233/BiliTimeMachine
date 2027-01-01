"""Structured comment metadata and local-only rendering of embedded images."""

import re
from html import escape
from urllib.parse import urlsplit

ASSET = re.compile(r"assets/[a-f0-9]{64}\.(?:jpg|gif|webp|png|avif)")
MENTION = re.compile(r"@([^\s@，。！？、：；,!:;?（）()【】\[\]<>]+)")


def uid_of(value):
    return str(value) if re.fullmatch(r"[1-9][0-9]{0,18}", str(value)) else ""


def mentions(content):
    targets = {}
    mappings = content.get("at_name_to_mid")
    for name, uid in (mappings if isinstance(mappings, dict) else {}).items():
        if name and uid_of(uid):
            targets[name.lstrip("@")] = uid_of(uid)
    for member in content.get("members") or []:
        if isinstance(member, dict) and member.get("uname") and uid_of(member.get("mid")):
            targets[member["uname"]] = uid_of(member["mid"])
    text = content.get("message") or ""
    result = []
    for match in MENTION.finditer(text):
        name = match[1]
        if name not in targets:
            name = next(
                (
                    key
                    for key in sorted(targets, key=len, reverse=True)
                    if name.startswith(key) and key and re.match(r"[^\w-]", name[len(key) :])
                ),
                name,
            )
        uid = targets.get(name)
        result.append({"start": match.start(), "name": name, "uid": uid, "resolved": bool(uid)})
    return result


# Parse links before times so timestamps inside a URL are never clickable separately.
VIDEO_REF = re.compile(
    r"(?<![a-zA-Z0-9_])(?:[Bb][Vv][a-zA-Z0-9]{10}|[Aa][Vv][0-9]{1,19})(?![a-zA-Z0-9_])"
)
WEB_URL = re.compile(
    r"(?<![a-zA-Z0-9_./:@-])(?:https?://|//(?=(?:www\.|m\.)?bilibili\.com/|b23\.tv/)|"
    r"(?:www\.|m\.)?bilibili\.com/|b23\.tv/)[a-zA-Z0-9%_./+!~:?&#@=,;()*$\[\]-]+",
    re.IGNORECASE,
)
TIME_REF = re.compile(
    r"(?<![0-9])(?<![0-9][:：])(?:([0-9]{1,3})[:：])?([0-9]{1,3})[:：]([0-5][0-9])(?![0-9]|[:：][0-9])"
)


def web_link(value):
    if (
        not isinstance(value, str)
        or not value
        or any(c.isspace() or c in '\\<>"' or ord(c) < 32 for c in value)
    ):
        return ""
    if VIDEO_REF.fullmatch(value):
        code = ("BV" if value[:2].lower() == "bv" else "av") + value[2:]
        return "https://www.bilibili.com/video/" + code + "/"
    native = re.fullmatch(r"bilibili://video/([0-9]{1,19}|BV[A-Za-z0-9]{10})(\?[^#]*)?", value)
    if native:
        return web_link(("av" if native[1].isdigit() else "") + native[1]) + (native[2] or "")
    if value.startswith("//"):
        value = "https:" + value
    elif re.match(r"^(?:(?:www\.|m\.)?bilibili\.com/|b23\.tv/)", value, re.IGNORECASE):
        value = "https://" + value
    try:
        url = urlsplit(value)
        if (
            url.scheme in ("https", "http")
            and url.hostname
            and url.username is None
            and url.port in (None, 80, 443)
        ):
            return value
    except ValueError:
        pass
    return ""


def comment_links(content):
    """Keep only the label, destination and source span. Do not store tracking callbacks."""
    jumps = content.get("jump_url") or {}
    result = []
    for token, data in jumps.items() if isinstance(jumps, dict) else ():
        if not isinstance(token, str) or not token or not isinstance(data, dict):
            continue
        if isinstance(data.get("extra"), dict) and data["extra"].get("is_word_search"):
            continue
        url = next(
            (
                url
                for url in map(
                    web_link,
                    (
                        data.get("pc_url"),
                        data.get("url"),
                        token,
                        data.get("jump_url"),
                        data.get("appUrlSchema"),
                    ),
                )
                if url
            ),
            "",
        )
        if not url:
            continue
        title = data.get("title")
        result.append(
            {"token": token, "url": url, "title": title if isinstance(title, str) else ""}
        )
    return result


def link_tokens(row):
    text = row["text"]

    def anchor(url, title):
        return (
            f'<a class="video-link" href="{escape(url)}" title="{escape(url)}" '
            f'target="_blank" rel="noopener noreferrer">{escape(title)}</a>'
        )

    occupied = []
    for link in row.get("links") or []:
        if not isinstance(link, dict):
            continue
        token = link.get("token")
        url = web_link(link.get("url"))
        if not url or not isinstance(token, str) or not token:
            continue
        for m in re.finditer(re.escape(token), text):
            occupied.append(m.span())
            yield m.start(), len(token), anchor(url, str(link.get("title") or token))
    for pattern in (WEB_URL, VIDEO_REF, TIME_REF):
        for m in pattern.finditer(text):
            if any(start <= m.start() < end for start, end in occupied):
                continue
            if pattern is TIME_REF:
                hours, minutes, seconds = m.groups()
                if hours is not None and int(minutes) > 59:
                    continue
                value = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
                yield (
                    m.start(),
                    len(m[0]),
                    (
                        f'<button type="button" class="time-link" data-seconds="{value}" '
                        f'title="跳转到 {m[0]}">{m[0]}</button>'
                    ),
                )
                continue
            token = m[0].rstrip(".,;!?)】]")
            url = web_link(token)
            if url:
                occupied.append(m.span())
                yield m.start(), len(token), anchor(url, token)


def comment_row(r, parent):
    member = r.get("member") or {}
    content = r["content"]
    vip = member.get("vip") or {}
    status = vip.get("vipStatus", vip.get("vip_status"))
    fans = member.get("fansdetail") or member.get("fans_detail") or r.get("fans_detail") or {}
    pendant = member.get("pendant") or {}
    emote = content.get("emote") or {}
    emotes = {
        key: obj["url"]
        for key, obj in (emote if isinstance(emote, dict) else {}).items()
        if key and isinstance(obj, dict) and obj.get("url")
    }
    pictures = [p["img_src"] for p in content.get("pictures") or [] if p.get("img_src")]
    return {
        "id": int(r["rpid"]),
        "parent": parent,
        "name": member.get("uname") or "匿名用户",
        "uid": r.get("mid") or member.get("mid") or 0,
        "text": content.get("message") or "",
        "likes": r.get("like", 0),
        "time": r["ctime"],
        "mentions": mentions(content),
        "links": comment_links(content),
        "medal": {
            "name": fans.get("medal_name") or fans.get("medalName"),
            "level": fans.get("level", 0),
        }
        if fans
        else None,
        "vip": str(status) == "1" if status is not None else None,
        "avatar": member.get("avatar") or "",
        "pendant": pendant.get("image_enhance") or pendant.get("image") or "",
        "emotes": emotes,
        "pictures": pictures,
    }


def image_urls(row):
    return filter(
        None,
        [
            row.get("avatar"),
            row.get("pendant"),
            *(row.get("emotes") or {}).values(),
            *row.get("pictures", []),
        ],
    )


def profile(uid, text, css):
    if not uid_of(uid):
        return text
    return f'<a class="{css}" href="https://space.bilibili.com/{uid}" target="_blank" rel="noopener noreferrer">{text}</a>'


def comment_key(row):
    # Older, imported snapshots may lack a platform reply ID.
    if row.get("id"):
        return str(row["id"])
    return (str(row["parent"]), str(row["uid"]), row["time"], row["text"])


def _content(row):
    return row["text"], tuple(row.get("pictures") or ())


def _updated_comment(old, fresh):
    row = dict(fresh)
    row.pop("retained_since", None)
    if not old:
        return row
    # Save previous content if a response replaces an existing ID with a placeholder
    # or an edited reply. Likes and profile changes alone never create a version.
    versions = list(old.get("previous_versions", []))
    if _content(old) != _content(row):
        versions.append(
            {k: v for k, v in old.items() if k not in ("previous_versions", "retained_since")}
        )
    versions = [v for v in versions if _content(v) != _content(row)]
    if versions:
        row["previous_versions"] = versions
    if not row.get("links") and old.get("links") and old["text"] == row["text"]:
        row["links"] = old["links"]
    if old.get("assets"):
        assets = {**old["assets"], **row.get("assets", {})}
        row["assets"] = {url: assets[url] for url in image_urls(row) if url in assets}
    return row


def merge_comments(previous, incoming, when):
    """Keep every known reply ID and keep child replies with the correct thread."""
    older = {comment_key(row): row for row in previous}
    live = {comment_key(row): row for row in incoming}
    merged = [_updated_comment(older.pop(key, None), row) for key, row in live.items()]
    for row in older.values():
        merged.append(dict(row, retained_since=row.get("retained_since") or when))
    roots, children = [], {}
    for row in merged:
        if row["parent"] and str(row["parent"]) != "0":
            children.setdefault(str(row["parent"]), []).append(row)
        else:
            roots.append(row)
    result = []
    for root in roots:
        result.append(root)
        result.extend(children.pop(comment_key(root), []))
    # A partial legacy snapshot can contain replies without a top-level row.
    for replies in children.values():
        result.extend(replies)
    return result


def render_comment(row, date, *, version=False):
    def e(value):
        return escape(str(value))

    def local(url):
        path = row.get("assets", {}).get(url, "")
        return path if ASSET.fullmatch(path) else ""

    def image(path, css, alt=""):
        return f'<img loading="lazy" class="{css}" src="{path}" alt="{e(alt)}">' if path else ""

    text = row["text"]
    tokens = list(link_tokens(row))
    for mention in row.get("mentions", []):
        pos = mention["start"]
        token = "@" + mention["name"]
        if mention["resolved"] and pos >= 0 and text.startswith(token, pos):
            tokens.append((pos, len(token), profile(mention["uid"], e(token), "mention")))
    for key, url in row.get("emotes", {}).items():
        path = local(url)
        if path and key:
            tokens.extend(
                (match.start(), len(key), image(path, "emote", key))
                for match in re.finditer(re.escape(key), text)
            )
    pieces = []
    last = 0
    for pos, length, html in sorted(tokens, key=lambda token: (token[0], -token[1])):
        if pos >= last:
            pieces.extend([e(text[last:pos]), html])
            last = pos + length
    pieces.append(e(text[last:]))
    photos = []
    for url in row.get("pictures", []):
        path = local(url)
        if path:
            photos.append(
                f'<a target="_blank" rel="noopener" href="{path}">'
                + image(path, "photo", "评论配图")
                + "</a>"
            )
        else:
            photos.append("<small>配图未缓存</small>")
    avatar = image(local(row.get("avatar")), "face")
    portrait = (
        '<span class="portrait">' + avatar + image(local(row.get("pendant")), "pendant") + "</span>"
        if avatar
        else ""
    )
    name = profile(row["uid"], "<b>" + e(row["name"]) + "</b>", "person")
    vip = '<span class="vip">大会员</span>' if row.get("vip") else ""
    medal = row.get("medal") or {}
    badge = (
        f'<span class="medal">{e(medal["name"])} · {e(medal.get("level", ""))}</span>'
        if medal.get("name")
        else ""
    )
    retained = (
        '<span class="retained" title="可能已删除、被隐藏，或超出本次抓取范围">历史留存 · 本次未获取</span>'
        if row.get("retained_since")
        else ""
    )
    history = ""
    if not version and row.get("previous_versions"):
        older = "".join(
            render_comment(r, date, version=True) for r in reversed(row["previous_versions"])
        )
        history = f'<details class="versions"><summary>查看原有内容</summary>{older}</details>'
    sub = ' class="sub"' if row["parent"] else ""
    return (
        f'<article{sub}><div class="entry">{portrait}{name}{vip}{badge}{retained}<small>UID {e(row["uid"])}</small></div>'
        f"<p>{''.join(pieces)}</p>"
        + ('<div class="photos">' + "".join(photos) + "</div>" if photos else "")
        + f'<div class="entry"><small>{date}</small><small><svg><use href="#i-heart"/></svg>{e(row["likes"])} 赞</small></div>{history}</article>'
    )
