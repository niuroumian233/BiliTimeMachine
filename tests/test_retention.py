import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from test_features import BV, sample_archive, sample_row

from archive import cache, connect, refresh_comments
from bili import Partial, Problem
from monitor import DEFAULT, Monitor
from replies import merge_comments


def reply(rid, parent=0, text=None):
    return {
        "id": rid,
        "parent": parent,
        "name": "用户",
        "uid": 123,
        "time": 100 + int(rid),
        "likes": 0,
        "text": text or f"评论 {rid}",
    }


class RetentionTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        self.m = Monitor(root / "data", root / "private")
        self.api = Mock()
        self.a = reply(1)
        self.b = reply(2, 1)
        self.folder = sample_archive(self.m, [self.a, self.b])
        self.current = self.folder / "comments.json"
        self.backup = self.folder / "comments.initial.json"

    def update(self, rows, note="成功", limit=0):
        self.api.comments.return_value = (rows, note)
        refresh_comments(self.api, self.m.library, BV, limit, Mock())
        return json.loads(self.current.read_text(encoding="utf-8"))

    def test_multiple_rounds_and_reappearance(self):
        original = self.current.read_bytes()
        self.update([reply(3), self.a, reply(4, 1)])
        second = self.update([reply(5)], "已达到设置的评论上限", 1)
        self.assertEqual([r["id"] for r in second], [5, 3, 1, 4, 2])
        self.assertEqual(sum("retained_since" in r for r in second), 4)
        self.assertEqual(self.backup.read_bytes(), original)
        html = (self.folder / "index.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("历史留存 · 本次未获取"), 4)
        self.assertIn("评论 4", html)
        with connect(self.m.library) as db:
            self.assertEqual(
                [
                    tuple(r)
                    for r in db.execute(
                        "SELECT 已保存评论数,本次获取数,历史留存数 FROM 评论更新历史 ORDER BY 序号"
                    )
                ],
                [(4, 3, 1), (5, 1, 4)],
            )
        third = self.update([self.a, dict(self.b, likes=10), reply(5)])
        self.assertEqual(len(third), 5)
        self.assertEqual(third[1]["likes"], 10)
        self.assertNotIn("retained_since", third[1])
        self.assertEqual(self.backup.read_bytes(), original)

    def test_restore_legacy_initial_and_keep_assets(self):
        r = sample_row()
        r["assets"] = {r["pictures"][0]: "assets/" + "9" * 64 + ".jpg"}
        r["id"] = 80
        self.backup.write_text(json.dumps([r]), encoding="utf-8")
        first = self.update([self.a])
        old = next(row for row in first if row["id"] == 80)
        self.assertEqual(old["assets"], r["assets"])
        self.assertEqual(old["medal"], r["medal"])
        html = (self.folder / "index.html").read_text(encoding="utf-8")
        self.assertIn("9" * 64 + ".jpg", html)
        self.assertIn("山湖 · 17", html)
        self.assertIn("space.bilibili.com/88", html)
        self.assertEqual(len(self.update([self.a])), 3)

    def test_body_replacement_preserves_each_version_only_once(self):
        self.update([reply(1, text="第二次 <文本>")])
        self.update([reply(1, text="该评论已删除")])
        out = self.update([reply(1, text="该评论已删除")])
        self.assertEqual(
            [r["text"] for r in out[0]["previous_versions"]], ["评论 1", "第二次 <文本>"]
        )
        html = (self.folder / "index.html").read_text(encoding="utf-8")
        self.assertIn("查看原有内容", html)
        self.assertIn("第二次 &lt;文本&gt;", html)
        self.assertNotIn("第二次 <文本>", html)
        self.assertEqual(len(out), 2)

    def test_cannot_empty_known_thread_on_api_failure(self):
        original = self.current.read_bytes()
        for rows, note in [([], "成功"), ([reply(3)], "评论区已关闭或不可见")]:
            with self.assertRaises(Problem):
                self.update(rows, note)
            self.assertEqual(self.current.read_bytes(), original)
        self.api.comments.side_effect = Partial([reply(3)], "中断")
        with self.assertRaises(Problem):
            self.update([])
        self.assertEqual(self.current.read_bytes(), original)

    def test_partial_retry_keeps_earlier_rows_when_smaller(self):
        with connect(self.m.library) as db:
            db.execute("UPDATE videos SET comments_pending=1")
        self.api.view.return_value = {"stat": {"reply": 4}}
        self.api.comments.side_effect = [Partial([reply(3)], "中断"), ([reply(4)], "完整")]
        cfg = dict(DEFAULT, danmaku_xml=False, danmaku_ass=False)
        for size in (3, 4):
            cache(self.api, BV, self.m.root, self.m.library, cfg, Mock())
            self.assertEqual(len(json.loads(self.current.read_text(encoding="utf-8"))), size)
        with connect(self.m.library) as db:
            self.assertEqual(
                tuple(db.execute("SELECT comment_count,comments_pending FROM videos").fetchone()),
                (4, 0),
            )

    def test_mixed_ids_and_unknown_parent(self):
        items = merge_comments([reply(1), reply(2, "1"), reply(3, 7)], [reply("1")], "T1")
        self.assertEqual([r["id"] for r in items], ["1", 2, 3])
        again = merge_comments(items, [reply(1)], "T2")
        self.assertEqual(again[1]["retained_since"], "T1")

    def test_damaged_local_json_not_overwritten(self):
        self.current.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.update([reply(3)])
        self.assertEqual(self.current.read_text(encoding="utf-8"), "{")
