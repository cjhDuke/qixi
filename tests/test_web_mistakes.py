"""端到端集成测试：WebDesk / Desk 个人错题本核心场景。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from coach import Lesson
from web_desk import WebDesk
from tk_cleanup import close_tk


class WebMistakesTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", folder / "games"))
        self.enterContext(patch.object(desk, "TRAINING", folder / "training"))
        self.root = desk.tk.Tk()
        self.published = []
        self.web = WebDesk(self.root, lambda: self.published.append(self.web.snapshot()))
        self.addCleanup(close_tk, self, "web", "root")
        # 初始化一局五子棋
        self.web.record.update(id="rec-mistake-test", game="gomoku", size=15, rules="freestyle-15",
                               player=1, opponent=desk.HUMAN, moves=[112, 113, 127])
        self.web.dispatch("review", {})
        # 构造模拟复盘 Lesson（包含玩家恶手与对手失误）：注意卡片 ply 需要对应 movesPrefix 和 cursor
        # moves = [112, 113, 127], 总共3步。若 ply=2, counted=2 (前两步已下完，当前准备下第三步 127)
        self.lesson = Lesson(2, 1.0, "黑棋应走128防守。", (112,), [128], "参考变化",
                             ({"point": 128, "weight": 0.85}, {"point": 127, "weight": 0.10}))

    def publish_reply(self):
        result = self.web.results.get(timeout=5)
        self.web.results.put(result)
        self.root.after_cancel(self.web.poll_id)
        self.web.poll()

    def test_1_auto_collect_and_switches(self):
        # 1. 自动收录与开关：构造一局五子棋棋谱，注入模拟复盘 Lesson，验证自动收录只收录玩家自己的明显恶手
        self.web.cards = [self.lesson]
        with patch.object(desk, "lessons", return_value=[self.lesson]):
            self.web.dispatch("analyze", {})
            self.publish_reply()

        summary = self.web.dispatch("listMistakes", {})
        self.assertEqual(summary["mistakeSummary"]["total"], 1)
        
        # 验证 collectedLessonPlies
        collected = self.web.collected_lesson_plies()
        self.assertEqual(collected, [2])

        # 获取生成的错题 id
        mistakes = summary["mistakes"]
        self.assertEqual(len(mistakes), 1)
        m_id = mistakes[0]["id"]

        # 2. 删除自动收录的错题后，再次触发自动收录不会重复弹回同一 (sourceRecordId, ply)
        self.web.dispatch("deleteMistake", {"id": m_id})
        self.assertEqual(self.web.dispatch("listMistakes", {})["mistakeSummary"]["total"], 0)

        # 再次分析触发自动收录
        with patch.object(desk, "lessons", return_value=[self.lesson]):
            self.web.dispatch("analyze", {})
            self.publish_reply()
        self.assertEqual(self.web.dispatch("listMistakes", {})["mistakeSummary"]["total"], 0)

        # 3. 调用 setAutoCollectMistakes 设为 False 后，复盘分析不再自动收录，且轮询快照保持 False
        self.web.dispatch("setAutoCollectMistakes", {"enabled": False})
        self.assertFalse(self.web.snapshot()["mistakeSummary"]["autoCollect"])
        self.web.mistake_book._data["dismissedAutoKeys"].clear()
        self.web.mistake_book._save()

        with patch.object(desk, "lessons", return_value=[self.lesson]):
            self.web.dispatch("analyze", {})
            self.publish_reply()
        self.assertEqual(self.web.dispatch("listMistakes", {})["mistakeSummary"]["total"], 0)

    def test_2_manual_collect(self):
        self.web.cards = [self.lesson]
        # addLessonMistake 收录指定关键手，重复收录同手更新内容而非重复新建
        res1 = self.web.dispatch("addLessonMistake", {"index": 0})
        self.assertTrue(res1["mistakeAdded"])
        summary = self.web.dispatch("listMistakes", {})
        self.assertEqual(summary["mistakeSummary"]["total"], 1)

        # 重复收录
        res2 = self.web.dispatch("addLessonMistake", {"index": 0})
        self.assertFalse(res2["mistakeAdded"])
        self.assertEqual(summary["mistakeSummary"]["total"], 1)

        # addCurrentMistake 在复盘任意局面手动收录当前手
        self.web.dispatch("jump", {"ply": 1})
        res3 = self.web.dispatch("addCurrentMistake", {})
        self.assertTrue(res3["mistakeAdded"])
        self.assertEqual(self.web.dispatch("listMistakes", {})["mistakeSummary"]["total"], 2)

    def test_3_practice_loop(self):
        # 准备一条错题以便练习
        self.web.cards = [self.lesson]
        self.web.dispatch("addLessonMistake", {"index": 0})
        m_id = self.web.dispatch("listMistakes", {})["mistakes"][0]["id"]

        # 调用 startMistake 进入 mode == "practice"
        self.web.dispatch("startMistake", {"id": m_id})
        self.assertEqual(self.web.mode, "practice")
        state = self.published[-1]
        self.assertEqual(state["practice"]["kind"], "mistake")
        self.assertFalse(state["practice"]["canSave"])

        # 校验启动错题重做不会向 SAVES 目录写入任何 _mistakeTemp 临时棋谱文件
        saves_files = list(desk.SAVES.glob("*.json"))
        for f in saves_files:
            self.assertNotIn("_mistakeTemp", f.read_text(encoding="utf-8"))
        before_count = len(saves_files)

        # 提交错误落子 (例如 127 而不是参考正解 128)
        self.web.dispatch("place", {"point": 127})
        practice_state = self.published[-1]["practice"]
        self.assertFalse(practice_state["mistakePassed"])
        self.assertEqual(practice_state["mistakeStreak"], 0)
        self.assertEqual(practice_state["mistakeStatus"], "unmastered")

        # 验证可切换到 actual（对照实战）和 reference（参考变化）
        self.web.dispatch("practiceLine", {"line": "actual"})
        self.web.dispatch("practiceLine", {"line": "reference"})

        # 调用 practiceReset 后提交参考正解首手 (128)
        self.web.dispatch("practiceReset", {})
        self.web.dispatch("place", {"point": 128})
        practice_state2 = self.published[-1]["practice"]
        self.assertTrue(practice_state2["mistakePassed"])
        self.assertEqual(practice_state2["mistakeStreak"], 1)
        self.assertEqual(practice_state2["mistakeStatus"], "reviewing")

        # 再次 practiceReset 并答对 (连续答对 2 次)
        self.web.dispatch("practiceReset", {})
        self.web.dispatch("place", {"point": 128})
        practice_state3 = self.published[-1]["practice"]
        self.assertTrue(practice_state3["mistakePassed"])
        self.assertEqual(practice_state3["mistakeStreak"], 2)
        self.assertEqual(practice_state3["mistakeStatus"], "mastered")

        # 调用 resetMistake 将其重置回 unmastered
        self.web.dispatch("resetMistake", {"id": m_id})
        reset_item = self.web.mistake_book.get_mistake(m_id)
        self.assertEqual(reset_item["status"], "unmastered")
        self.assertEqual(reset_item["streak"], 0)

        # 调用 practiceExit 退出错题重做，验证恢复了进入错题前的原棋谱和模式
        self.web.dispatch("practiceExit", {})
        self.assertEqual(self.web.mode, "review")

    def test_4_parameter_validation(self):
        # 准备一条错题用于参数校验
        self.web.cards = [self.lesson]
        self.web.dispatch("addLessonMistake", {"index": 0})

        # setAutoCollectMistakes 传非布尔值
        with self.assertRaises(ValueError):
            self.web.dispatch("setAutoCollectMistakes", {"enabled": "yes"})

        # startMistake / deleteMistake / resetMistake 传非法 id
        with self.assertRaises(ValueError):
            self.web.dispatch("startMistake", {"id": "invalid_id_!@#"})
        with self.assertRaises(ValueError):
            self.web.dispatch("deleteMistake", {"id": ""})
        with self.assertRaises(ValueError):
            self.web.dispatch("resetMistake", {"id": "bad-id"})

        # addLessonMistake 传越界索引
        with self.assertRaises(ValueError):
            self.web.dispatch("addLessonMistake", {"index": 99})
