import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from test_features import BV, DEMO, FOLDERS, sample_archive, sample_row

from archive import (
    SCHEMA,
    connect,
    enrich,
    init_library,
    refresh_comments,
    update_metadata,
    verify_video,
)
from bili import Problem
from monitor import DEFAULT, Monitor
from volumes import mounted_path


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.monitor = Monitor(self.base / "media", self.base / "state")
        self.db = self.monitor.library
        self.folder = sample_archive(self.monitor, [])
        for file in DEMO.iterdir():
            if file.name == "parts.json" or file.suffix == ".mp4":
                shutil.copyfile(file, self.folder / file.name)
        self.api = Mock()
        self.data = {
            "View": {
                "bvid": BV,
                "pages": [{}],
                "duration": 90,
                "tname": "旅行",
                "copyright": 1,
                "state": 0,
                "stat": {"reply": 9, "like": 33, "coin": 0, "share": 8, "favorite": 4, "view": 300},
            },
            "Card": {
                "card": {
                    "mid": "456",
                    "sign": "爱好 <山川>",
                    "face": "https://i0.hdslb.com/avatar.jpg",
                },
                "follower": 234,
            },
            "Tags": [{"tag_name": "山湖"}, {"tag_name": "晨光"}],
        }
        self.api.detail.return_value = self.data

    def row(self):
        with connect(self.db) as db:
            return dict(db.execute("SELECT * FROM videos").fetchone())

    def test_upgrade_keeps_old_observations(self):
        path = self.base / "legacy.sqlite3"
        with connect(path) as db:
            db.executescript(SCHEMA)
            db.execute(
                """INSERT INTO videos(bvid,aid,title,uploader_uid,uploader_name,published_at,uploaded_at,cached_at,
            favorite_folder,storage_root,comments_pending,comment_count,play_count) VALUES(?,2,'测试',7,'up','a','b','c','d','e',0,8,20)""",
                (BV,),
            )
        init_library(path)
        init_library(path)
        with connect(path) as db:
            row = db.execute("SELECT * FROM 缓存记录").fetchone()
            self.assertEqual(row["缓存时播放量"], 20)
            self.assertIsNone(row["缓存时投币数"])
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT 更新时间,已保存评论数 FROM 评论更新历史")],
                [(None, 8)],
            )
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    @patch("archive.fetch_picture", return_value=(DEMO / "cover.jpg").read_bytes())
    def test_metadata_refresh_preserves_first_snapshot_and_local_avatar(self, pic):
        m = self.row()
        enrich(self.api, m, self.folder, self.data["View"])
        self.assertEqual(
            [
                m[k]
                for k in (
                    "like_count",
                    "coin_count",
                    "share_count",
                    "favorite_count",
                    "reply_count",
                    "uploader_followers",
                )
            ],
            [33, 0, 8, 4, 9, 234],
        )
        self.assertTrue((self.folder / m["uploader_avatar"]).is_file())
        self.data["View"]["stat"]["like"] = 88
        self.data["Card"]["follower"] = 450
        update_metadata(self.api, self.db, m)
        v = self.row()
        self.assertEqual(v["like_count"], 33)
        self.assertEqual(v["uploader_followers"], 234)
        self.assertEqual(json.loads(v["latest_json"])["like"], 88)
        self.assertEqual(v["category"], "旅行")
        self.assertEqual(json.loads(v["tags_json"]), ["山湖", "晨光"])
        pic.assert_called_once()

    def test_initial_engagement_fills_missing_counts_without_replacing_zero(self):
        item = self.row()
        self.data["View"]["stat"].update(coin=54, favorite=87)
        initial = {"stat": {"view": 100, "danmaku": 24, "reply": 0, "coin": -1}}
        enrich(self.api, item, None, initial)
        self.assertEqual((item["favorite_count"], item["coin_count"], item["reply_count"]), (87, 54, 0))
        self.data["View"]["stat"].update(coin=70, favorite=96)
        enrich(self.api, item, None)
        self.assertEqual((item["favorite_count"], item["coin_count"]), (87, 54))
        latest = json.loads(item["latest_json"])
        self.assertEqual((latest["favorite"], latest["coin"]), (96, 70))

    def test_availability_does_not_treat_network_error_as_deletion(self):
        for state, status in [(-100, "已删除"), (-50, "仅自己可见"), (0, "可访问")]:
            self.data["View"]["state"] = state
            self.data["Card"] = {}
            self.assertEqual(update_metadata(self.api, self.db, self.row()), status)
        self.api.detail.side_effect = Problem("不可见", 62002)
        self.assertEqual(update_metadata(self.api, self.db, self.row()), "不可见")
        self.api.detail.side_effect = httpx.ConnectError("offline")
        with self.assertRaises(httpx.ConnectError):
            update_metadata(self.api, self.db, self.row())
        self.assertEqual(self.row()["video_status"], "不可见")
        self.assertIsNone(self.row()["like_count"])

    def test_same_size_damage_keeps_baseline(self):
        self.assertEqual(verify_video(self.db, self.row(), Mock()), "已建立基准")
        before = self.row()["parts_json"]
        self.assertEqual(verify_video(self.db, self.row(), Mock()), "校验通过")
        file = self.folder / "P002-2.mp4"
        with file.open("r+b") as stream:
            b = stream.read(1)[0]
            stream.seek(0)
            stream.write(bytes([b ^ 1]))
        with self.assertRaisesRegex(Problem, "P2 校验不符"):
            verify_video(self.db, self.row(), Mock())
        self.assertEqual(self.row()["parts_json"], before)
        self.assertEqual(json.loads((self.folder / "parts.json").read_text(encoding="utf-8")), json.loads(before))
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM 分P校验 WHERE length(SHA256)=64").fetchone()[0], 2
            )

    def test_comment_history_and_portability(self):
        self.data["Card"] = {}
        self.api.comments.return_value = ([sample_row()], "已缓存")
        with patch("archive.with_assets", return_value="已保存"):
            for _ in range(2):
                refresh_comments(self.api, self.db, BV, 0, Mock())
        with connect(self.db) as db:
            records = db.execute("SELECT * FROM 评论更新历史").fetchall()
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]["平台评论总数"], 9)
            self.assertEqual(records[1]["评论获赞合计"], 4)
            self.assertTrue(records[1]["更新时间"])
            db.execute("DELETE FROM videos")
        self.assertEqual(self.monitor.locate()["added"], 1)
        self.assertEqual(len(json.loads(self.row()["history_json"])), 2)
        self.assertEqual(self.row()["duration"], 90)

    def test_memberships_after_cache_and_failed_scan(self):
        m = self.monitor
        m.cfg = dict(DEFAULT, folders=FOLDERS)
        self.api.account.return_value = m.user = {"uid": 8}
        self.api.folders.return_value = FOLDERS
        self.api.favorites.return_value = {BV: (20, "video")}
        self.data["Card"] = {}
        with patch("monitor.cache") as download:
            m.scan(self.api)
            self.api.favorites.side_effect = [{}, Problem("未读到数据")]
            m.scan(self.api)
            download.assert_not_called()
        with connect(self.db) as db:
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT fid,active FROM video_folders ORDER BY fid")],
                [(1, 0), (2, 1)],
            )

    def test_reconnect_using_volume_id(self):
        m = self.monitor
        disk = self.base / "移动盘"
        disk.mkdir()
        new = self.base / "移动盘 1"
        self.folder.rename(disk / BV)
        info = {"volume_name": "移动盘", "volume_uuid": "ID", "relative": "."}
        with patch("monitor.volume", return_value=info):
            m.action("set-path", {"path": str(m.root), "old_paths": [str(disk)]})
            disk.rename(new)
            with patch(
                "monitor.mounted_path", side_effect=lambda path, v: new if path == disk else path
            ):
                self.assertEqual(m.locate()["moved"], 1)
        self.assertEqual(m.old_roots, [new])
        self.assertEqual(self.row()["storage_root"], str(new))
        with patch(
            "volumes.disk_info", return_value={"VolumeUUID": "wrong", "MountPoint": str(new)}
        ):
            self.assertIsNone(mounted_path(disk, info))

    def test_worker_offline_and_guards(self):
        m = self.monitor
        with self.assertRaises(Problem):
            m.action("verify", {})
        with patch("monitor.threading.Thread"), patch("monitor.Bili") as api:
            m.action("verify", {"all": True})
            with self.assertRaises(Problem):
                m.action("metadata", {"all": True})
            m.maintain("verify", None)
            api.assert_not_called()
        self.assertFalse(m.busy)
        self.assertIn("完成 1 个", m.maintenance_result)

    def test_all_memberships_without_downloading_unselected_folders(self):
        from archive import record_memberships
        from bili import Bili
        from inventory import sync_folders

        api = Bili({})
        self.addCleanup(api.close)
        api.uid = 123
        api.get = Mock(
            return_value={
                "count": 2,
                "list": [
                    {"id": 4, "title": "四", "fav_state": 1},
                    {"id": 5, "title": "五", "fav_state": 1},
                ],
            }
        )
        record_memberships(api, self.db, self.row())
        self.assertEqual(api.get.call_args.kwargs["rid"], 1)
        api.get.return_value["list"][1]["fav_state"] = 0
        record_memberships(api, self.db, self.row())
        api.get.return_value["list"] = []
        record_memberships(api, self.db, self.row())
        with connect(self.db) as db:
            sync_folders(db, 123, {5: ("五", "2020-01-01T01:00:00", {BV: (0, "")})})
            self.assertEqual(
                [
                    tuple(r)
                    for r in db.execute("SELECT name,active FROM video_folders ORDER BY fid")
                ],
                [("四", 1), ("五", 0)],
            )
