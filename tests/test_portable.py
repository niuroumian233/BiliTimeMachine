import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_features import BV, DEMO, SUB, sample_archive, sample_row
from test_updates import plan as spec

import updates
from archive import connect, media_directory, stamp
from bili import Problem
from monitor import Monitor, plan
from storage import MARKER, read_marker


class PortableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.disk = self.base / "移动盘"
        self.out = self.base / "已拔下"
        self.origin = 1750000000
        clock = patch("time.time", return_value=self.origin)
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.a = Monitor(self.base / "主库", self.base / "私有A")
        self.disk.mkdir()
        folder = sample_archive(self.a, [sample_row()])
        for src in DEMO.iterdir():
            if src.suffix in (".xml", ".ass", ".mp4") or src.name in ("parts.json", "cover.jpg"):
                shutil.copyfile(src, folder / src.name)
        self.meta = self.disk / BV / "shicang.json"
        folder.rename(self.disk / BV)
        data = self.read()
        data["cached_at"] = stamp(self.origin)
        self.meta.write_text(json.dumps(data), encoding="utf-8")
        with connect(self.a.library) as db:
            db.execute("DELETE FROM videos")
        self.attach(self.a)
        self.assertFalse((self.disk / MARKER).exists())
        self.assertFalse(self.a.snapshot()["updates"]["pending"])
        self.assertTrue(self.a.media_folder(BV, "index.html"))
        self.op(self.a, "write")
        self.assertTrue(self.a.writable(self.disk))

    def read(self):
        return json.loads(self.meta.read_bytes())

    def attach(self, m):
        m.action("set-path", {"path": str(m.root), "old_paths": [str(self.disk)]})

    def op(self, m, name):
        m.action("library", {"path": str(self.disk), "op": name})

    def time(self, hours):
        self.now.return_value = self.origin + hours * 3600

    def unplug(self):
        self.disk.rename(self.out)
        self.a.locate()

    def plug(self):
        self.out.rename(self.disk)
        self.a.locate()

    def status(self, m):
        item = {"bvid": BV}
        updates.attach_status(m.state, [item])
        return item

    def apply(self, m, p, scope="all", paths=None):
        m.action("set-updates", {"plan": p, "scope": scope, "paths": paths, "apply_existing": True})

    def test_legacy_default_progress(self):
        data = self.read()
        data["progress"]["plan"]["points"] = updates._LEGACY_DEFAULT_POINTS
        self.meta.write_text(json.dumps(data), encoding="utf-8")
        b = Monitor(self.base / "主库B", self.base / "privateB")
        self.attach(b)
        self.assertEqual(self.status(b)["update_plan"], data["progress"]["plan"])
        self.assertEqual(b.update_info["presets"], [updates.DEFAULT_PLAN])

    def test_two_devices_handoff_and_restore(self):
        a = self.a
        a.user = {"uid": 42}
        a.cfg["creators"] = [SUB]
        with connect(a.state) as db:
            db.execute("INSERT INTO reviews VALUES(42,456,?,?,1,0)", (BV, self.origin))
        self.apply(a, spec(danmaku=False))
        data = self.read()
        self.assertNotIn(str(self.base), json.dumps(data))
        self.assertNotIn('"uid": 42', json.dumps(data))
        identity = read_marker(self.disk)["id"]
        b = Monitor(self.base / "主库B", self.base / "privateB")
        b.user = {"uid": 123}
        b.cfg["creators"] = [SUB]
        self.attach(b)
        self.assertEqual(self.read(), data)
        self.assertFalse(b.update_info["next"])
        self.assertEqual(b.review_stats["456"]["completed"], 1)
        self.assertEqual(self.status(b)["update_plan"]["name"], "自定义")
        self.op(b, "write")
        self.assertEqual(read_marker(self.disk)["id"], identity)
        self.assertFalse(a.writable(self.disk))
        self.time(7)
        api = Mock()
        api.detail.return_value = {"View": {"bvid": BV, "stat": {"coin": 23}, "pages": [{}]}}
        api.comments.return_value = (
            [
                {
                    "id": 2,
                    "uid": 2,
                    "name": "测试",
                    "text": "新评论",
                    "time": 100,
                    "parent": 0,
                    "likes": 1,
                }
            ],
            "完成",
        )
        self.assertEqual(b.run_updates(api)[1], 0)
        self.assertEqual(b.update_reviews(api, 123)[1], 0)
        self.assertEqual(self.read()["progress"]["reviews"]["456"]["completed"], 2)
        a.locate()
        self.assertEqual(a.review_stats["456"]["completed"], 2)
        self.assertEqual(self.status(a)["update_tasks"]["metadata"]["due"], self.origin + 86400)
        self.assertFalse(a.update_info["next"])
        with connect(a.library) as db:
            video = db.execute("SELECT * FROM videos").fetchone()
            self.assertEqual(video["comment_count"], 2)
            self.assertEqual(json.loads(video["latest_json"])["coin"], 23)
        self.op(a, "write")
        self.assertEqual(a.update_info["next"], self.origin + 86400)
        self.assertFalse(a.review_due)
        self.assertFalse(list(self.disk.glob("**/*.sqlite*")))

    def test_offline_coalesces_and_keeps_final(self):
        a = self.a
        self.apply(a, spec(metadata=False, danmaku=False))
        self.unplug()
        self.time(30)
        self.assertFalse(a.update_info["next"])
        self.assertFalse(updates.due_tasks(a.state, self.now.return_value))
        self.plug()
        api = Mock()
        api.comments.return_value = ([sample_row()], "完成")
        with patch("archive.save_assets", return_value=0):
            a.run_updates(api)
            a.run_updates(api)
        api.comments.assert_called_once()
        self.assertEqual(self.read()["progress"]["tasks"]["comments"]["due"], 0)
        self.unplug()
        self.plug()
        self.assertFalse(a.update_info["next"])

    def test_offline_during_refresh_no_retries(self):
        self.time(6)

        def drop(*args, **kwargs):
            self.disk.rename(self.out)
            raise OSError("gone")

        with patch("monitor.update_metadata", side_effect=drop):
            self.assertEqual(self.a.run_updates(Mock())[1], 0)
        for task in self.status(self.a)["update_tasks"].values():
            self.assertEqual((task["last"], task["retry"], task["due"]), (0, 0, self.origin + 3600))
            self.assertTrue(task["paused"])
        self.plug()
        self.assertEqual(self.a.update_info["next"], self.origin + 3600)

    def test_ask_restart_skip_and_future(self):
        m = self.a
        m.action("recovery", dict(m.disks.policy, resume="ask"))
        self.unplug()
        self.time(30)
        self.plug()
        self.assertEqual(self.status(m)["pause_reason"], "待确认恢复")
        m = Monitor(m.default_root, m.state.parent)
        self.assertFalse(m.update_info["next"])
        self.op(m, "skip")
        self.assertEqual(m.update_info["next"], self.origin + 48 * 3600)
        self.assertFalse(self.read()["progress"]["tasks"]["comments"]["last"])

    def test_detach_is_sticky_and_forget_separate_from_exclusion(self):
        m = self.a
        before = self.read()
        m.action("set-path", {"path": str(m.root), "old_paths": []})
        m = Monitor(m.default_root, m.state.parent)
        m.locate()
        self.assertFalse(m.media_folder(BV, "index.html"))
        self.assertFalse(m.update_info["pending"])
        self.apply(m, spec(comments=False))
        self.assertEqual(self.read(), before)
        self.assertTrue(self.status(m)["update_plan"]["comments"])
        self.assertEqual(m.snapshot()["held"], 1)
        self.attach(m)
        self.assertEqual(m.update_info["pending"], 1)
        self.assertEqual(m.snapshot()["held"], 0)
        m.action(
            "set-path",
            {
                "path": str(m.root),
                "old_paths": [],
                "removals": {str(self.disk): {"mode": "forget"}},
            },
        )
        self.assertEqual(m.snapshot()["count"], 0)
        self.assertTrue(self.meta.exists())
        self.assertFalse(plan(m.state, m.library, 1, 2, {BV: (5, "x")}, True)[1])
        with connect(m.state) as db:
            for table in (
                "cache_exclusions",
                "video_plans",
                "update_tasks",
                "reviews",
                "portable_state",
            ):
                self.assertFalse(db.execute("SELECT 1 FROM " + table).fetchone())
        m.action("release-holds", {})
        self.assertTrue(plan(m.state, m.library, 1, 2, {BV: (5, "x")}, True)[1])

    def test_readonly_denies_deletes_and_migration(self):
        m = self.a
        self.op(m, "read")
        self.assertFalse(m.action("preview-delete", {"bvids": [BV]})["items"])
        self.assertRaises(
            Problem,
            m.action,
            "preview-move",
            {"sources": [str(self.disk)], "merge": True, "target": str(m.root)},
        )
        self.assertRaises(Problem, m.check_disk, BV)
        self.assertEqual(m.snapshot()["paused_count"], 1)

    def test_pending_and_selected_scope(self):
        self.unplug()
        self.apply(self.a, spec(metadata=False), "online")
        self.assertTrue(self.status(self.a)["update_plan"]["metadata"])
        self.apply(self.a, spec(danmaku=False), "selected", [str(self.disk)])
        self.assertTrue(self.status(self.a)["update_plan"]["danmaku"])
        self.assertTrue(self.a.disks.tasks()[0]["pending"])
        self.plug()
        self.assertFalse(self.read()["progress"]["plan"]["danmaku"])
        self.assertTrue(self.read()["progress"]["plan"]["metadata"])

    def test_wrong_disk_and_rollback_blocked(self):
        before = self.read()
        self.unplug()
        self.disk.mkdir()
        self.a.locate()
        self.assertEqual(self.status(self.a)["pause_reason"], "磁盘标识不符")
        self.assertFalse(list(self.disk.iterdir()))
        self.disk.rmdir()
        self.plug()
        self.apply(self.a, spec())
        self.meta.write_text(json.dumps(before), encoding="utf-8")
        self.a.locate()
        self.assertIn("较旧", self.status(self.a)["pause_reason"])
        self.assertEqual(before, self.read())

    def test_replica_playback_does_not_redirect_writes(self):
        shutil.copytree(self.disk / BV, self.a.root / BV)
        self.a.locate()
        self.assertEqual(self.a.snapshot()["duplicates"], 1)
        self.unplug()
        self.assertEqual(self.a.media_folder(BV, "index.html"), self.a.root / BV)
        self.assertEqual(media_directory(self.a.library, BV), self.disk / BV)
        self.assertFalse(self.a.update_info["next"])
        self.a.action("recovery", dict(self.a.disks.policy, fallback=True))
        self.assertEqual(media_directory(self.a.library, BV), self.a.root / BV)
        self.assertTrue(self.a.update_info["next"])
        self.plug()
        self.assertEqual(media_directory(self.a.library, BV), self.a.root / BV)

    def test_guard_before_write(self):
        from archive import write

        with self.assertRaises(Problem), self.a.writing(BV):
            self.disk.rename(self.out)
            self.disk.mkdir()
            write(self.disk / "should-not-exist", "abc")
        self.assertFalse(list(self.disk.iterdir()))

    def test_no_recreate_and_independent_secondary(self):
        m = self.a
        old = m.root
        old.rename(self.base / "主库离线")
        m = Monitor(old, m.state.parent)
        self.assertFalse(old.exists())
        self.assertFalse(m.snapshot()["path_available"])
        self.assertTrue(m.update_info["next"])
        self.assertTrue(m.writable(self.disk))
        self.assertRaises(Problem, m.scan, Mock())

    def test_stale_copy_not_used_for_auto_fallback(self):
        shutil.copytree(self.disk / BV, self.a.root / BV)
        self.apply(self.a, spec(danmaku=False))
        self.a.action("recovery", dict(self.a.disks.policy, fallback=True))
        self.unplug()
        self.assertEqual(media_directory(self.a.library, BV), self.disk / BV)
        self.assertFalse(self.a.update_info["next"])
        self.plug()
        self.assertFalse(self.read()["progress"]["plan"]["danmaku"])

    def test_same_uuid_relocated_by_user(self):
        old = str(self.disk)
        self.op(self.a, "read")
        self.a.action("library", {"op": "rename", "path": old, "name": "跨机测试"})
        marker = read_marker(self.disk)
        self.disk.rename(self.out)
        self.disk = self.out
        self.attach(self.a)
        self.assertEqual(self.a.snapshot()["libraries"][1]["name"], "跨机测试")
        self.assertEqual(read_marker(self.disk), marker)
        self.assertEqual(media_directory(self.a.library, BV), self.disk / BV)

    def test_primary_switch_retain_or_detach(self):
        a = self.a
        a.action("set-path", {"path": str(self.disk), "old_paths": [str(a.root)]})
        self.assertTrue(a.writable(self.disk))
        a.action("set-path", {"path": str(a.default_root), "old_paths": []})
        self.assertFalse(a.writable(self.disk))
        self.assertFalse(a.update_info["pending"])
        self.assertEqual(self.status(a)["pause_reason"], "已移除")

    def test_merge_xml_deduplicates_and_keeps_raw(self):
        from archive import refresh_danmaku
        from danmaku import playback_track

        folder = self.disk / BV
        old = (folder / "P001-1.xml").read_bytes()

        def data(cid):
            return f'<i><chatid>{cid}</chatid><d p="1,1,25,16777215,0,0,a,1">变更后的弹幕</d><d p="3,1,25,16777215,0,0,a,999999">新增弹幕</d></i>'.encode()

        api = Mock()
        api.danmaku.side_effect = data
        for _ in range(2):
            refresh_danmaku(api, self.a.library, BV, ("xml", "ass"), Mock())
        self.assertEqual((folder / "P001-1.xml").read_bytes(), data(1))
        self.assertIn(old, [p.read_bytes() for p in (folder / "danmaku-history").glob("*.xml")])
        part = json.loads((folder / "parts.json").read_bytes())[0]
        texts = [event[4] for event in playback_track(folder, part)["events"]]
        self.assertEqual(texts.count("变更后的弹幕"), 1)
        self.assertEqual(texts.count("新增弹幕"), 1)
        self.assertNotIn("这片湖也太安静了", texts)
        self.assertIn("喜欢这片晨雾", texts)
        self.assertIn("喜欢这片晨雾", (folder / "P001-1.ass").read_text(encoding="utf8"))
