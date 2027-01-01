import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from test_features import BV, DEMO, SUB, sample_archive

import updates
from archive import connect, refresh_danmaku, stamp
from bili import Problem
from danmaku import playback_track
from monitor import DEFAULT, Monitor


def xml(cid):
    return f'<i><chatid>{cid}</chatid><d p="1,1,25,16777215,0,0,a,1">新版弹幕{cid}</d></i>'.encode()


def plan(**kwargs):
    return {
        **updates.DEFAULT_PLAN,
        "points": [[1, "hour"], [6, "hour"], [1, "day"]],
        "name": "自定义",
        **kwargs,
    }


class UpdateTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name).resolve()
        self.m = Monitor(root / "library", root / "private")
        self.folder = sample_archive(self.m, [])
        for f in DEMO.iterdir():
            if f.suffix in (".xml", ".ass", ".mp4") or f.name == "parts.json":
                shutil.copyfile(f, self.folder / f.name)
        self.origin = datetime(2024, 1, 31, 12).timestamp()
        self.clock = patch("time.time", return_value=self.origin)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        with connect(self.m.library) as db:
            db.execute("UPDATE videos SET cached_at=?", (stamp(self.origin),))
        updates.sync(self.m.state, self.m.library)
        self.m.user = {"uid": 42}
        self.m.schedule_reviews()

    def apply(self, spec, all_records=True):
        self.m.action("set-updates", {"plan": spec, "apply_existing": all_records})

    def current(self, bv=BV):
        row = {"bvid": bv}
        updates.attach_status(self.m.state, [row])
        return row

    def advance(self, hours):
        self.now.return_value = self.origin + hours * 3600

    def test_default_and_calendar(self):
        self.assertEqual(self.m.update_info["next"], self.origin + 3600)
        self.assertEqual(set(self.current()["update_tasks"]), {"metadata", "comments", "danmaku"})
        points = self.current()["update_plan"]["points"]
        times = updates.timeline(stamp(self.origin), points)
        hours = (1, 2, 4, 6, 12, 24, 48, 168)
        self.assertEqual(times[:8], [self.origin + n * 3600 for n in hours])
        self.assertEqual(
            [datetime.fromtimestamp(t) for t in times[8:]],
            [
                datetime(2024, 2, 29, 12),
                datetime(2024, 7, 31, 12),
                datetime(2025, 1, 31, 12),
                datetime(2026, 1, 31, 12),
            ],
        )
        self.assertEqual(
            updates.timeline("2024-02-29T12:00:00", [[1, "year"]]),
            [datetime(2025, 2, 28, 12).timestamp()],
        )

    def test_default_early_updates(self):
        for hour, following in ((1, 2), (2, 4), (4, 6)):
            self.advance(hour)
            tasks = updates.due_tasks(self.m.state, self.now.return_value)
            self.assertEqual({t["kind"] for t in tasks}, set(updates.LABELS))
            for task in tasks:
                updates.finish(self.m.state, task, True)
            for task in self.current()["update_tasks"].values():
                self.assertEqual(task["due"], self.origin + following * 3600)

    def test_upgrade_only_default_template(self):
        m = self.m
        custom = plan(metadata=False)
        self.apply(custom, False)
        legacy = dict(updates.DEFAULT_PLAN, comments=False, points=updates._LEGACY_DEFAULT_POINTS)
        spec = json.dumps(legacy, ensure_ascii=False)
        with connect(m.state) as db:
            db.execute("UPDATE update_presets SET spec=? WHERE name=?", (spec, updates.DEFAULT_NAME))
            updates.assign(db, BV, stamp(self.origin), spec, self.origin + 3600)
        before = self.current()
        for _ in range(2):
            updates.initialize(m.state)
            m.schedule_reviews()
            self.assertEqual(m.update_info["active"], custom["name"])
            self.assertEqual(
                m.update_info["presets"], [dict(updates.DEFAULT_PLAN, comments=False), custom]
            )
            self.assertEqual(self.current(), before)
        with self.assertRaises(Problem):
            self.apply(legacy)

    def test_saved_options_and_two_scopes(self):
        m = self.m
        p = plan(comments=False, danmaku=False)
        m.action("save-preset", {"plan": p})
        self.assertEqual(m.update_info["active"], updates.DEFAULT_NAME)
        self.apply(p, False)
        self.assertTrue(self.current()["update_plan"]["comments"])
        bv2 = "BV2a23456789"
        with connect(m.library) as db:
            db.execute(
                """INSERT INTO videos(bvid,aid,title,uploader_uid,uploader_name,published_at,uploaded_at,cached_at,favorite_folder,comments_pending,storage_root)
                       SELECT ?,2,title,uploader_uid,uploader_name,published_at,uploaded_at,cached_at,favorite_folder,0,storage_root FROM videos""",
                (bv2,),
            )
        updates.sync(m.state, m.library, new_download=True)
        self.assertEqual(set(self.current(bv2)["update_tasks"]), {"metadata"})
        self.advance(3)
        self.apply(plan(danmaku=False), True)
        for bv in (BV, bv2):
            self.assertEqual(set(self.current(bv)["update_tasks"]), {"metadata", "comments"})
        self.assertEqual(m.update_info["next"], self.origin + 21600)
        self.apply(updates.DEFAULT_PLAN, False)
        m.action("delete-preset", {"name": p["name"]})
        self.m = Monitor(m.default_root, m.state.parent)
        self.assertEqual(self.current()["update_plan"]["name"], p["name"])
        self.assertEqual(len(self.m.update_info["presets"]), 1)

    def test_input_validation_and_cancel(self):
        for p in (
            plan(points=[]),
            plan(points=[[0, "hour"]]),
            plan(points=[[1, "day"], [24, "hour"]]),
            plan(points=[[1, "bad"]]),
            plan(points=[[True, "hour"]]),
            plan(name=" "),
            plan(name="默认方案"),
            plan(metadata=0),
        ):
            with self.assertRaises(Problem):
                self.apply(p)
        with self.assertRaises(Problem):
            self.m.action("set-updates", {"plan": plan()})
        self.assertEqual(self.current()["update_plan"], updates.DEFAULT_PLAN)
        self.apply(plan(comments=False, danmaku=False, metadata=False))
        self.assertEqual(self.m.update_info["next"], 0)

    def test_tick_only_comments_no_scan_or_metadata(self):
        self.apply(plan(metadata=False, danmaku=False))
        m = self.m
        api = Mock()
        api.account.return_value = m.user
        api.comments.return_value = ([], "评论")
        self.advance(1)
        with patch("monitor.threading.Thread") as worker, patch("monitor.Bili", return_value=api):
            m.tick()
            m.tick()
            worker.assert_called_once()
            self.assertTrue(m.timed_only)
            m.run()
            self.assertEqual(m.update_info["next"], self.origin + 21600)
            self.assertFalse(m.cfg["enabled"])
        api.comments.assert_called_once()
        api.danmaku.assert_not_called()
        api.detail.assert_not_called()
        api.favorites.assert_not_called()

    def test_overdue_and_independent_retry(self):
        self.apply(plan())
        self.advance(7)
        m = self.m
        with (
            patch("monitor.update_metadata"),
            patch("monitor.refresh_danmaku", side_effect=Problem("网络")),
            patch("monitor.refresh_comments"),
        ):
            self.assertEqual(m.run_updates(Mock())[1], 1)
        after = self.current()["update_tasks"]
        self.assertEqual(after["comments"]["due"], self.origin + 86400)
        self.assertEqual(after["metadata"]["due"], self.origin + 86400)
        self.assertEqual(after["danmaku"]["retry"], self.now.return_value + 300)
        self.m = Monitor(m.default_root, m.state.parent)
        self.assertEqual(self.m.update_info["next"], self.now.return_value + 300)
        self.now.return_value += 300
        api = Mock()
        api.danmaku.side_effect = xml
        self.assertEqual(self.m.run_updates(api)[1], 0)
        api.comments.assert_not_called()
        api.detail.assert_not_called()
        self.advance(25)
        with (
            patch("monitor.update_metadata"),
            patch("monitor.refresh_danmaku"),
            patch("monitor.refresh_comments"),
        ):
            self.m.run_updates(Mock())
        self.m.schedule_reviews()
        self.assertEqual(self.m.update_info["next"], 0)

    def test_sidecar_rollback_and_refresh(self):
        old = (self.folder / "P001-1.xml").read_bytes()
        api = Mock()
        api.danmaku.side_effect = [xml(1), b"<error/>"]
        with self.assertRaises(Problem):
            refresh_danmaku(api, self.m.library, BV, ("xml", "ass"), Mock())
        self.assertEqual((self.folder / "P001-1.xml").read_bytes(), old)
        api.danmaku.side_effect = xml
        refresh_danmaku(api, self.m.library, BV, ("xml", "ass"), Mock())
        self.assertEqual((self.folder / "P001-1.xml").read_bytes(), xml(1))
        self.assertIn("新版弹幕2", (self.folder / "P002-2.ass").read_text(encoding="utf-8"))
        self.assertIn("新版弹幕1", (self.folder / "index.html").read_text(encoding="utf-8"))
        self.assertIn(
            old, [f.read_bytes() for f in (self.folder / "danmaku-history").glob("*.xml")]
        )
        api.streams.assert_not_called()
        api.danmaku.side_effect = lambda cid: xml(cid).replace("新版".encode(), "另一版".encode())
        refresh_danmaku(api, self.m.library, BV, ("ass",), Mock())
        part = json.loads((self.folder / "parts.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(playback_track(self.folder, part)["format"], "ASS")
        self.assertIn("另一版弹幕1", (self.folder / "index.html").read_text(encoding="utf-8"))

    def test_metadata_preserves_snapshot_and_history(self):
        self.apply(plan(danmaku=False, comments=False))
        api = Mock()
        stat = {"view": 200, "coin": 88, "danmaku": 65}
        api.detail.return_value = {"View": {"bvid": BV, "stat": stat, "pages": [{}]}}
        for n in (1, 6):
            stat["view"] += 1
            self.advance(n)
            self.assertEqual(self.m.run_updates(api)[1], 0)
        with connect(self.m.library) as db:
            self.assertEqual(
                tuple(db.execute("SELECT play_count,danmaku_count FROM videos").fetchone()),
                (100, 24),
            )
            self.assertEqual(
                [
                    tuple(row)
                    for row in db.execute(
                        "SELECT 播放量,投币数,弹幕量 FROM 视频统计历史 ORDER BY 序号"
                    )
                ],
                [(201, 88, 65), (202, 88, 65)],
            )
        api.comments.assert_not_called()
        api.danmaku.assert_not_called()

    def test_custom_creator_respects_switch_and_format(self):
        m = self.m
        with connect(m.state) as db:
            db.execute(
                "INSERT INTO reviews(uid,mid,bv,updated) VALUES(42,456,?,?)", (BV, self.origin)
            )
        m.cfg = dict(DEFAULT, creators=[SUB], danmaku_xml=False, danmaku_ass=False)
        m.schedule_reviews()
        self.assertEqual(m.review_due, self.origin + 600)
        self.assertTrue(self.current()["update_tasks"]["comments"]["paused"])
        self.assertTrue(self.current()["update_tasks"]["danmaku"]["paused"])
        self.apply(plan(comments=False))
        self.assertFalse(m.review_due)
        self.apply(plan())
        m.cfg["creators"] = [dict(SUB, custom=False)]
        m.schedule_reviews()
        self.assertFalse(m.review_due)
        self.assertFalse(self.current()["update_tasks"]["comments"]["paused"])

    def test_unavailable_video_stops_retrying_until_next_point(self):
        self.apply(plan(danmaku=False, metadata=False))
        self.advance(1)
        task = updates.due_tasks(self.m.state, self.now.return_value)[0]
        updates.finish(self.m.state, task, False)
        self.now.return_value += 300
        task = updates.due_tasks(self.m.state, self.now.return_value)[0]
        updates.finish(self.m.state, task, False)
        current = self.current()["update_tasks"]["comments"]
        self.assertEqual(
            (current["due"], current["last"], current["retry"]), (self.origin + 21600, 0, 0)
        )
