import unittest
from unittest.mock import patch

import httpx

from bili import Problem
from release import PROJECT, check_release

RELEASES = "https://github.com/example/project/releases"


class ReleaseTests(unittest.TestCase):
    def test_public_repository_and_relative_tag(self):
        self.assertEqual(PROJECT, "https://github.com/niuroumian233/BiliTimeMachine")
        reply = httpx.Response(302, headers={"location": "/niuroumian233/BiliTimeMachine/releases/tag/v2.1.0"})
        with patch("release.httpx.get", return_value=reply) as get, patch("release.VERSION", "1.1.1"):
            self.assertEqual(check_release(), {"latest": "2.1.0", "available": True})
            self.assertEqual(get.call_args.args, (PROJECT + "/releases/latest",))

    @patch("release.RELEASES", "")
    @patch("release.httpx.get")
    def test_unpublished_build_stays_local(self, get):
        with self.assertRaisesRegex(Problem, "尚未关联"):
            check_release()
        get.assert_not_called()

    @patch("release.RELEASES", RELEASES)
    @patch("release.VERSION", "1.9.2")
    def test_release_versions_and_no_release(self):
        for suffix, latest, newer in (
            ("/tag/v1.10.0", "1.10.0", True),
            ("/tag/1.9.2", "1.9.2", False),
            ("/tag/v1.8.10", "1.8.10", False),
            ("", None, False),
        ):
            reply = httpx.Response(302, headers={"Location": RELEASES + suffix})
            with self.subTest(suffix=suffix), patch("release.httpx.get", return_value=reply) as get:
                self.assertEqual(check_release(), {"latest": latest, "available": newer})
                get.assert_called_once_with(
                    RELEASES + "/latest",
                    headers={"User-Agent": "BiliTimeMachine"},
                    follow_redirects=False,
                    timeout=8,
                )

    @patch("release.RELEASES", RELEASES)
    def test_unexpected_responses(self):
        for response in (
            httpx.Response(302),
            httpx.Response(403),
            httpx.Response(302, headers={"location": "https://example.org/tag/v9.0.0"}),
            httpx.Response(302, headers={"location": RELEASES + "/tag/v2.0.0-beta"}),
            httpx.Response(404),
            httpx.Response(429),
            httpx.Response(200),
        ):
            with patch("release.httpx.get", return_value=response), self.assertRaises(Problem):
                check_release()
        with (
            patch("release.httpx.get", side_effect=httpx.ConnectTimeout("timeout")),
            self.assertRaisesRegex(Problem, "无法连接"),
        ):
            check_release()
