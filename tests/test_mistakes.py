"""单元测试：个人错题本数据存储与管理层。"""
import unittest
import tempfile
import shutil
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from mistakes import MistakeBook, is_mistake_id


class TestMistakeBook(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.book = MistakeBook(self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_is_mistake_id(self):
        self.assertTrue(is_mistake_id("20261211-120000-abcd1234"))
        self.assertTrue(is_mistake_id("abc-123"))
        self.assertFalse(is_mistake_id(""))
        self.assertFalse(is_mistake_id(None))
        self.assertFalse(is_mistake_id(123))
        self.assertFalse(is_mistake_id("abc_123"))  # underscore not allowed
        self.assertFalse(is_mistake_id("a" * 65))  # too long

    def test_default_empty_and_summary(self):
        s = self.book.summary()
        self.assertEqual(s, {
            "total": 0,
            "unmastered": 0,
            "reviewing": 0,
            "mastered": 0,
            "autoCollect": True,
            "puzzleCount": 0,
            "masteryRate": 0
        })
        self.assertEqual(self.book.list_mistakes(), [])
        self.assertEqual(self.book.warning, "")

    def test_settings_persistence(self):
        self.assertTrue(self.book.get_settings()["autoCollect"])
        self.book.set_auto_collect(False)
        self.assertFalse(self.book.get_settings()["autoCollect"])

        # 重新加载验证持久化
        book2 = MistakeBook(self.test_dir)
        self.assertFalse(book2.get_settings()["autoCollect"])

    def test_auto_collect_behavior(self):
        # 关闭自动收录时应返回 0 且不添加
        self.book.set_auto_collect(False)
        candidates = [{
            "sourceRecordId": "rec-001",
            "ply": 10,
            "game": "go",
            "size": 9,
            "rules": "go_rules",
            "player": 1,
            "movesPrefix": [0, 1, 2],
            "badMove": 5,
            "bestMove": 6,
            "pv": [6, 7],
            "priority": 1.0,
            "hint": "test hint",
            "detail": "test detail"
        }]
        added = self.book.add_auto_mistakes(candidates)
        self.assertEqual(added, 0)
        self.assertEqual(self.book.summary()["total"], 0)

        # 开启自动收录
        self.book.set_auto_collect(True)
        added = self.book.add_auto_mistakes(candidates)
        self.assertEqual(added, 1)
        self.assertEqual(self.book.summary()["total"], 1)

        # 重复添加应被去重
        added2 = self.book.add_auto_mistakes(candidates)
        self.assertEqual(added2, 0)
        self.assertEqual(self.book.summary()["total"], 1)

    def test_delete_auto_mistake_and_dismissed_keys(self):
        candidates = [{
            "sourceRecordId": "rec-002",
            "ply": 15,
            "game": "go",
            "size": 9,
            "rules": "go_rules",
            "player": 1,
            "movesPrefix": [1, 2],
            "badMove": 3,
            "bestMove": 4,
            "pv": [4],
            "priority": 1.0,
            "hint": "",
            "detail": ""
        }]
        self.book.add_auto_mistakes(candidates)
        mistakes = self.book.list_mistakes()
        self.assertEqual(len(mistakes), 1)
        m_id = mistakes[0]["id"]

        # 删除自动错题
        res = self.book.delete_mistake(m_id)
        self.assertTrue(res)
        self.assertEqual(self.book.summary()["total"], 0)

        # 再次尝试自动收录同键候选，应因在 dismissedAutoKeys 中而被忽略
        added = self.book.add_auto_mistakes(candidates)
        self.assertEqual(added, 0)

        # 手动收录同键可重新加入并移出忽略列表
        new_entry, created = self.book.add_manual_mistake({
            "sourceRecordId": "rec-002",
            "ply": 15,
            "game": "go",
            "size": 9,
            "rules": "go_rules",
            "player": 1,
            "movesPrefix": [1, 2],
            "badMove": 3,
            "bestMove": 4,
            "pv": [4],
            "priority": 1.0,
            "hint": "manual hint",
            "detail": ""
        })
        self.assertTrue(created)
        self.assertEqual(self.book.summary()["total"], 1)
        self.assertEqual(self.book.list_mistakes()[0]["source"], "manual")

    def test_manual_mistake_update_keeps_progress(self):
        # 先添加一条手动错题并练习几次
        entry, created1 = self.book.add_manual_mistake({
            "sourceRecordId": "rec-003",
            "ply": 20,
            "game": "gomoku",
            "size": 15,
            "rules": "gomoku_rules",
            "player": 1,
            "movesPrefix": [1, 2, 3],
            "badMove": 10,
            "bestMove": 11,
            "pv": [11, 12],
            "priority": 1.0,
            "hint": "old hint",
            "detail": "old detail"
        })
        self.assertTrue(created1)
        m_id = entry["id"]

        # 进行一次正确练习
        self.book.record_attempt(m_id, passed=True)
        m_updated = self.book.get_mistake(m_id)
        self.assertEqual(m_updated["attempts"], 1)
        self.assertEqual(m_updated["correctCount"], 1)
        self.assertEqual(m_updated["streak"], 1)
        self.assertEqual(m_updated["status"], "reviewing")

        # 再次手动收录同键条目更新提示和详情
        _, created2 = self.book.add_manual_mistake({
            "sourceRecordId": "rec-003",
            "ply": 20,
            "game": "gomoku",
            "size": 15,
            "rules": "gomoku_rules",
            "player": 1,
            "movesPrefix": [1, 2, 3],
            "badMove": 10,
            "bestMove": 12,  # 变了
            "pv": [12, 13],
            "priority": 2.0,
            "hint": "new hint",
            "detail": "new detail"
        })
        self.assertFalse(created2)

        # 验证进度保留，字段更新
        m_final = self.book.get_mistake(m_id)
        self.assertEqual(m_final["attempts"], 1)
        self.assertEqual(m_final["correctCount"], 1)
        self.assertEqual(m_final["streak"], 1)
        self.assertEqual(m_final["status"], "reviewing")
        self.assertEqual(m_final["bestMove"], 12)
        self.assertEqual(m_final["hint"], "new hint")

    def test_record_attempt_and_reset(self):
        entry, _ = self.book.add_manual_mistake({
            "sourceRecordId": "rec-004",
            "ply": 5,
            "game": "go",
            "size": 9,
            "rules": "rules",
            "player": 1,
            "movesPrefix": [],
            "badMove": 1,
            "bestMove": 2,
            "pv": [],
            "priority": 1.0,
            "hint": "",
            "detail": ""
        })
        m_id = entry["id"]
        self.assertEqual(self.book.get_mistake(m_id)["status"], "unmastered")

        # 做对 1 次 -> reviewing
        self.book.record_attempt(m_id, passed=True)
        self.assertEqual(self.book.get_mistake(m_id)["status"], "reviewing")
        self.assertEqual(self.book.get_mistake(m_id)["streak"], 1)

        # 做错 -> unmastered, streak 归零
        self.book.record_attempt(m_id, passed=False)
        self.assertEqual(self.book.get_mistake(m_id)["status"], "unmastered")
        self.assertEqual(self.book.get_mistake(m_id)["streak"], 0)

        # 连对 2 次 -> mastered
        self.book.record_attempt(m_id, passed=True)
        self.book.record_attempt(m_id, passed=True)
        self.assertEqual(self.book.get_mistake(m_id)["status"], "mastered")
        self.assertEqual(self.book.get_mistake(m_id)["streak"], 2)

        # 重置错题 -> unmastered, streak 归零
        self.book.reset_mistake(m_id)
        self.assertEqual(self.book.get_mistake(m_id)["status"], "unmastered")
        self.assertEqual(self.book.get_mistake(m_id)["streak"], 0)

    def test_corrupted_json_tolerance(self):
        # 写入损坏的 JSON
        mistakes_path = self.test_dir / "mistakes.json"
        mistakes_path.write_text("{ invalid json ...", encoding="utf-8")

        book_bad = MistakeBook(self.test_dir)
        self.assertEqual(book_bad.summary()["total"], 0)
        self.assertTrue(bool(book_bad.warning))

    def test_puzzle_mistake_auto_manual_dismiss_and_summary(self):
        puzzle = {
            "id": "gomoku_9_1",
            "title": "五子棋双活三",
            "game": "gomoku",
            "size": 9,
            "rules": "freestyle-9",
            "turn": 1,
            "goal": "黑先形成双活三",
            "hint": "寻找交叉点",
            "solutions": [{"moves": [40, 41, 48], "comment": "正解"}],
        }

        # 1. 自动收录残局错题
        created, entry = self.book.add_puzzle_mistake(puzzle, source="auto", bad_move=10)
        self.assertTrue(created)
        self.assertEqual(entry["kind"], "puzzle")
        self.assertEqual(entry["puzzleId"], "gomoku_9_1")
        self.assertEqual(entry["source"], "auto")
        self.assertEqual(entry["badMove"], 10)
        self.assertTrue(self.book.has_puzzle_mistake("gomoku_9_1"))
        m_id = self.book.get_puzzle_mistake_id("gomoku_9_1")
        self.assertEqual(m_id, entry["id"])

        # 2. 重复自动收录不新建，但更新 badMove
        created_dup, msg_dup = self.book.add_puzzle_mistake(puzzle, source="auto", bad_move=22)
        self.assertFalse(created_dup)
        self.assertIn("已在错题本中", msg_dup)
        self.assertEqual(self.book.summary()["total"], 1)
        self.assertEqual(self.book.get_mistake(m_id)["badMove"], 22)

        # 3. 删除后记入 dismissedAutoKeys，防自动收录重复弹回
        self.assertTrue(self.book.delete_mistake(m_id))
        self.assertFalse(self.book.has_puzzle_mistake("gomoku_9_1"))
        self.assertIsNone(self.book.get_puzzle_mistake_id("gomoku_9_1"))
        self.assertIn("puzzle:gomoku_9_1", self.book._data["dismissedAutoKeys"])

        created_ignored, msg_ignored = self.book.add_puzzle_mistake(puzzle, source="auto", bad_move=33)
        self.assertFalse(created_ignored)
        self.assertIn("已被忽略", msg_ignored)
        self.assertEqual(self.book.summary()["total"], 0)

        # 4. source="manual" 可重新收录并解除忽略
        created_manual, entry2 = self.book.add_puzzle_mistake(puzzle, source="manual")
        self.assertTrue(created_manual)
        self.assertEqual(entry2["source"], "manual")
        self.assertNotIn("puzzle:gomoku_9_1", self.book._data["dismissedAutoKeys"])
        m_id2 = self.book.get_puzzle_mistake_id("gomoku_9_1")
        self.assertEqual(m_id2, entry2["id"])

        # 5. 连对 2 次升为 mastered，summary() 准确返回 puzzleCount 与 masteryRate
        s0 = self.book.summary()
        self.assertEqual(s0["puzzleCount"], 1)
        self.assertEqual(s0["masteryRate"], 0)

        self.book.record_attempt(m_id2, passed=True)
        self.assertEqual(self.book.get_mistake(m_id2)["status"], "reviewing")
        self.assertEqual(self.book.summary()["masteryRate"], 0)

        self.book.record_attempt(m_id2, passed=True)
        self.assertEqual(self.book.get_mistake(m_id2)["status"], "mastered")
        s_final = self.book.summary()
        self.assertEqual(s_final["puzzleCount"], 1)
        self.assertEqual(s_final["mastered"], 1)
        self.assertEqual(s_final["masteryRate"], 100)


if __name__ == "__main__":
    unittest.main()
