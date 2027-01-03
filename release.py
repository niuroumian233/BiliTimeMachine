"""Manual update check for the local app, independent of Bilibili sessions."""

import re
from urllib.parse import urljoin

import httpx

from bili import Problem

VERSION = "1.2.1"
PROJECT = "https://github.com/niuroumian233/BiliTimeMachine"
RELEASES = PROJECT + "/releases"


def check_release():
    if not RELEASES:
        raise Problem("当前版本尚未关联发布仓库，暂时无法检查更新。")
    # GitHub's stable release permalink redirects to the tag. Do not follow it,
    # use account credentials, or send local settings and library information.
    try:
        response = httpx.get(
            RELEASES + "/latest",
            headers={"User-Agent": "BiliTimeMachine"},
            follow_redirects=False,
            timeout=8,
        )
    except httpx.HTTPError as exc:
        raise Problem("无法连接 GitHub，请检查网络后重试") from exc
    if response.status_code in (403, 429):
        raise Problem("GitHub 暂时限制了请求，请稍后再试")
    if not response.has_redirect_location:
        raise Problem("无法读取 GitHub 发布信息，请稍后重试")
    target = urljoin(RELEASES + "/latest", response.headers.get("location", ""))
    if target.rstrip("/") == RELEASES:
        return {"latest": None, "available": False}
    match = re.fullmatch(
        re.escape(RELEASES) + r"/tag/v?([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9})", target
    )
    if not match:
        raise Problem("未识别到正式版本号，请到 GitHub 查看发布记录")
    latest = match[1]
    return {
        "latest": latest,
        "available": tuple(map(int, latest.split("."))) > tuple(map(int, VERSION.split("."))),
    }
