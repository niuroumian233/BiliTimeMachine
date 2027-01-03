import base64
import hashlib
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import imageio_ffmpeg

from app import HOST, Handler, ThreadingHTTPServer
from archive import connect, init_library, save_cover, save_danmaku
from bili import Bili, Partial, Problem, choose
from danmaku import parse, playback_track, render_ass, requested
from monitor import DEFAULT, Monitor, plan, validate

BV = "BV1a23456789"
OLD = "BV2a23456789"
XML = '<i><chatid>20</chatid><d p="1.25,1,25,16711680,0,0,a,1">早上好 &amp; Hi</d></i>'.encode()


class LocalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.m = Monitor(self.path / "media", self.path / "state")

    def serve(self):
        server = ThreadingHTTPServer((HOST, 0), Handler)
        server.monitor = self.m
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://{HOST}:{server.server_port}"

    def test_account_bound_queue_and_backfill(self):
        def scan(items, history=False, uid=1, fid=5):
            return [j[0] for j in plan(self.m.state, self.m.library, uid, fid, items, history)[1]]

        items = {OLD: (123, "旧")}
        self.assertEqual(scan(items), [])
        items[BV] = (456, "新")
        self.assertEqual(scan(items), [BV])
        self.assertEqual(scan(items), [BV])
        self.assertEqual(scan(items, uid=2), [])
        self.assertEqual(scan(items, fid=6), [])
        self.assertEqual(scan(items, True), [BV, OLD])

    def test_qr_session_restart_and_logout(self):
        with (
            patch("monitor.Keyring") as ring,
            patch("monitor.Bili") as api,
            patch("monitor.poll_qr") as poll,
        ):
            jar = {"SESSDATA": "fake_for_test_only"}
            poll.return_value = ("ok", jar)
            api.return_value.account.return_value = {"uid": 33, "name": "测试"}
            ring.return_value.get_password.return_value = json.dumps(jar)
            self.m.key = "a"
            self.m.action("poll", {})
            self.m.action("save", dict(DEFAULT, enabled=True, folder="示例"))
            m2 = Monitor(self.m.root, self.m.state.parent)
            self.assertEqual(m2.jar, jar)
            self.assertTrue(m2.cfg["enabled"])
            self.assertNotIn("fake_for_test_only", json.dumps(m2.snapshot()))
            self.assertNotIn(b"fake_for_test_only", m2.state.read_bytes())
            m2.action("logout", {})
            ring.return_value.delete_password.assert_called_once()
            self.assertIsNone(m2.user)
            self.assertFalse(m2.cfg["enabled"])

    def test_schedule_never_overlaps_and_pauses_on_expiry(self):
        m = self.m
        m.user = {"uid": 1, "name": "测试"}
        m.jar = {}
        with (
            patch("monitor.time.time", return_value=1000),
            patch("monitor.threading.Thread") as thread,
            patch("monitor.Bili") as client,
        ):
            m.action("save", dict(DEFAULT, folder="目录", enabled=True, interval=17))
            m.tick()
            self.assertTrue(m.busy)
            m.tick()
            self.assertEqual(thread.call_count, 1)
            client.return_value.account.return_value = m.user
            client.return_value.folders.return_value = [{"id": 2, "name": "目录"}]
            client.return_value.favorites.return_value = {}
            m.run()
            self.assertEqual(m.due, 1000 + 17 * 60)
            m.tick()
            self.assertEqual(thread.call_count, 1)
            m.due = 999
            m.tick()
            self.assertEqual(thread.call_count, 2)
            client.return_value.account.side_effect = Problem("登录过期", -101)
            m.run()
            self.assertFalse(m.cfg["enabled"])
            self.assertIsNone(m.user)
            self.assertEqual(m.due, 0)

    def test_quality_reset_uses_factory_order_after_restart(self):
        custom = dict(DEFAULT, quality=DEFAULT["quality"][::-1], codec=DEFAULT["codec"][::-1])
        self.m.action("save", custom)
        restored = Monitor(self.m.root, self.m.state.parent)
        state = restored.snapshot()
        self.assertEqual(state["cfg"], custom)
        self.assertEqual(state["default_quality"], DEFAULT["quality"])
        restored.action("save", dict(state["cfg"], quality=state["default_quality"]))
        self.assertEqual(restored.cfg, dict(custom, quality=DEFAULT["quality"]))

    def test_default_codec_fallback(self):
        self.assertEqual(self.m.cfg["codec"], ["AV1", "HEVC", "AVC"])
        streams = [{"id": 80, "codecid": code} for code in (7, 12, 13)]
        for expected in (13, 12, 7):
            video, _ = choose({"video": streams}, self.m.cfg)
            self.assertEqual(video["codecid"], expected)
            streams.pop()

    def test_rank(self):
        streams = {
            "video": [
                {"id": 80, "codecid": 7},
                {"id": 120, "codecid": 12},
                {"id": 80, "codecid": 13},
            ]
        }
        self.assertEqual(choose(streams, DEFAULT)[0]["codecid"], 12)
        cfg = dict(DEFAULT, quality=["1080P", "4K"], codec=["AV1", "AVC"])
        self.assertEqual(choose(streams, cfg)[0]["codecid"], 13)
        for mistake in (
            {"interval": 0},
            {"interval": True},
            {"quality": ["1080P"]},
            {"enabled": True},
        ):
            with self.assertRaises(Problem):
                validate(dict(DEFAULT, **mistake))

    @patch("bili.time.sleep")
    def test_paging(self, sleep):
        api = Bili({})
        self.addCleanup(api.close)
        part = {
            "info": {"media_count": 2},
            "medias": [{"id": 1, "type": 2, "bvid": OLD}],
            "has_more": True,
        }
        api.get = Mock(
            side_effect=[
                part,
                dict(part, medias=[{"id": 2, "type": 2, "bvid": BV}], has_more=False),
            ]
        )
        self.assertEqual(list(api.favorites(456, Mock())), [OLD, BV])
        api.get = Mock(side_effect=[part, part])
        with self.assertRaises(Problem):
            api.favorites(456, Mock())

        def reply(i):
            return {
                "rpid": i,
                "mid": 1,
                "member": {"uname": "A"},
                "content": {"message": "内容"},
                "ctime": 10,
            }

        api.get = Mock(
            side_effect=[
                {
                    "cursor": {"is_end": False, "pagination_reply": {"next_offset": "abc"}},
                    "replies": [dict(reply(1), rcount=1)],
                },
                {"replies": [reply(2)]},
                {"cursor": {"is_end": True}, "replies": [reply(1), reply(3)]},
            ]
        )
        rows, _msg = api.comments(1, 0, Mock(), 3)
        self.assertEqual([r["parent"] for r in rows], [0, 1, 0])
        self.assertEqual(json.loads(api.get.call_args.kwargs["pagination_str"])["offset"], "abc")

    @patch("app.RELEASES", "https://github.com/example/project/releases")
    @patch("app.check_release", return_value={"available": True, "latest": "2.0.0"})
    def test_manual_release_check(self, check):
        url = self.serve()
        with httpx.Client(base_url=url, trust_env=False) as c:
            state = c.get("/api/state").json()
            self.assertRegex(state["version"], r"^\d+\.\d+\.\d+$")
            self.assertEqual(state["project"], "https://github.com/niuroumian233/BiliTimeMachine")
            self.assertEqual(state["releases"], "https://github.com/example/project/releases")
            self.assertEqual(c.post("/api/check-release", json={}).status_code, 400)
            check.assert_not_called()
            headers = {"Origin": url, "X-Shicang": "1"}
            result = c.post("/api/check-release", json={}, headers=headers)
            self.assertEqual(result.json(), check.return_value)
            check.assert_called_once_with()

    def test_post_guard_and_db_export(self):
        url = self.serve()
        with httpx.Client(base_url=url, trust_env=False) as c:
            self.assertEqual(c.post("/api/save", json=DEFAULT).status_code, 400)
            self.assertEqual(c.get("/api/state", headers={"Host": "example.org"}).status_code, 400)
            saved = c.post(
                "/api/save",
                json=dict(DEFAULT, interval=9),
                headers={"Origin": url, "X-Shicang": "1"},
            )
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(c.get("/api/state").json()["cfg"]["interval"], 9)
            out = self.path / "export.db"
            out.write_bytes(c.get("/archive.sqlite3").content)
            with connect(out) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(
                    [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")],
                    ["videos", "video_folders"],
                )

    def test_danmaku_configuration_upgrade(self):
        self.assertEqual(requested(self.m.cfg), ("xml", "ass"))
        old = {k: v for k, v in DEFAULT.items() if not k.startswith("danmaku_")}
        with connect(self.m.state) as db:
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES (1,?)",
                (json.dumps({"cfg": dict(old, interval=12)}),),
            )
        upgraded = Monitor(self.m.root, self.m.state.parent)
        self.assertEqual(upgraded.cfg["interval"], 12)
        self.assertEqual(requested(upgraded.cfg), ("xml", "ass"))
        upgraded.action("save", dict(upgraded.cfg, danmaku_xml=False))
        self.assertEqual(requested(Monitor(self.m.root, self.m.state.parent).cfg), ("ass",))
        upgraded.action("save", dict(upgraded.cfg, danmaku_ass=False))
        self.assertEqual(requested(Monitor(self.m.root, self.m.state.parent).cfg), ())
        with self.assertRaises(Problem):
            validate(dict(DEFAULT, danmaku_ass="false"))

    def test_independent_sidecars(self):
        for xml in (False, True):
            for ass in (False, True):
                with self.subTest(xml=xml, ass=ass):
                    folder = self.path / f"{xml}-{ass}"
                    folder.mkdir()
                    api = Mock()
                    api.danmaku.return_value = XML
                    parts = [{"cid": 20}]
                    formats = requested(dict(DEFAULT, danmaku_xml=xml, danmaku_ass=ass))
                    self.assertFalse(save_danmaku(api, folder, parts, formats, Mock()))
                    self.assertEqual(api.danmaku.call_count, int(xml or ass))
                    self.assertEqual((folder / "P001-20.xml").exists(), xml)
                    self.assertEqual((folder / "P001-20.ass").exists(), ass)
                    if xml:
                        self.assertEqual((folder / "P001-20.xml").read_bytes(), XML)
                        save_danmaku(api, folder, parts, ("xml", "ass"), Mock())
                        api.danmaku.assert_called_once_with(20)
                    if ass:
                        text = (folder / "P001-20.ass").read_text(encoding="utf-8-sig")
                        self.assertIn("0:00:01.25", text)
                        self.assertIn(r"\1c&H0000FF&", text)
                        self.assertIn("早上好 & Hi", text)

    def test_ass_modes_and_untrusted_input(self):
        data = r"""<i>
          <d p="2.5,4,25,0">底部</d><d p="2.5,5,25,255">顶部</d>
          <d p="0,6,25,255">{\pos(0,0)}\N测试</d>
          <d p="nan,1,25,255">无效</d><d p="0,7,25,255">特殊</d>
        </i>""".encode()
        ass = render_ass(parse(data, 20), 720, 1280)
        self.assertIn("PlayResY: 1920", ass)
        self.assertEqual(ass.count("Dialogue: "), 3)
        self.assertIn(r"\move(-", ass)
        # The reverse-scrolling message already occupies the first track.
        self.assertIn(r"\pos(540,72)", ass)
        self.assertIn(r"\pos(540,1788)", ass)
        self.assertNotIn(r"\pos(0,0)", ass)
        self.assertNotIn(r"\N", ass)
        self.assertNotIn("特殊", ass)
        for raw in (b"<html/>", b"<!DOCTYPE i><i/>", b"<i>", b"<i><chatid>21</chatid></i>"):
            with self.assertRaises(Problem):
                parse(raw, 20)

    def test_migrate_old_media_locations(self):
        path = self.m.library
        with connect(path) as db:
            db.execute("DROP VIEW 缓存记录")
            db.execute("ALTER TABLE videos DROP COLUMN storage_root")
            db.execute("ALTER TABLE videos DROP COLUMN cover_path")
            db.execute("CREATE VIEW 缓存记录 AS SELECT bvid AS BV号 FROM videos")
            db.execute(
                """INSERT INTO videos(bvid,aid,title,uploader_uid,uploader_name,published_at,
                   uploaded_at,cached_at,favorite_folder,comments_pending)
                   VALUES(?,100,'标题',1,'作者','t','t','t','收藏',0)""",
                (OLD,),
            )
        init_library(path)
        init_library(path)
        with connect(path) as db:
            row = db.execute("SELECT BV号,缓存目录,封面路径 FROM 缓存记录").fetchone()
            self.assertEqual(tuple(row), (OLD, str(path.parent), None))

    def test_cover_rejects_invalid_content_and_untrusted_hosts(self):
        with patch("archive.httpx.stream") as get:
            with self.assertRaises(Problem):
                save_cover(self.path, "https://invalid.example/cover.jpg")
            get.assert_not_called()
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_bytes.return_value = [b"<html>invalid</html>"]
            with self.assertRaises(Problem):
                save_cover(self.path, "//i0.hdslb.com/cover.jpg")
            self.assertFalse((self.path / "cover.jpg").exists())
            self.assertFalse((self.path / "cover.jpg.tmp").exists())

    def test_danmaku_playback_sources(self):
        part = {"file": "P001-20.mp4", "cid": 20}
        xml = self.path / "P001-20.xml"
        ass = xml.with_suffix(".ass")
        self.assertEqual(playback_track(self.path, part)["events"], [])
        nodes = parse(XML, 20)
        for mode in (4, 5, 6, 7):
            nodes.extend(parse(XML.replace(b",1,25,", f",{mode},25,".encode()), 20))
        ass.write_text(render_ass(nodes), encoding="utf-8")
        xml.write_bytes(XML)
        track = playback_track(self.path, part)
        self.assertEqual(track["format"], "XML")
        self.assertEqual(track["events"], [(125, 1, 45, "#FF0000", "早上好 & Hi", 0)])
        self.assertEqual(track["files"], [xml.name, ass.name])
        for bad in (b"<html/>", XML.replace(b">20<", b">99<"), b"<i/>"):
            xml.write_bytes(bad)
            track = playback_track(self.path, part)
            self.assertEqual(track["format"], "ASS")
            self.assertEqual([row[1] for row in track["events"]], [1, 4, 5, 6])
            self.assertEqual(track["events"][0][:5], (125, 1, 45, "#FF0000", "早上好 & Hi"))
            self.assertTrue(all(row[-1] > 0 for row in track["events"]))
        with self.assertRaises(Problem):
            playback_track(self.path, {"file": "../other.mp4", "cid": 1})

    def test_demo_playback(self):
        with httpx.Client(base_url=self.serve(), trust_env=False) as c:
            response = c.get("/demo/index.html")
            html = response.text
            code = html.split("<script>")[1].split("</script>")[0]
            digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
            self.assertIn("sha256-" + digest, response.headers["Content-Security-Policy"])
            self.assertIn('href="http://127.0.0.1:17861/#home"', html)
            self.assertIn("返回Bili时光机首页</a>", html)
            self.assertIn('href="/#library">缓存记录</a>', html)
            self.assertLess(html.index("</video>"), html.index("视频简介"))
            self.assertLess(html.index("视频简介"), html.index('<section class="card comments">'))
            data = json.loads(html.split('type="application/json">')[1].split("</script>")[0])
            self.assertEqual([t["format"] for t in data], ["XML", "ASS"])
            for t in data:
                self.assertTrue(t["events"])
                for name in t["files"] + [t["file"]]:
                    self.assertTrue(c.get("/demo/" + name).is_success)
            self.assertIn('poster="cover.jpg"', html)
            self.assertIn('src="P001-1.mp4"', html)
            self.assertNotIn('src="https://', html)
            self.assertEqual(c.get("/demo/cover.jpg").headers["Content-Type"], "image/jpeg")
            res = c.get("/demo/P001-1.mp4", headers={"Range": "bytes=50000-50999"})
            self.assertEqual(res.status_code, 206)
            self.assertEqual(len(res.content), 1000)
            self.assertEqual(c.get("/api/videos").json()["count"], 0)

    def test_directory_selection_and_missing_volume(self):
        m = self.m
        external = self.path / "移动硬盘 A"
        external.mkdir()
        url = self.serve()
        headers = {"Origin": url, "X-Shicang": "1"}
        with httpx.Client(base_url=url, trust_env=False, headers=headers) as client:
            with patch("app.subprocess.run") as picker:
                picker.return_value.stdout = b""
                self.assertIsNone(client.post("/api/choose-path", json={}).json()["path"])
                picker.return_value.stdout = str(external).encode()
                selected = client.post("/api/choose-path", json={}).json()
                self.assertEqual(selected, {"path": str(external)})
                self.assertEqual(m.root, m.default_root)
            self.assertEqual(client.post("/api/set-path", json=selected).status_code, 200)
            self.assertEqual(client.get("/api/state").json()["path"], str(external.resolve()))
        self.assertEqual([p.name for p in external.iterdir()], [".bilitime-library.json"])
        for invalid in ("", "relative/path", str(m.library), str(self.path / "missing")):
            with self.assertRaises(Problem):
                m.action("set-path", {"path": invalid})
        m.busy = True
        with self.assertRaises(Problem):
            m.action("set-path", {"path": str(m.default_root)})
        m.busy = False
        with (
            patch("monitor.tempfile.NamedTemporaryFile", side_effect=PermissionError),
            self.assertRaises(Problem),
        ):
            m.action("set-path", {"path": str(m.default_root)})
        external.rename(self.path / "已拔出")
        restored = Monitor(m.default_root, m.state.parent)
        self.assertEqual(restored.root, external.resolve())
        self.assertFalse(restored.snapshot()["path_available"])
        with self.assertRaises(Problem):
            restored.scan(Mock())
        self.assertFalse(external.exists())
        restored.action("set-path", {"path": str(m.default_root)})
        self.assertTrue(restored.snapshot()["path_available"])

    def test_end_to_end_two_parts_and_comment_retry(self):
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        for name, source, encoder in [
            ("video", "color=c=teal:s=160x90:r=10", "libx264"),
            ("audio", "anullsrc=r=44100:cl=stereo", "aac"),
        ]:
            subprocess.run(
                [
                    ff,
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    source,
                    "-t",
                    "0.4",
                    "-c",
                    encoder,
                    "-movflags",
                    "frag_keyframe+empty_moov",
                    str(self.path / (name + ".mp4")),
                ],
                check=True,
            )

        cover = (Path(__file__).resolve().parent.parent / "demo/cover.jpg").read_bytes()
        covers = iter([b"error", b"error", cover])

        def fixture(method, url, **kwargs):
            if "hdslb.com" in url:
                self.assertEqual(url, "https://i2.hdslb.com/pic.png")
                self.assertNotIn("Cookie", kwargs["headers"])
                data = next(covers)
            else:
                data = (self.path / (url.split("/")[-1] + ".mp4")).read_bytes()
            return httpx.Client(
                transport=httpx.MockTransport(lambda r: httpx.Response(200, content=data))
            ).stream("GET", url)

        api = Mock()
        m = self.m
        destination = self.path / "缓存测试 1"
        destination.mkdir()
        m.action("set-path", {"path": str(destination)})
        api.account.return_value = m.user = {"uid": 1, "name": "收藏者"}
        m.cfg = dict(DEFAULT, folder="目录", danmaku_xml=False, danmaku_ass=False)
        api.folders.return_value = [{"name": "目录", "id": 6}]
        api.favorites.return_value = {}
        m.scan(api)
        api.favorites.return_value = {BV: (456, "标题")}
        api.view.return_value = {
            "bvid": BV,
            "aid": 200,
            "pages": [{"cid": 20, "part": "A"}, {"cid": 21, "part": "B"}],
            "title": "标题",
            "pic": "http://i2.hdslb.com/pic.png",
            "desc": "<script>测试</script>",
            "pubdate": 200,
            "ctime": 199,
            "owner": {"mid": 3, "name": "作者"},
            "stat": {"view": 30, "danmaku": 4, "reply": 1},
        }
        api.streams.return_value = (
            {"id": 80, "codecid": 7, "baseUrl": "https://media.test/video"},
            {"baseUrl": "https://media.test/audio"},
        )
        row = {
            "id": 7,
            "name": "读者",
            "uid": 99,
            "likes": 1,
            "text": "评论 & 正文",
            "parent": 0,
            "time": 300,
        }
        api.comments.side_effect = [Partial([], "暂不可用"), ([row], "已完成")]
        with patch("archive.httpx.stream", side_effect=fixture) as fetch:
            self.assertEqual(m.scan(api)[1], 1)
            self.assertTrue((destination / (BV + "_标题") / "index.html").exists())
            m.action("set-path", {"path": str(m.default_root)})
            with connect(m.state) as db:
                self.assertEqual(
                    m.snapshot()["pending"], 1, [dict(r) for r in db.execute("SELECT * FROM jobs")]
                )
            self.assertEqual(m.scan(api)[1], 1)
            self.assertEqual(m.snapshot()["pending"], 0)
            self.assertEqual(m.scan(api)[1], 0)
            self.assertEqual(m.scan(api)[1], 0)
            self.assertEqual(fetch.call_count, 7)
        with connect(m.library) as db:
            r = dict(db.execute("SELECT * FROM 缓存记录").fetchone())
            self.assertEqual(
                [
                    r[k]
                    for k in (
                        "BV号",
                        "AV号",
                        "上传者UID",
                        "上传者名称",
                        "缓存时播放量",
                        "缓存时弹幕量",
                        "已保存评论数",
                    )
                ],
                [BV, 200, 3, "作者", 30, 4, 1],
            )
            self.assertNotEqual(r["发布时间"], r["上传时间"])
        self.assertEqual(r["缓存目录"], str(destination.resolve()))
        self.assertEqual(r["封面路径"], BV + "_标题/cover.jpg")
        self.assertEqual((destination / r["封面路径"]).read_bytes(), cover)
        self.assertFalse((m.root / BV).exists())
        html = (destination / r["离线网页"]).read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("评论 &amp; 正文", html)
        self.assertIn('poster="cover.jpg"', html)
        self.assertNotIn('src="https://', html)
        video = destination / (BV + "_标题") / "P002-21.mp4"
        subprocess.run(
            [
                ff,
                "-loglevel",
                "error",
                "-i",
                str(video),
                "-map",
                "0:v",
                "-map",
                "0:a",
                "-f",
                "null",
                "-",
            ],
            check=True,
        )
        with httpx.Client(base_url=self.serve(), trust_env=False) as c:
            self.assertEqual(c.get("/api/videos?q=av200").json()["count"], 1)
            self.assertEqual(c.get("/media/" + BV + "/index.html").text, html)
            self.assertEqual(c.get("/media/" + r["离线网页"]).text, html)
            self.assertEqual(c.get("/media/" + r["封面路径"]).content, cover)
            self.assertEqual(c.get("/media/" + BV + "/cover.jpg").content, cover)
            res = c.get("/media/" + BV + "/" + video.name, headers={"Range": "bytes=5-16"})
            self.assertEqual(res.status_code, 206)
            self.assertEqual(res.content, video.read_bytes()[5:17])
            api.danmaku.assert_not_called()
            m.cfg.update(danmaku_xml=True, danmaku_ass=True)
            m.scan(api)
            api.danmaku.assert_not_called()
            m.cfg["history"] = True
            api.danmaku.side_effect = [XML, b"<html/>", XML.replace(b">20<", b">21<")]
            self.assertEqual(m.scan(api)[1], 1)
            self.assertFalse(video.with_suffix(".xml").exists())
            self.assertEqual(m.scan(api)[1], 0)
            self.assertEqual(m.scan(api)[1], 0)
            self.assertEqual(api.danmaku.call_count, 3)
            self.assertEqual(api.streams.call_count, 2)
            self.assertEqual(api.comments.call_count, 2)
            m.cfg.update(danmaku_xml=False, danmaku_ass=False)
            m.scan(api)
            html = (destination / r["离线网页"]).read_text(encoding="utf-8")
            self.assertIn("评论 &amp; 正文", html)
            for suffix in ("ass", "xml"):
                file = video.with_suffix("." + suffix)
                self.assertIn(file.name, html)
                response = c.get("/media/" + BV + "/" + file.name)
                self.assertIn("attachment", response.headers["content-disposition"])
                self.assertEqual(response.content, file.read_bytes())
            previous = destination / r["离线网页"]
            previous.write_text("旧页面", encoding="utf-8")
            video.with_suffix(".xml").write_bytes(
                b'<i><d p="0,5,25,0">&lt;/script&gt;&lt;script&gt;</d></i>'
            )
            modern = c.get("/media/" + BV + "/index.html").text
            self.assertIn(r"\u003c/script>\u003cscript>", modern)
            self.assertNotIn("</script><script>", modern)
            self.assertIn("评论 &amp; 正文", modern)
            self.assertIn("UID 3", modern)
            self.assertIn('href="http://127.0.0.1:17861/#home"', modern)
            self.assertIn(BV, modern)
            self.assertEqual(previous.read_text(encoding="utf-8"), "旧页面")


if __name__ == "__main__":
    unittest.main()
