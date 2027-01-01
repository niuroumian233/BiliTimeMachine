import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from link_fixture import make_link
from test_features import sample_row

from archive import save_assets, stamp
from bili import Problem
from locations import available
from migration import inventory
from volumes import mounted_path


class CompatibilityTests(unittest.TestCase):
    def test_epoch_and_recent_timestamps_round_trip(self):
        for seconds in (0, 1, 200, 1700000000):
            with self.subTest(seconds=seconds):
                parsed = datetime.fromisoformat(stamp(seconds))
                self.assertIsNotNone(parsed.tzinfo)
                self.assertEqual(parsed.timestamp(), seconds)

    def test_redirected_assets_refuse_download_and_migration(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            folder, private = base / "视频", base / "其他资料"
            folder.mkdir()
            private.mkdir()
            make_link(folder / "assets", private)
            self.assertFalse(available(folder / "assets"))
            with self.assertRaises(Problem):
                inventory(folder)
            with patch("archive.httpx.Client") as client, self.assertRaises(Problem):
                save_assets(folder, [sample_row()], Mock())
            client.assert_not_called()
            self.assertEqual(list(private.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows volume GUIDs")
    def test_drive_change_and_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            drive = Path(temp).resolve()
            root = drive / "移动盘 A"
            root.mkdir()
            old = drive / "原盘符" / root.name
            saved = {"volume_uuid": "original", "relative": root.name}
            with patch("volumes.windows_drives", return_value=[drive]), patch(
                "volumes.windows_guid", return_value="original"
            ) as guid:
                self.assertEqual(mounted_path(old, saved), root)
                guid.return_value = "replacement"
                self.assertIsNone(mounted_path(root, saved))

    @unittest.skipUnless(os.name == "nt", "NTFS junctions")
    def test_junction_cannot_redirect_registered_library(self):
        import _winapi

        with tempfile.TemporaryDirectory() as temp:
            drive = Path(temp).resolve()
            target, alias = drive / "其他库", drive / "已登记"
            target.mkdir()
            _winapi.CreateJunction(str(target), str(alias))
            self.assertFalse(available(alias))
            saved = {"volume_uuid": "original", "relative": alias.name}
            with patch("volumes.windows_drives", return_value=[drive]), patch(
                "volumes.windows_guid", return_value="original"
            ):
                self.assertIsNone(mounted_path(alias, saved))
