import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from link_fixture import make_link
from test_features import BV, OLD
from test_migration import archive_fixture

from archive import connect
from bili import Problem
from monitor import Monitor, plan
from subscriptions import creator_jobs


class CacheRemovalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.trash = base / "模拟废纸篓"
        self.trash.mkdir()
        other = base / "旧库"
        other.mkdir()
        self.m = Monitor(base / "主库", base / "应用数据")
        self.first, self.second = archive_fixture(self.m, other)
        for folder in (self.first, self.second):
            (folder / "assets" / "nested.txt").unlink()
        fake = patch("removal.trash", side_effect=lambda p: p.rename(self.trash / p.name))
        self.move = fake.start()
        self.addCleanup(fake.stop)

    def preview(self, *ids):
        return self.m.action("preview-delete", {"bvids": list(ids)})

    def delete(self, preview, **options):
        return self.m.action("delete-caches", {"token": preview["token"], **options})

    def exclusions(self):
        with connect(self.m.state) as db:
            return {row[0] for row in db.execute("SELECT bv FROM cache_exclusions")}

    def test_multi_root_batch_cleanup_and_recovery(self):
        m = self.m
        videos = {BV: (1, "一个"), OLD: (2, "另一个")}
        plan(m.state, m.library, 42, 11, videos, True)
        with connect(m.state) as db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES (42,11,?,'待重试','')", (BV,))
            db.execute("INSERT INTO reviews(uid,mid,bv) VALUES(42,1,?)", (OLD,))
        with connect(m.library) as db:
            db.execute("INSERT INTO video_folders VALUES(?,42,11,'测试',1,'x',1)", (BV,))
        preview = self.preview(BV, OLD, BV)
        self.assertEqual(preview["skipped"], [])
        self.assertEqual([p["bvid"] for p in preview["items"]], [BV, OLD])
        self.assertTrue(preview["items"][0]["size"] > 0)
        self.assertEqual(m.snapshot()["count"], 2)
        self.move.assert_not_called()
        result = self.delete(preview)
        self.assertEqual(result, {"removed": [BV, OLD], "failed": []})
        self.assertEqual(self.exclusions(), {BV, OLD})
        self.assertEqual(m.snapshot()["count"], 0)
        with connect(m.library) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM video_folders").fetchone()[0], 0)
        with connect(m.state) as db:
            for t in ("jobs", "reviews", "video_plans", "update_tasks"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0], 0)
        with self.assertRaises(Problem):
            self.delete(preview)
        m = Monitor(m.default_root, m.state.parent)
        self.assertEqual(plan(m.state, m.library, 42, 11, videos, True)[1], [])
        videos[BV] = (3, "重新收藏")
        jobs = plan(m.state, m.library, 42, 11, videos, True)[1]
        self.assertEqual(jobs, [])
        self.assertEqual(plan(m.state, m.library, 42, 22, videos, True)[1], [])
        api = Mock()
        api.uploads.side_effect = [({}, "作者"), (videos, "作者")]
        for _ in range(2):
            self.assertEqual(creator_jobs(m.state, api, 42, 123, Mock())[1], [])
        (self.trash / OLD).rename(self.second)
        self.assertEqual(m.action("rescan-paths", {})["added"], 1)

    def test_unchecked_follows_normal_scan_rules(self):
        m = self.m
        videos = {BV: (1, "已收藏"), OLD: (2, "已收藏")}
        plan(m.state, m.library, 42, 11, videos, True)
        self.delete(self.preview(BV), never_cache=False)
        self.delete(self.preview(OLD), never_cache=True)
        self.assertEqual(self.exclusions(), {OLD})
        self.assertEqual(plan(m.state, m.library, 42, 11, videos, False)[1], [])
        jobs = plan(m.state, m.library, 42, 11, videos, True)[1]
        self.assertEqual([r["bv"] for r in jobs], [BV])
        (self.trash / OLD).rename(self.second)
        m.action("rescan-paths", {})
        self.delete(self.preview(OLD), never_cache=False)
        self.assertEqual(self.exclusions(), set())

    def test_extra_files_links_and_offline_location_are_protected(self):
        extra = self.first / "笔记.md"
        extra.write_text("私人资料", encoding="utf-8")
        self.second.rename(self.trash / OLD)
        result = self.preview(BV, OLD)
        self.assertEqual(len(result["skipped"]), 2)
        self.assertIsNone(result["token"])
        extra.unlink()
        make_link(extra, self.m.library)
        self.assertFalse(self.preview(BV)["items"])
        self.move.assert_not_called()

    def test_changed_selection_and_partial_failure(self):
        preview = self.preview(BV, OLD)
        (self.first / "comments.json").write_text("[{}]", encoding="utf-8")
        result = self.delete(preview)
        self.assertEqual(result["removed"], [OLD])
        self.assertEqual(self.exclusions(), {OLD})
        self.assertEqual(result["failed"][0]["bvid"], BV)
        self.assertTrue(self.first.is_dir())
        self.assertFalse(self.second.exists())
        self.assertEqual(self.m.snapshot()["count"], 1)

    def test_failed_move_rolls_back_and_preserves_other_video(self):
        self.move.side_effect = PermissionError("禁止")
        result = self.delete(self.preview(BV))
        self.assertEqual(result["removed"], [])
        self.assertEqual(self.exclusions(), set())
        self.assertEqual(len(result["failed"]), 1)
        self.assertEqual(self.m.snapshot()["count"], 2)
        self.assertTrue(self.first.is_dir() and self.second.is_dir())
        with connect(self.m.state) as db:
            self.assertTrue(db.execute("SELECT * FROM video_plans WHERE bv=?", (BV,)).fetchone())

    def test_confirmation_required_and_expired(self):
        for ids in [[], ["../"], [1], [BV, "invalid"]]:
            with self.assertRaises(Problem):
                self.preview(*ids)
        with self.assertRaises(Problem):
            self.delete({"token": "not-a-preview"})
        preview = self.preview(OLD)
        with self.assertRaises(Problem):
            self.delete(preview, never_cache="false")
        self.m.busy = True
        with self.assertRaises(Problem):
            self.delete(preview)
        self.m.busy = False
        with patch("removal.time.monotonic", return_value=10**12), self.assertRaises(Problem):
            self.delete(preview)
        self.move.assert_not_called()
