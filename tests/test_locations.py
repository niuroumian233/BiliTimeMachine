import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from link_fixture import make_link
from test_features import BV, DEMO, sample_archive

from app import HOST, Handler, ThreadingHTTPServer
from archive import (
    connect,
    download_folder,
    media_directory,
    refresh_comments,
    video_folder_name,
)
from bili import Problem
from locations import rename_legacy
from monitor import Monitor, plan


class LibraryLocations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.m = Monitor(base / "原目录", base / "private")
        self.main = base / "新视频"
        self.one = base / "磁盘 A"
        self.two = base / "磁盘 B"
        for d in [self.main, self.one, self.two]:
            d.mkdir()
        self.original = sample_archive(self.m, [])
        for item in DEMO.iterdir():
            if item.name in ("parts.json", "cover.jpg") or item.suffix in (".xml", ".mp4", ".ass"):
                shutil.copyfile(item, self.original / item.name)

    def save(self, *paths):
        return self.m.action(
            "set-path", {"path": str(self.main), "old_paths": list(map(str, paths))}
        )

    def restart(self):
        self.m = Monitor(self.m.default_root, self.m.state.parent)

    def test_database_survives_removing_media_root(self):
        m = self.m
        self.assertEqual(m.library, m.state.parent / "archive.sqlite3")
        self.assertEqual(m.snapshot()["library_path"], str(m.library))
        self.assertFalse(list(m.root.glob("*.sqlite3*")))
        shutil.rmtree(m.root)
        self.restart()
        self.assertEqual(self.m.snapshot()["count"], 1)
        self.assertFalse(list(m.root.glob("*.sqlite3*")))

    def test_upgrade_from_media_directory_once(self):
        m = self.m
        old = m.root / "archive.sqlite3"
        m.library.rename(old)
        with connect(old) as db:
            db.execute("DROP VIEW 缓存记录")
            db.execute("ALTER TABLE videos DROP COLUMN storage_root")
        self.restart()
        self.assertFalse(old.exists())
        self.assertEqual(media_directory(self.m.library, BV), self.original)
        backups = list(m.state.parent.glob("Backups/before-database-move-*/archive.sqlite3"))
        self.assertEqual(len(backups), 1)
        with connect(backups[0]) as db:
            self.assertEqual(db.execute("SELECT bvid FROM videos").fetchone()[0], BV)
            self.assertNotIn(
                "storage_root", [r[1] for r in db.execute("PRAGMA table_info(videos)")]
            )
        old.write_text("用户的其他文件", encoding="utf-8")
        self.restart()
        self.assertEqual(old.read_text(encoding="utf-8"), "用户的其他文件")
        self.assertEqual(self.m.snapshot()["count"], 1)

    def test_upgrade_failure_keeps_original_and_retries(self):
        m = self.m
        old = m.root / "archive.sqlite3"
        m.library.rename(old)
        failure = patch("archive.init_library", side_effect=OSError("磁盘空间不足"))
        with failure, self.assertRaises(OSError):
            self.restart()
        self.assertTrue(old.is_file())
        self.assertFalse(m.library.exists())
        self.restart()
        self.assertEqual(self.m.snapshot()["count"], 1)

    def test_private_paths_cannot_be_cache_libraries(self):
        private = self.m.state.parent
        alias = self.main / "alias"
        make_link(alias, private)
        sub = private / "Backups"
        sub.mkdir()
        for path in (private, alias, sub, private.parent):
            with self.assertRaisesRegex(Problem, "应用数据"):
                self.save(path)
            with self.assertRaisesRegex(Problem, "应用数据"):
                self.m.action("set-path", {"path": str(path)})
        self.assertEqual(self.m.root, self.m.default_root)

    def test_directory_title_limit(self):
        self.assertEqual(video_folder_name(BV, "测试_标题"), BV + "_测试_标题")
        title = "山湖😀_" * 15
        self.assertEqual(video_folder_name(BV, title + "省略"), BV + "_" + title)
        self.assertEqual(video_folder_name(BV, "A/B:C"), BV + "_A_B_C")
        self.assertEqual(video_folder_name(BV, "😀" * 61), BV + "_" + "😀" * 60)
        partial = self.main / BV
        partial.mkdir()
        (partial / "parts.json").write_text("[]", encoding="utf-8")
        dest = download_folder(self.main, BV, title + "省略")
        self.assertEqual(dest.name, BV + "_" + title)
        self.assertTrue((dest / "parts.json").exists())

    def test_windows_filename_and_whitespace(self):
        title = '  片名\t　第一集\n  A\\B/C:D*E?F"G<H>I|J  '
        expected = BV + "_片名 第一集 A_B_C_D_E_F_G_H_I_J"
        self.assertEqual(video_folder_name(BV, title), expected)
        self.assertEqual(download_folder(self.main, BV, title).name, expected)
        self.assertEqual(video_folder_name(BV, "  \n\t　"), BV + "_未命名")
        self.assertEqual(video_folder_name(BV, "A" + " " * 80 + "B...  "), BV + "_A B")
        self.assertEqual(video_folder_name(BV, "x:*?y"), BV + "_x___y")
        self.assertEqual(video_folder_name(BV, "x" * 59 + "  y"), BV + "_" + "x" * 59)

    def test_rename_and_moved_named_archive(self):
        original_name = BV + "_山湖晨光 · 一叶轻帆穿过晨雾"
        self.assertEqual(rename_legacy(self.m.library), 1)
        self.assertEqual(rename_legacy(self.m.library), 0)
        new = media_directory(self.m.library, BV)
        self.assertEqual(new.name, original_name)
        self.assertTrue((new / "index.html").is_file())
        self.assertTrue((new / "cover.jpg").is_file())
        new.rename(self.one / original_name)
        self.assertEqual(self.save(self.one)["moved"], 1)
        with connect(self.m.library) as db:
            record = db.execute("SELECT * FROM videos").fetchone()
            self.assertEqual(record["html_path"], original_name + "/index.html")
            self.assertEqual(record["cover_path"], original_name + "/cover.jpg")
            db.execute("DELETE FROM videos")
        self.assertEqual(self.m.action("rescan-paths", {})["added"], 1)
        self.assertEqual(media_directory(self.m.library, BV), self.one / original_name)
        api = Mock()
        api.comments.return_value = ([], "已更新")
        refresh_comments(api, self.m.library, BV, 0, Mock())
        self.assertIn("已更新", (self.one / original_name / "index.html").read_text(encoding="utf-8"))

    def test_collision_is_not_overwritten(self):
        collision = self.original.with_name(BV + "_山湖晨光 · 一叶轻帆穿过晨雾")
        collision.mkdir()
        with self.assertRaises(Problem):
            rename_legacy(self.m.library)
        self.assertTrue((self.original / "index.html").is_file())
        self.assertEqual(media_directory(self.m.library, BV), self.original)
        self.assertEqual(list(collision.iterdir()), [])

    def test_relocate_restart_play_and_update(self):
        folder = self.two / BV
        self.original.rename(folder)
        self.assertEqual(self.save(self.one, self.two)["moved"], 1)
        self.restart()
        self.assertEqual(self.m.root, self.main)
        self.assertEqual(self.m.old_roots, [self.one, self.two])
        self.assertEqual(media_directory(self.m.library, BV), folder)
        self.assertEqual(self.m.snapshot()["count"], 1)
        self.assertEqual(self.m.action("rescan-paths", {})["moved"], 0)
        server = ThreadingHTTPServer((HOST, 0), Handler)
        server.monitor = self.m
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with httpx.Client(
            base_url=f"http://{HOST}:{server.server_port}", trust_env=False
        ) as client:
            self.assertEqual(
                client.get("/api/videos").json()["items"][0]["storage_root"], str(self.two)
            )
            url = "/media/" + BV + "/"
            self.assertIn("山湖晨光", client.get(url + "index.html").text)
            self.assertEqual(
                client.get(url + "cover.jpg").content, (DEMO / "cover.jpg").read_bytes()
            )
            self.assertEqual(
                client.get(url + "P001-1.xml").content, (DEMO / "P001-1.xml").read_bytes()
            )
            res = client.get(url + "P002-2.mp4", headers={"Range": "bytes=20-39"})
            self.assertEqual(res.status_code, 206)
            self.assertEqual(res.content, (DEMO / "P002-2.mp4").read_bytes()[20:40])
        api = Mock()
        api.comments.return_value = ([], "评论完整")
        refresh_comments(api, self.m.library, BV, 0, Mock())
        self.assertIn("评论完整", (folder / "index.html").read_text(encoding="utf-8"))
        self.assertEqual([p.name for p in self.main.iterdir()], [".bilitime-library.json"])
        self.assertEqual(
            plan(self.m.state, self.m.library, 1, 1, {BV: (4, "视频")}, True, ("xml",))[1][0]["bv"],
            BV,
        )
        self.assertEqual(plan(self.m.state, self.m.library, 1, 1, {BV: (4, "视频")}, True)[1], [])

    def test_offline_disks_and_removal(self):
        self.save(self.one, self.two, self.m.root)
        self.one.rmdir()
        self.restart()
        self.assertFalse(self.m.snapshot()["old_paths"][0]["available"])
        self.assertEqual(self.save(self.one, self.two, self.m.default_root)["offline"], 1)
        self.assertFalse(self.one.exists())
        self.one.mkdir()
        self.original.rename(self.one / BV)
        self.assertEqual(self.m.media_folder(BV, "index.html"), self.one / BV)
        self.save(self.two)
        self.restart()
        self.assertEqual(self.m.old_roots, [self.two])
        self.assertTrue((self.one / BV / "index.html").is_file())
        self.assertEqual(self.m.snapshot()["count"], 1)

    def test_conflicts_and_broken_copy(self):
        shutil.copytree(self.original, self.one / BV)
        self.assertEqual(self.save(self.m.root, self.one, self.two)["moved"], 0)
        self.original.rename(self.two / BV)
        (self.one / BV / "P002-2.mp4").write_bytes(b"truncated")
        report = self.m.action("rescan-paths", {})
        self.assertEqual(report["skipped"], 1)
        self.assertEqual(report["moved"], 1)
        self.assertEqual(media_directory(self.m.library, BV), self.two / BV)
        self.assertEqual((self.one / BV / "P002-2.mp4").read_bytes(), b"truncated")

    def test_unknown_archives_new_and_legacy(self):
        self.original.rename(self.two / BV)
        for source in ("metadata", "Bili时光机", "拾藏"):
            if source == "拾藏":
                page = self.two / BV / "index.html"
                page.write_text(
                    page.read_text(encoding="utf-8").replace(" · Bili时光机</title>", " · 拾藏</title>"),
                    encoding="utf-8",
                )
            if source == "Bili时光机":
                (self.two / BV / "shicang.json").unlink()
            with connect(self.m.library) as db:
                db.execute("DELETE FROM videos")
            self.assertEqual(self.save(self.one, self.two)["added"], 1)
            with connect(self.m.library) as db:
                item = db.execute("SELECT * FROM videos").fetchone()
            self.assertEqual(item["uploader_uid"], 456)
            self.assertEqual(item["uploader_name"], "Bili时光机演示")
            self.assertEqual(item["title"], "山湖晨光 · 一叶轻帆穿过晨雾")
            self.assertEqual(item["storage_root"], str(self.two))
            self.assertEqual(item["play_count"], 100)
            self.assertEqual(len(json.loads(item["parts_json"])), 2)

    def test_invalid_settings_and_symlinks(self):
        self.save(self.m.root, self.one)
        for paths in [
            [self.one, self.one],
            [self.main],
            [self.two / "none"],
            [self.original],
            ["relative"],
        ]:
            with self.assertRaises(Problem):
                self.save(*paths)
            self.assertEqual(self.m.old_roots, [self.m.default_root, self.one])
        self.original.rename(self.two / BV)
        make_link(self.one / BV, self.two / BV)
        self.assertEqual(self.save(self.one)["moved"], 0)
        self.assertEqual(self.save(self.one, self.two)["moved"], 1)
