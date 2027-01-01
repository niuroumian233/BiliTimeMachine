import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from link_fixture import make_link
from test_features import BV, DEMO, OLD, sample_archive

import migration
from archive import connect, media_directory
from bili import Problem
from monitor import Monitor, Stopped
from replies import comment_row, render_comment


def archive_fixture(m, second):
    first = sample_archive(m, [])
    for f in DEMO.iterdir():
        if f.suffix in {".mp4", ".xml", ".ass"} or f.name in ("parts.json", "cover.jpg"):
            shutil.copyfile(f, first / f.name)
    (first / "assets").mkdir()
    (first / "assets" / "nested.txt").write_text("附件", encoding="utf-8")
    other = second / OLD
    shutil.copytree(first, other)
    meta = other / "shicang.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    data.update(bvid=OLD, aid=123)
    meta.write_text(json.dumps(data), encoding="utf-8")
    m.action("set-path", {"path": str(m.root), "old_paths": [str(second)]})
    # A newly imported secondary is read-only until explicitly taken over.
    m.action("library", {"path": str(second), "op": "write"})
    return first, other


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.dest = self.base / "目标"
        self.secondary = self.base / "旧缓存库"
        self.dest.mkdir()
        self.secondary.mkdir()
        self.m = Monitor(self.base / "主缓存库", self.base / "state")
        self.main = self.m.root
        self.first, self.second = archive_fixture(self.m, self.secondary)
        self.payload = {
            "sources": [str(self.main), str(self.secondary)],
            "target": str(self.dest),
            "merge": True,
        }

    def move(self):
        preview = self.m.action("preview-move", self.payload)
        with patch("monitor.threading.Thread") as thread:
            self.m.action("move-libraries", {"token": preview["token"]})
            self.assertTrue(self.m.busy)
            self.m.move_libraries(*thread.call_args.kwargs["args"])
        self.assertFalse(self.m.busy)
        self.assertIn("迁移完成", self.m.move_result)
        return preview

    def test_no_move_into_database_directory(self):
        for merge in [True, False]:
            payload = dict(self.payload, target=str(self.m.state.parent), merge=merge)
            with self.assertRaisesRegex(Problem, "应用数据"):
                self.m.action("preview-move", payload)

    def test_merge_and_reopen(self):
        extra = self.main / "other.txt"
        extra.write_text("保留", encoding="utf-8")
        preview = self.move()
        self.assertEqual(preview["count"], 2)
        self.assertTrue(extra.exists())
        self.assertFalse(self.first.exists())
        self.assertFalse(self.second.exists())
        loaded = Monitor(self.main, self.m.state.parent)
        self.assertEqual(loaded.root, self.dest)
        self.assertEqual(loaded.library, loaded.state.parent / "archive.sqlite3")
        self.assertEqual(loaded.old_roots, [])
        for bv in (BV, OLD):
            path = media_directory(loaded.library, bv)
            self.assertEqual(path, self.dest / bv)
            self.assertEqual((path / "assets" / "nested.txt").read_text(encoding="utf-8"), "附件")
            self.assertEqual((path / "P001-1.mp4").read_bytes(), (DEMO / "P001-1.mp4").read_bytes())
        with connect(loaded.state) as db:
            self.assertEqual(db.execute("select count(*) from video_plans").fetchone()[0], 2)

    def test_keep_separate_and_existing_target_name(self):
        self.payload["merge"] = False
        (self.dest / self.main.name).mkdir()
        self.move()
        self.assertEqual(self.m.root, self.dest / (self.main.name + " (2)"))
        self.assertTrue((self.m.root / BV / "parts.json").exists())
        self.assertEqual(self.m.old_roots, [self.dest / self.secondary.name])
        self.assertTrue((self.m.old_roots[0] / OLD / "index.html").exists())

    def test_secondary_only_and_cross_device_copy(self):
        self.payload["sources"] = [str(self.secondary)]
        with patch("migration.os.link", side_effect=OSError("EXDEV")):
            self.move()
        self.assertEqual(self.m.root, self.main)
        self.assertEqual(self.m.old_roots, [self.dest])
        self.assertTrue(self.first.is_dir())
        self.assertFalse(self.second.exists())
        self.assertEqual(
            (self.dest / OLD / "P002-2.mp4").read_bytes(), (DEMO / "P002-2.mp4").read_bytes()
        )

    def test_merge_into_existing_primary(self):
        self.payload.update(sources=[str(self.secondary)], target=str(self.main))
        self.move()
        self.assertEqual(self.m.old_roots, [])
        self.assertTrue((self.main / OLD / "index.html").exists())
        self.assertTrue(self.first.exists())

    def test_reject_conflicts_nested_target_and_symlinks(self):
        (self.dest / BV).mkdir()
        with self.assertRaisesRegex(Problem, "重复"):
            self.m.action("preview-move", self.payload)
        (self.dest / BV).rmdir()
        with self.assertRaises(Problem):
            self.m.action("preview-move", dict(self.payload, target=str(self.first / "assets")))
        make_link(self.first / "assets" / "bad", self.m.library)
        with self.assertRaises(Problem):
            self.m.action("preview-move", self.payload)
        self.assertTrue(self.first.is_dir())

    def test_preview_cancel_rollback_and_changed_folder(self):
        with self.assertRaises(Problem):
            self.m.action("move-libraries", {"token": ""})
        token = self.m.action("preview-move", self.payload)["token"]
        (self.first / "new.txt").write_text("添加内容", encoding="utf-8")
        with self.assertRaisesRegex(Problem, "变化"):
            migration.execute(self.m, self.payload, token)
        token = self.m.action("preview-move", self.payload)["token"]
        with patch("migration.commit", side_effect=OSError("mock")), self.assertRaises(OSError):
            migration.execute(self.m, self.payload, token)
        self.assertTrue(self.first.exists())
        self.assertFalse(list(self.dest.iterdir()))
        self.m.cancel.set()
        with self.assertRaises(Stopped):
            migration.execute(self.m, self.payload, token)
        self.assertEqual(media_directory(self.m.library, BV), self.first)
        self.assertTrue(self.second.exists())
        self.assertFalse(list(self.dest.iterdir()))

    def test_failed_cross_device_verification(self):
        with connect(self.m.library) as db:
            parts = json.loads(
                db.execute("select parts_json from videos where bvid=?", (BV,)).fetchone()[0]
            )
            parts[0]["sha256"] = "0" * 64
            db.execute("update videos set parts_json=? where bvid=?", (json.dumps(parts), BV))
        token = self.m.action("preview-move", self.payload)["token"]
        with (
            patch("migration.os.link", side_effect=OSError("EXDEV")),
            self.assertRaisesRegex(Problem, "校验不符"),
        ):
            migration.execute(self.m, self.payload, token)
        self.assertFalse(list(self.dest.iterdir()))
        self.assertEqual(media_directory(self.m.library, BV), self.first)

    def test_lost_target_keeps_source_after_commit(self):
        original = migration.commit

        def disconnect(*args):
            original(*args)
            self.dest.rename(self.base / "断开")

        with patch("migration.commit", side_effect=disconnect):
            self.move()
        self.assertIn("未完全清理", self.m.move_result)
        self.assertTrue(self.first.exists())
        self.assertTrue(self.second.exists())

    def test_rollback_sqlite_transaction(self):
        token = self.m.action("preview-move", self.payload)["token"]
        with (
            patch.object(self.m, "settings_value", side_effect=OSError("full")),
            self.assertRaises(OSError),
        ):
            migration.execute(self.m, self.payload, token)
        self.assertEqual(media_directory(self.m.library, BV), self.first)
        self.assertTrue(self.first.exists())
        self.assertFalse(list(self.dest.iterdir()))


class CommentLinks(unittest.TestCase):
    def render(self, text, jump=None):
        row = comment_row(
            {"rpid": 123, "ctime": 20, "content": {"message": text, "jump_url": jump}}, 0
        )
        return render_comment(json.loads(json.dumps(row)), "今天")

    def test_timestamps_and_urls(self):
        html = self.render(
            "空降：2:25 01：02：03，00:78 02:78:05 https://www.bilibili.com/video/BV1a23456789/?p=2&t=37。"
        )
        self.assertEqual(html.count('class="time-link"'), 2)
        self.assertIn('data-seconds="145"', html)
        self.assertIn('data-seconds="3723"', html)
        self.assertEqual(html.count('class="video-link"'), 1)
        self.assertIn('href="https://www.bilibili.com/video/BV1a23456789/?p=2&amp;t=37"', html)

    def test_bare_ids_and_short_links(self):
        html = self.render(
            "看这里BV1a23456789、av233、b23.tv/abc123、https://example.org/watch?t=1:23"
        )
        self.assertEqual(html.count('class="video-link"'), 4)
        self.assertNotIn("data-seconds", html)
        self.assertIn('href="https://www.bilibili.com/video/av233/"', html)

    def test_api_label_and_safe_urls(self):
        html = self.render(
            "这里是短片 和 https://b23.tv/X",
            {
                "短片": {
                    "pc_url": "https://www.bilibili.com/video/BV1a23456789/",
                    "title": "<片名>",
                },
                "https://b23.tv/X": {"title": "飞鸟"},
            },
        )
        self.assertIn("飞鸟</a>", html)
        self.assertIn("&lt;片名&gt;</a>", html)
        self.assertEqual(html.count('rel="noopener noreferrer"'), 2)
        html = self.render("危险", {"危险": {"pc_url": "javascript:alert(1)", "title": "<img>"}})
        self.assertNotIn("javascript", html)
        self.assertNotIn("<img", html)
