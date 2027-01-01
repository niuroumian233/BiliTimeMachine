"""Bilibili Web client. Cookies are only sent to Bilibili's API, never to media hosts."""

import hashlib
import json
import re
import time
from urllib.parse import urlencode, urlsplit

import httpx
import segno

from replies import comment_row

API = "https://api.bilibili.com/x/"
PASSPORT = "https://passport.bilibili.com/x/passport-login/web/qrcode/"
HEADERS = {
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36",
}
QUALITIES = {
    127: "8K",
    126: "杜比视界",
    125: "HDR",
    120: "4K",
    116: "1080P 60帧",
    112: "1080P+",
    80: "1080P",
    74: "720P 60帧",
    64: "720P",
    32: "480P",
    16: "360P",
    6: "240P",
}
CODECS = {7: "AVC", 12: "HEVC", 13: "AV1"}
BV = re.compile(r"BV[a-zA-Z0-9]{10}")


class Problem(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def reason(error):
    # Only display errors we create. Network exceptions may contain signed URLs.
    if isinstance(error, Problem):
        return str(error)
    if isinstance(error, httpx.HTTPStatusError):
        return f"服务器返回 HTTP {error.response.status_code}"
    if isinstance(error, httpx.HTTPError):
        return "网络请求失败，请检查连接后重试"
    if isinstance(error, OSError):
        return f"本地文件操作失败（{error.strerror or '检查磁盘空间和权限'}）"
    return f"未能处理返回数据（{type(error).__name__}）"


def decode(response):
    response.raise_for_status()
    obj = response.json()
    code = obj["code"]
    if code == -101:
        raise Problem("登录已失效，请重新扫码", code)
    if code in (-352, -412):
        raise Problem(f"B 站暂时限制请求（{code}），请稍后再试", code)
    if code != 0:
        raise Problem(f"B 站返回 {code} · {str(obj.get('message', ''))[:90]}", code)
    return obj.get("data") or {}


def new_qr():
    data = decode(httpx.get(PASSPORT + "generate", headers=HEADERS, timeout=12))
    if urlsplit(data["url"]).hostname not in (
        "passport.bilibili.com",
        "account.bilibili.com",
    ) or not data["url"].startswith("https://"):
        raise Problem("登录地址无效，请刷新二维码")
    return data["qrcode_key"], segno.make_qr(data["url"]).png_data_uri(scale=6)


def poll_qr(key):
    res = httpx.get(PASSPORT + "poll", params={"qrcode_key": key}, headers=HEADERS, timeout=12)
    data = decode(res)
    if data["code"] == 0:
        jar = {
            c.name: c.value
            for c in res.cookies.jar
            if c.name
            in (
                "SESSDATA",
                "DedeUserID",
                "DedeUserID__ckMd5",
                "bili_jct",
                "sid",
                "buvid3",
                "buvid4",
            )
        }
        if not jar.get("SESSDATA"):
            raise Problem("未收到登录凭据，请重新扫码")
        return "ok", jar
    return {86101: "waiting", 86090: "confirm", 86038: "expired"}.get(data["code"], "expired"), None


def wbi_params(params, images):
    # Standard Web API WBI query format used by the Bilibili web client.
    order = (
        46,
        47,
        18,
        2,
        53,
        8,
        23,
        32,
        15,
        50,
        10,
        31,
        58,
        3,
        45,
        35,
        27,
        43,
        5,
        49,
        33,
        9,
        42,
        19,
        29,
        28,
        14,
        39,
        12,
        38,
        41,
        13,
    )
    names = "".join(images[k].split("/")[-1].split(".")[0] for k in ("img_url", "sub_url"))
    mix = "".join(names[i] for i in order)
    fields = {k: re.sub(r"[!'()*]", "", str(v)) for k, v in params.items()}
    fields["wts"] = int(time.time())
    query = urlencode(sorted(fields.items()))
    fields["w_rid"] = hashlib.md5((query + mix).encode()).hexdigest()
    return fields


def codec(stream):
    label = str(stream.get("codecs", "")).lower()
    for prefix, name in (
        ("av01", "AV1"),
        ("hev", "HEVC"),
        ("hvc", "HEVC"),
        ("avc", "AVC"),
    ):
        if label.startswith(prefix):
            return name
    return CODECS.get(stream.get("codecid"), "其他")


def choose(dash, config):
    videos = dash.get("video") or []
    if not videos:
        raise Problem("没有可用的视频流，可能已失效或账号权限不足")

    def rank(v):
        q = QUALITIES.get(v["id"])
        c = codec(v)
        qs, cs = config["quality"], config["codec"]
        return (
            qs.index(q) if q in qs else len(qs),
            cs.index(c) if c in cs else len(cs),
            -int(v.get("bandwidth", 0)),
        )

    return min(videos, key=rank), max(
        dash.get("audio") or [], key=lambda a: a["bandwidth"], default=None
    )


class Bili:
    def __init__(self, cookies):
        self.client = httpx.Client(headers=HEADERS, cookies=cookies, timeout=18)
        self.images = None
        self.uid = None

    def close(self):
        self.client.close()

    def get(self, path, signed=False, **params):
        if signed:
            params = wbi_params(params, self.images)
        return decode(self.client.get(API + path, params=params))

    def account(self):
        info = self.get("web-interface/nav")
        if not info.get("isLogin"):
            raise Problem("登录已失效，请重新扫码", -101)
        self.images = info["wbi_img"]
        self.uid = int(info["mid"])
        return {"uid": int(info["mid"]), "name": info["uname"]}

    def folders(self, uid):
        data = self.get(
            "v3/fav/folder/created/list-all",
            up_mid=uid,
            type=2,
            web_location="333.1387",
        )
        return [
            {"id": int(i["id"]), "name": i["title"], "count": i.get("media_count", 0)}
            for i in data.get("list") or []
        ]

    def memberships(self, aid):
        data = self.get(
            "v3/fav/folder/created/list-all",
            up_mid=self.uid,
            rid=aid,
            type=2,
            web_location="333.1387",
        )
        items = data.get("list")
        if (
            not isinstance(items, list)
            or not items
            or int(data.get("count", len(items))) != len(items)
        ):
            raise Problem("收藏夹列表不完整")
        if not all(i.get("fav_state") in (0, 1) and i.get("id") and i.get("title") for i in items):
            raise Problem("收藏夹关联状态不完整")
        return {int(i["id"]): i["title"] for i in items if i["fav_state"]}

    def favorites(self, fid, report):
        videos, seen = {}, set()
        page = 1
        while True:
            report(f"读取收藏夹 · 第 {page} 页")
            data = self.get(
                "v3/fav/resource/list",
                media_id=fid,
                pn=page,
                ps=20,
                order="mtime",
                type=0,
                tid=0,
                platform="web",
                web_location="333.1387",
            )
            items = data.get("medias") or []
            if (
                "info" not in data
                or "has_more" not in data
                or (
                    not items
                    and (data.get("has_more") or (page == 1 and data["info"].get("media_count")))
                )
            ):
                raise Problem("收藏夹分页不完整，本次未更新扫描记录")
            token = tuple((i["id"], i["type"]) for i in items)
            if token in seen:
                raise Problem("收藏夹返回重复页，本次未更新扫描记录")
            seen.add(token)
            for item in items:
                bv = item.get("bvid") or item.get("bv_id") or ""
                if item["type"] == 2 and BV.fullmatch(bv):
                    videos.setdefault(bv, (int(item.get("fav_time") or 0), item.get("title") or bv))
            if not data.get("has_more"):
                return videos
            page += 1
            time.sleep(0.6)

    def uploads(self, mid, since, report):
        videos = {}
        page, name = 1, ""
        while True:
            report(f"读取 UP 主 {mid} 投稿 · 第 {page} 页")
            data = self.get(
                "space/wbi/arc/search",
                signed=True,
                mid=mid,
                order="pubdate",
                tid=0,
                keyword="",
                pn=page,
                ps=30,
                platform="web",
                web_location="333.1387",
            )
            items = (data.get("list") or {}).get("vlist")
            total = (data.get("page") or {}).get("count")
            if (
                data.get("is_risk")
                or not isinstance(items, list)
                or total is None
                or (not items and total)
            ):
                raise Problem("投稿列表不完整，本次未更新扫描记录")
            before = len(videos)
            for item in items:
                bv = item.get("bvid") or ""
                if not BV.fullmatch(bv) or not item.get("created"):
                    raise Problem("投稿信息不完整")
                videos[bv] = (int(item["created"]), item.get("title") or bv)
                name = name or item.get("author", "")
            if items and len(videos) == before:
                raise Problem("投稿列表重复，已停止分页")
            if (
                since is None
                or page * 30 >= int(total)
                or (items and int(items[-1]["created"]) < since)
            ):
                return videos, name
            page += 1
            time.sleep(0.6)

    def view(self, bv):
        item = self.get("web-interface/view", bvid=bv)
        if item.get("bvid") != bv or not item.get("pages"):
            raise Problem("视频失效或没有可用分 P")
        return item

    def detail(self, bv):
        return self.get("web-interface/view/detail", bvid=bv)

    def streams(self, item, page, config):
        data = self.get(
            "player/wbi/playurl",
            signed=True,
            bvid=item["bvid"],
            cid=page["cid"],
            qn=127,
            fnver=0,
            fnval=4048,
            fourk=1,
            web_location=1315873,
        )
        if data.get("is_preview") or data.get("is_drm"):
            raise Problem("仅提供试看或受保护的视频，未缓存")
        return choose(data.get("dash") or {}, config)

    def danmaku(self, cid):
        response = self.client.get(API + "v1/dm/list.so", params={"oid": int(cid)})
        response.raise_for_status()
        # httpx decodes the HTTP deflate layer. Keep the XML bytes unchanged.
        if response.content.lstrip().startswith(b"{"):
            decode(response)
            raise Problem("弹幕接口未返回 XML")
        return response.content

    def comments(self, aid, limit, report, expected):
        rows, seen, offset = [], set(), ""

        def append(r, parent=0):
            key = int(r["rpid"])
            if key in seen or (limit and len(rows) >= limit):
                return
            seen.add(key)
            rows.append(comment_row(r, parent))

        try:
            while True:
                report(f"保存评论 · 已获取 {len(rows)} 条")
                data = self.get(
                    "v2/reply/wbi/main",
                    signed=True,
                    oid=aid,
                    type=1,
                    mode=2,
                    pagination_str=json.dumps({"offset": offset}, separators=(",", ":")),
                    web_location=1315875,
                )
                cursor = data["cursor"]
                top = (data.get("upper") or {}).get("top")
                roots = ([top] if top else []) + (data.get("replies") or [])
                before = len(rows)
                for root in roots:
                    if int(root["rpid"]) in seen:
                        continue
                    append(root)
                    if limit and len(rows) >= limit:
                        return rows, "已达到设置的评论上限"
                    children = root.get("replies") or []
                    total = int(root.get("rcount") or 0)
                    if total <= len(children):
                        for child in children:
                            append(child, root["rpid"])
                    else:
                        for page in range(1, (total + 19) // 20 + 1):
                            report(f"保存楼中楼 · 已获取 {len(rows)} 条")
                            time.sleep(0.6)
                            sub = self.get(
                                "v2/reply/reply",
                                type=1,
                                oid=aid,
                                root=root["rpid"],
                                pn=page,
                                ps=20,
                            )
                            for child in sub.get("replies") or []:
                                append(child, root["rpid"])
                            if limit and len(rows) >= limit:
                                break
                            subpage = sub.get("page") or {}
                            if page * (subpage.get("size") or 20) >= subpage.get("count", total):
                                break
                            if not sub.get("replies"):
                                raise Problem("楼中楼分页未返回内容")
                    if limit and len(rows) >= limit:
                        return rows, "已达到设置的评论上限"
                if not rows and expected:
                    raise Problem("未返回可见评论，评论区可能已关闭或暂不可用")
                if cursor.get("is_end"):
                    break
                nxt = (cursor.get("pagination_reply") or {}).get("next_offset")
                if not nxt or nxt == offset or len(rows) == before:
                    raise Problem("评论分页中断")
                offset = nxt
                time.sleep(0.7)
            return rows, "已保存接口返回的可见评论"
        except Problem as ex:
            if ex.code in (12002, 12009):
                return rows, "评论区已关闭或不可见"
            raise Partial(rows, reason(ex)) from ex
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as ex:
            raise Partial(rows, reason(ex)) from ex


class Partial(Problem):
    def __init__(self, rows, message):
        super().__init__(message)
        self.rows = rows
