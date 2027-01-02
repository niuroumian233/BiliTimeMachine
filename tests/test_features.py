import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from app import HOST, Handler, ThreadingHTTPServer
from archive import connect, publish, refresh_comments, save_assets
from bili import Bili, Partial, Problem
from monitor import DEFAULT, Monitor, validate
from replies import comment_row, render_comment
from subscriptions import creator_id
from transfer import Transfer

BV = "BV1a23456789"
OLD = "BV2a23456789"
SUB = {"uid": "456", "minutes": 10, "maximum": 2}
FOLDERS = [{"name": "音乐", "id": 1}, {"name": "自然", "id": 2}]
DEMO = Path(__file__).resolve().parents[1] / "demo"


def sample_row():
    cdn = "https://i0.hdslb.com/"
    return comment_row(
        {
            "rpid": 1,
            "mid": 88,
            "ctime": 200,
            "like": 4,
            "member": {
                "uname": "山野拾光",
                "avatar": cdn + "avatar",
                "pendant": {"image": cdn + "pendant"},
                "vip": {"vipStatus": 1},
                "fans_detail": {"medal_name": "山湖", "level": 17},
            },
            "content": {
                "message": "@南岸 一起看日出吧 [开心] @未匹配 <script>",
                "members": [{"uname": "南岸", "mid": 77}],
                "emote": {"[开心]": {"url": cdn + "emote"}},
                "pictures": [{"img_src": cdn + "picture"}],
            },
        },
        0,
    )


def sample_archive(m, rows):
    folder = m.root / BV
    folder.mkdir(exist_ok=True)
    parts = json.loads((DEMO / "parts.json").read_text(encoding="utf-8"))
    data = {
        "bvid": BV,
        "aid": 1,
        "title": "山湖晨光 · 一叶轻帆穿过晨雾",
        "uploader_uid": 456,
        "uploader_name": "Bili时光机演示",
        "description": "视频简介",
        "published_at": "2026-12-30T07:12:00",
        "uploaded_at": "2026-12-30T07:12:00",
        "cached_at": "2026-12-31T10:00:00",
        "play_count": 100,
        "danmaku_count": 24,
        "favorite_folder": "自然",
        "storage_root": str(m.root),
        "parts_json": json.dumps(parts),
        "cover_path": BV + "/cover.jpg",
        "file_bytes": sum(p["size"] for p in parts),
        "quality": "720P",
        "codec": "AVC",
        "html_path": BV + "/index.html",
    }
    publish(folder, m.library, data, parts, rows, "评论已保存", 0)
    return folder


def run_worker(thread):
    worker = thread.call_args.kwargs
    worker["target"](**worker["kwargs"])


class Features(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.m = Monitor(self.root / "media", self.root / "state")
        self.m.user = {"uid": 42, "name": "测试"}
        self.api = Mock()
        self.api.account.return_value = self.m.user
        self.api.folders.return_value = FOLDERS

    def test_archive_origin_links(self):
        folder = sample_archive(self.m, [])
        html = (folder / "index.html").read_text(encoding="utf-8")
        self.assertIn(
            f'<h1><a id="originalVideo" href="https://www.bilibili.com/video/{BV}/" target="_blank" rel="noopener noreferrer"',
            html,
        )
        self.assertIn(
            '<a class="uploader" href="https://space.bilibili.com/456" target="_blank" rel="noopener noreferrer">Bili时光机演示</a>',
            html,
        )
        self.assertIn("<title>山湖晨光 · 一叶轻帆穿过晨雾 · Bili时光机</title>", html)
        self.assertNotIn('id="originalVideo"', (DEMO / "index.html").read_text(encoding="utf-8"))

    def test_manual_history_skips_cached_and_does_not_change_next_scan(self):
        m = self.m
        sample_archive(m, [])
        m.cfg = dict(DEFAULT, folders=FOLDERS, enabled=True, danmaku_xml=False)
        self.api.favorites.return_value = {BV: (10, "已有"), OLD: (20, "历史")}
        with (
            patch("monitor.threading.Thread") as thread,
            patch("monitor.Bili", return_value=self.api),
            patch("monitor.cache", return_value="") as cache,
        ):
            m.action("scan", {"history": True})
            run_worker(thread)
            cache.assert_called_once()
            self.assertEqual(cache.call_args.args[1], OLD)
            self.assertEqual(cache.call_args.args[4]["folder"], "音乐、自然")
            self.assertFalse(m.cfg["history"])
            self.assertGreater(m.due, 0)
            m.due = 1
            m.tick()
            run_worker(thread)
            cache.assert_called_once()
            self.assertEqual(self.api.favorites.call_count, 4)

    def test_manual_new_only_saves_draft_without_starting_second_scan(self):
        m = self.m
        cfg = dict(DEFAULT, folders=FOLDERS[:1], enabled=True, history=True, interval=45)
        self.api.favorites.return_value = {OLD: (10, "历史")}
        with (
            patch("monitor.threading.Thread") as thread,
            patch("monitor.Bili", return_value=self.api),
            patch("monitor.cache", return_value="") as cache,
        ):
            m.action("scan", {"cfg": cfg, "history": False})
            m.tick()
            thread.assert_called_once()
            run_worker(thread)
            cache.assert_not_called()
            with connect(m.state) as db:
                saved = json.loads(db.execute("SELECT value FROM settings").fetchone()[0])
            self.assertTrue(saved["cfg"]["history"])
            self.assertEqual(saved["cfg"]["interval"], 45)
            m.action("scan", {})
            run_worker(thread)
            cache.assert_called_once()
            self.assertEqual(cache.call_args.args[1], OLD)

    def test_invalid_manual_scope_does_not_save_or_start(self):
        cfg = dict(DEFAULT, folders=FOLDERS, enabled=True)
        original = self.m.cfg.copy()
        with patch("monitor.threading.Thread") as thread:
            for value in (1, "false", None, []):
                with self.subTest(value=value), self.assertRaises(Problem):
                    self.m.action("scan", {"history": value, "cfg": cfg})
            with self.assertRaises(Problem):
                self.m.action("scan", {"history": True, "cfg": dict(cfg, folders=[])})
            thread.assert_not_called()
        self.assertEqual(self.m.cfg, original)

    def test_menu_pause_resume_only_changes_automatic_monitoring(self):
        m = self.m
        m.cfg = dict(DEFAULT, enabled=True, interval=17, history=True, folders=FOLDERS)
        saved = m.cfg.copy()
        m.last_scan = "2027-01-01T12:00:00+08:00"
        m.due = 1
        m.busy = True
        self.assertEqual(m.action("monitoring", {"enabled": False}), {"enabled": False, "due": 0})
        self.assertFalse(m.cancel.is_set())
        self.assertTrue(m.busy)
        self.assertEqual(m.cfg, dict(saved, enabled=False))
        m.busy = False
        with patch.object(m, "start") as start:
            m.tick()
            start.assert_not_called()
            m.update_info["next"] = 1
            m.tick()
            start.assert_called_once_with(reviews_only=True, timed=True)
        with patch("monitor.time.time", return_value=1700000000):
            m.action("monitoring", {"enabled": True})
        self.assertEqual(m.due, 1700000000 + 17 * 60)
        m.action("monitoring", {"enabled": True})
        with connect(m.state) as db:
            stored = json.loads(db.execute("SELECT value FROM settings").fetchone()[0])
        self.assertEqual(stored["cfg"], saved)
        self.assertEqual(stored["due"], 1700000000 + 17 * 60)
        self.assertEqual(stored["last_scan"], m.last_scan)

    def test_menu_monitoring_rejects_invalid_state_and_rolls_back(self):
        m = self.m
        for value in ([], {}, {"enabled": None}, {"enabled": 1}, {"enabled": "on"}, {"enabled": True}):
            with self.assertRaises(Problem):
                m.action("monitoring", value)
        m.cfg = dict(DEFAULT, creators=[SUB])
        with patch.object(m, "store", side_effect=OSError("disk full")), self.assertRaises(OSError):
            m.action("monitoring", {"enabled": True})
        self.assertFalse(m.cfg["enabled"])
        self.assertEqual(m.due, 0)
        m.user = None
        with self.assertRaises(Problem):
            m.action("monitoring", {"enabled": True})

    def test_panel_scan_time_survives_updates_and_restart(self):
        m = self.m
        m.action("save", dict(DEFAULT, folders=FOLDERS, enabled=True))
        self.api.favorites.return_value = {}
        self.assertEqual(m.snapshot()["last_scan"], "")
        with (
            patch("monitor.threading.Thread") as thread,
            patch("monitor.Bili", return_value=self.api),
            patch("monitor.stamp", return_value="2027-01-01T09:00:00+08:00") as now,
        ):
            m.action("scan", {"history": False})
            self.assertTrue(m.snapshot()["scanning"])
            run_worker(thread)
            state = m.snapshot()
            self.assertFalse(state["scanning"])
            self.assertEqual(state["last_scan"], now.return_value)
            now.return_value = "2027-01-01T09:15:00+08:00"
            m.start(reviews_only=True, timed=True)
            self.assertFalse(m.snapshot()["scanning"])
            run_worker(thread)
            self.assertEqual(m.snapshot()["last"], now.return_value)
            self.assertEqual(m.snapshot()["due"], state["due"])
        with patch("monitor.Keyring") as keyring:
            keyring.return_value.get_password.return_value = "{}"
            restored = Monitor(m.root, m.state.parent)
        self.assertEqual(restored.snapshot()["last_scan"], state["last_scan"])
        restored.action("save", dict(restored.cfg, folders=FOLDERS[:1]))
        self.assertEqual(restored.snapshot()["last_scan"], "")

    def test_panel_recovers_previous_scan_after_legacy_review(self):
        m = self.m
        m.cfg = dict(DEFAULT, folders=FOLDERS)
        self.api.favorites.return_value = {}
        m.scan(self.api)
        saved = m.settings_value()
        saved.pop("last_scan")
        saved.update(last="2026-08-01T12:01:00+08:00", status="定期更新 · 完成 1 项，失败 0 项")
        with connect(m.state) as db:
            db.execute("UPDATE sources SET last='2026-08-01T12:00:00+08:00'")
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (json.dumps(saved),))
        with patch("monitor.Keyring") as keyring:
            keyring.return_value.get_password.return_value = "{}"
            restored = Monitor(m.root, m.state.parent)
        self.assertEqual(restored.snapshot()["last_scan"], "2026-08-01T12:00:00+08:00")

    def test_multiple_sources(self):
        m = self.m
        m.cfg = dict(DEFAULT, folders=FOLDERS, creators=[SUB])
        self.api.favorites.return_value = {}
        self.api.uploads.return_value = ({OLD: (1, "旧稿")}, "演示")
        with patch("monitor.cache", return_value="") as task:
            self.assertEqual(m.scan(self.api)[1], 0)
            task.assert_not_called()
            self.api.favorites.return_value = {BV: (20, "新视频")}
            self.api.uploads.return_value = ({BV: (2, "新视频"), OLD: (1, "旧稿")}, "演示")
            self.assertEqual(m.scan(self.api)[1], 0)
            task.assert_called_once()
            self.assertEqual(task.call_args.args[1], BV)
            self.assertIn("音乐、自然、UP 主", task.call_args.args[4]["folder"])
            m.scan(self.api)
            task.assert_called_once()
            m.schedule_reviews()
            self.assertEqual(m.review_stats["456"]["pending"], 1)
            m.action("save", dict(m.cfg, creators=[]))
            self.assertFalse(m.review_due)
            with connect(m.state) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM reviews").fetchone()[0], 0)

    def test_legacy_selection_and_creator_validation(self):
        m = self.m
        m.cfg = dict(DEFAULT, folder="原来的收藏夹")
        m.user = None
        m.store()
        loaded = Monitor(m.root, m.state.parent)
        self.assertEqual(loaded.cfg["folders"], [{"name": "原来的收藏夹", "id": 0}])
        for raw in ["456", "https://space.bilibili.com/456/video?x=1", "m.bilibili.com/space/456"]:
            self.assertEqual(creator_id(raw), "456")
        for raw in ["0", "https://space.bilibili.com.evil.com/456", "abc", "456.5"]:
            with self.assertRaises(Problem):
                creator_id(raw)
        for creators in [[SUB, SUB], [dict(SUB, maximum=-1)], [dict(SUB, minutes=0)]]:
            with self.assertRaises(Problem):
                validate(dict(DEFAULT, creators=creators))

    @patch("monitor.time.time", return_value=1000)
    def test_creator_timer_and_restart(self, now):
        m = self.m
        m.action("save", dict(DEFAULT, enabled=True, creators=[SUB]))
        self.api.uploads.return_value = ({}, "UP")
        m.scan(self.api)
        self.api.uploads.return_value = ({BV: (1001, "新稿")}, "UP")
        with patch("monitor.cache", return_value=""):
            m.scan(self.api)
        m.due = 9999
        m.store()
        with patch("monitor.Keyring") as keyring:
            keyring.return_value.get_password.return_value = "{}"
            m = Monitor(m.root, m.state.parent)
        self.assertEqual(m.review_due, 1600)
        with (
            patch("monitor.threading.Thread"),
            patch("monitor.Bili", return_value=self.api),
            patch("monitor.refresh_comments") as refresh,
        ):
            now.return_value = 1599
            m.tick()
            self.assertFalse(m.busy)
            now.return_value = 1600
            m.tick()
            self.assertTrue(m.reviews_only)
            refresh.side_effect = Problem("暂时失败")
            m.run()
            self.assertEqual(m.review_stats["456"]["completed"], 0)
            self.assertEqual(m.review_due, 1900)
            refresh.side_effect = None
            for sec in (1900, 2500):
                now.return_value = sec
                m.tick()
                m.run()
            self.assertEqual(m.due, 9999)
            self.assertEqual(refresh.call_count, 3)
            self.assertEqual(m.review_stats["456"]["completed"], 2)
            self.assertEqual(m.review_due, 0)
            self.api.folders.assert_not_called()
            self.assertEqual(self.api.uploads.call_count, 2)

    def test_comment_media_and_catalog(self):
        row = sample_row()
        self.assertEqual([item["resolved"] for item in row["mentions"]], [True, False])
        folder = self.m.root / BV
        folder.mkdir()
        jpeg = (DEMO / "cover.jpg").read_bytes()
        with patch("archive.fetch_picture", return_value=jpeg) as fetch:
            self.assertEqual(save_assets(folder, [row, row], Mock()), 0)
            self.assertEqual(save_assets(folder, [row], Mock()), 0)
            self.assertEqual(fetch.call_count, 4)
        sample_archive(self.m, [row])
        html = render_comment(row, "时间")
        for part in (
            "大会员",
            "山湖 · 17",
            "space.bilibili.com/88",
            "space.bilibili.com/77",
            'class="mention"',
            'class="face"',
            'class="pendant"',
            'class="photo"',
            'class="emote"',
            "&lt;script&gt;",
        ):
            self.assertIn(part, html)
        self.assertNotIn("hdslb", html)
        self.assertEqual(html.count('class="mention"'), 1)
        server = ThreadingHTTPServer((HOST, 0), Handler)
        server.monitor = self.m
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with httpx.Client(base_url=f"http://{HOST}:{server.server_port}", trust_env=False) as client:
            item = client.get("/api/catalog").json()[0]
            self.assertEqual(item["bvid"], BV)
            self.assertEqual((item["play_count"], item["danmaku_count"]), (100, 24))
            self.assertTrue({"like_count", "reply_count", "coin_count", "favorite_count", "latest_json"} <= item.keys())
            self.assertNotIn("statistics_json", item)
            self.assertEqual(client.get("/metrics.js").status_code, 200)
            for path in row["assets"].values():
                self.assertEqual(client.get("/media/" + BV + "/" + path).content, jpeg)
            self.assertEqual(client.get("/media/" + BV + "/assets/other.jpg").status_code, 404)
        self.api.comments.side_effect = Partial([], "中断")
        with self.assertRaises(Problem):
            refresh_comments(self.api, self.m.library, BV, 0, Mock())
        self.assertEqual(json.loads((folder / "comments.json").read_text(encoding="utf-8")), [row])
        self.api.comments.side_effect = None
        self.api.comments.return_value = ([dict(row, text="更新内容")], "成功")
        refresh_comments(self.api, self.m.library, BV, 0, Mock())
        self.assertIn("更新内容", (folder / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((folder / "comments.initial.json").read_text(encoding="utf-8")), [row])
        self.api.streams.assert_not_called()

    def test_manual_refresh_without_sources(self):
        m = self.m
        with (
            patch("monitor.threading.Thread"),
            patch("monitor.Bili", return_value=self.api),
            patch("monitor.refresh_comments") as refresh,
        ):
            with self.assertRaises(Problem):
                m.action("refresh-comments", {"bvid": "../../../etc"})
            m.action("refresh-comments", {"bvid": BV})
            m.run()
            refresh.assert_called_once_with(self.api, m.library, BV, 0, m.report)
            self.api.favorites.assert_not_called()
            self.assertFalse(m.busy)
            self.assertIsNone(m.manual_review)

    def test_mention_mapping_and_fallback(self):
        r = {
            "rpid": 2,
            "ctime": 5,
            "member": {"mid": "10", "uname": "<作者>", "vip": {"vipStatus": 0}},
            "content": {"message": "@名字，@名字的粉丝 @另一个", "at_name_to_mid": {"名字": 124}},
        }
        row = comment_row(r, 1)
        html = render_comment(row, "昨天")
        self.assertEqual([item["resolved"] for item in row["mentions"]], [True, False, False])
        self.assertNotIn("大会员", html)
        self.assertIn("space.bilibili.com/124", html)
        self.assertIn("space.bilibili.com/10", html)
        self.assertIn("&lt;作者&gt;", html)

    def test_single_folder_failure_does_not_block_others(self):
        m = self.m
        m.cfg = dict(DEFAULT, folders=FOLDERS, history=True)
        self.api.favorites.side_effect = [Problem("不可用"), {BV: (20, "视频")}]
        with patch("monitor.cache", return_value="") as task:
            self.assertEqual(m.scan(self.api)[1], 1)
            task.assert_called_once()
            self.assertEqual(task.call_args.args[4]["folder"], "自然")

    @patch("bili.time.sleep")
    def test_upload_pagination(self, _sleep):
        api = Bili({})
        self.addCleanup(api.close)
        one = {"created": 100, "bvid": BV, "author": "演示"}
        api.get = Mock(
            side_effect=[
                {"page": {"count": 31}, "list": {"vlist": [one]}},
                {"page": {"count": 31}, "list": {"vlist": [dict(one, created=80, bvid=OLD)]}},
            ]
        )
        self.assertEqual(len(api.uploads(1, 90, Mock())[0]), 2)
        self.assertEqual(api.get.call_args.kwargs["pn"], 2)

    @patch("transfer.time.monotonic")
    def test_combined_stream_progress(self, clock):
        m = Transfer()
        clock.return_value = 0
        m.begin("分 P", [{"size": 3000}, {"bandwidth": 800}], 10)
        clock.return_value = 1
        m.update(0, 2000, 3000)
        self.assertEqual(m.snapshot()["speed"], 2000)
        self.assertEqual(m.snapshot()["total"], 4000)
        self.assertTrue(m.snapshot()["estimated"])
        clock.return_value = 2
        m.update(0, 3000, 3000)
        m.update(1, 500, 600)
        self.assertEqual(m.snapshot()["average"], 1750)
        self.assertEqual(m.snapshot()["total"], 3600)
        m.update(1, 600, 600)
        m.end(True)
        self.assertEqual(m.snapshot()["speed"], 0)
        self.assertTrue(m.snapshot()["success"])
