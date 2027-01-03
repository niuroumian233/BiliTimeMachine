"""Exercise session persistence without touching the user's credential store."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bili import Problem
from monitor import Monitor, SERVICE


class Credentials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = Path(tmp.name) / "media", Path(tmp.name) / "state"
        mock = patch("monitor.Keyring")
        self.ring = mock.start().return_value
        self.addCleanup(mock.stop)
        self.items = {}
        self.ring.set_password.side_effect = lambda s, a, v: self.items.update({(s, a): v})
        self.ring.get_password.side_effect = lambda s, a: self.items.get((s, a))
        self.ring.delete_password.side_effect = lambda s, a: self.items.pop((s, a))
        self.m = Monitor(*self.paths)
        self.user = {"uid": 13, "name": "test"}
        self.jar = {"SESSDATA": "fake-for-local-tests"}
        mac = patch("monitor.sys.platform", "darwin")
        mac.start()
        self.addCleanup(mac.stop)

    def test_unreadable_legacy_item_does_not_block_qr_login(self):
        self.m.user = self.user
        self.m.store()
        self.items[SERVICE, "session"] = "legacy"
        def read(s, a):
            if a == "session":
                raise RuntimeError(-25293, "sensitive-text")
            return self.items.get((s, a))

        self.ring.get_password.side_effect = read
        m = Monitor(*self.paths)
        self.assertIsNone(m.user)
        self.assertIn("-25293", m.snapshot()["login_warning"])
        self.assertNotIn(b"sensitive-text", m.state.read_bytes())
        with patch("monitor.Bili") as api, patch("monitor.poll_qr", return_value=("ok", self.jar)):
            api.return_value.account.return_value = self.user
            m.key = "qr"
            self.assertEqual(m.action("poll", {}), {"state": "ok"})
        self.ring.delete_password.assert_not_called()
        self.assertRegex(m.credential_account, r"^session-[0-9a-f]{32}$")
        self.assertNotIn(m.credential_account, json.dumps(m.snapshot()))
        self.assertNotIn(b"fake-for-local-tests", m.state.read_bytes())
        self.assertFalse(m.snapshot()["login_warning"])
        restored = Monitor(*self.paths)
        self.assertEqual(restored.jar, self.jar)
        restored.action("logout", {})
        self.assertEqual(self.items, {(SERVICE, "session"): "legacy"})
        self.assertIsNone(Monitor(*self.paths).user)

    def test_verify_failure_rolls_back(self):
        self.m.save_login(self.user, self.jar)
        old = self.items.copy()
        self.ring.get_password.side_effect = None
        self.ring.get_password.return_value = "unexpected"
        with self.assertRaisesRegex(Problem, "验证"):
            self.m.save_login(self.user, {"SESSDATA": "new"})
        self.assertEqual(self.items, old)
        self.assertEqual(self.m.jar, self.jar)

    def test_database_failure_removes_only_new_item(self):
        self.m.save_login(self.user, self.jar)
        old = self.items.copy()
        with patch.object(self.m, "store", side_effect=OSError("full")):
            with self.assertRaisesRegex(Problem, "数据库"):
                self.m.save_login({"uid": 17, "name": "other"}, {"SESSDATA": "new"})
        self.assertEqual(self.items, old)
        self.assertEqual(self.m.user, self.user)
        self.assertEqual(Monitor(*self.paths).jar, self.jar)

    def test_denied_write_keeps_last_session_and_redacts_errors(self):
        self.m.save_login(self.user, self.jar)
        self.ring.set_password.side_effect = RuntimeError(-25308, "sensitive-text")
        with self.assertRaisesRegex(Problem, "-25308") as err:
            self.m.save_login(self.user, {"SESSDATA": "new"})
        self.assertNotIn("sensitive-text", str(err.exception))
        self.assertEqual(Monitor(*self.paths).jar, self.jar)
        self.ring.delete_password.assert_not_called()

    def test_verified_replacement_cleans_up_previous_item(self):
        self.m.save_login(self.user, self.jar)
        old = self.m.credential_account
        self.m.save_login(self.user, {"SESSDATA": "new"})
        self.assertNotEqual(old, self.m.credential_account)
        self.assertNotIn((SERVICE, old), self.items)
        self.assertEqual(Monitor(*self.paths).jar, {"SESSDATA": "new"})

    def test_windows_uses_original_account(self):
        with patch("monitor.sys.platform", "win32"):
            self.m.save_login(self.user, self.jar)
            self.assertEqual(self.items, {(SERVICE, "session"): json.dumps(self.jar)})
            Monitor(*self.paths).action("logout", {})
            self.assertFalse(self.items)
