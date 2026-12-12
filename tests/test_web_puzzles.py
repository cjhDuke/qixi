"""端到端集成测试：WebDesk / Desk 残局练习核心场景。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

import desk
from puzzles import PuzzleBank
from web_desk import WebDesk
from tk_cleanup import close_tk


class WebPuzzlesTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=PROJECT / "tests")))
        self.enterContext(patch.object(desk, "SAVES", self.folder / "games"))
        self.enterContext(patch.object(desk, "TRAINING", self.folder / "training"))
        self.root = desk.tk.Tk()
        self.published = []
        self.web = WebDesk(self.root, lambda: self.published.append(self.web.snapshot()))
        self.addCleanup(close_tk, self, "web", "root")
        # 准备初始对局并进入复盘，验证进入/退出残局练习能正确保存和恢复原上下文
        self.web.record.update(
            id="rec-puzzle-test",
            game="gomoku",
            size=9,
            rules="freestyle-9",
            player=1,
            opponent=desk.HUMAN,
            moves=[40, 41],
        )
        self.web.dispatch("review", {})

    def _assert_no_temp_saves(self):
        if not desk.SAVES.exists():
            return
        for path in desk.SAVES.glob("*.json"):
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("_puzzleTemp", content)
            self.assertNotIn("_mistakeTemp", content)

    def _find_wrong_move(self, puzzle):
        occupied = set(puzzle["black"]) | set(puzzle["white"])
        for pt in range(puzzle["size"] ** 2):
            if pt in occupied:
                continue
            ev = PuzzleBank.evaluate_move(puzzle, [], pt)
            if ev["outcome"] in ("wrong", "refuted"):
                return pt
        return None

    def _install_multistep_bank(self):
        """当内置题库缺少 >=3 步解法时，在隔离临时目录构造标准 3 步残局题库用于端到端验证。"""
        puzzles_dir = self.folder / "puzzles_multi"
        puzzles_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "puzzles": [
                {
                    "id": "gomoku_9_multi_3step",
                    "title": "三手连攻取胜",
                    "game": "gomoku",
                    "size": 9,
                    "rules": "freestyle-9",
                    "difficulty": "intermediate",
                    "category": "冲四连五",
                    "goal": "先冲四迫使对手挡住，再补强连五",
                    "turn": 1,
                    "black": [37, 38, 39, 21, 30, 57],
                    "white": [36, 12, 66],
                    "hint": "先在第四行右侧冲四，再在第三列连五",
                    "solutions": [
                        {
                            "moves": [40, 41, 48],
                            "comment": "先冲四再连五获胜！",
                        }
                    ],
                },
                {
                    "id": "gomoku_9_multi_next",
                    "title": "一步连五练习",
                    "game": "gomoku",
                    "size": 9,
                    "rules": "freestyle-9",
                    "difficulty": "beginner",
                    "category": "一步成五",
                    "goal": "落子连成五子",
                    "turn": 1,
                    "black": [40, 41, 42, 43],
                    "white": [30, 31, 32],
                    "hint": "找到连五空点",
                    "solutions": [
                        {
                            "moves": [44],
                            "comment": "五子连珠，获胜！",
                        }
                    ],
                },
            ],
        }
        (puzzles_dir / "gomoku_9_multi.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.web.puzzle_bank = PuzzleBank(puzzles_dir, desk.TRAINING)

    def test_1_list_puzzles_and_single_step_flow(self):
        # 1. listPuzzles 返回内置 24 道题与 puzzleSummary（total >= 24, solved == 0）
        listed = self.web.dispatch("listPuzzles", {})
        puzzles = listed["puzzles"]
        summary = listed["puzzleSummary"]
        self.assertGreaterEqual(len(puzzles), 24)
        self.assertGreaterEqual(summary["total"], 24)
        self.assertEqual(summary["solved"], 0)
        self.assertEqual(summary["attempted"], 0)

        # 2. startPuzzle 启动一道 9 路五子棋一步题
        one_step = next(
            p for p in puzzles
            if p["game"] == "gomoku"
            and p["size"] == 9
            and len(p["solutions"][0]["moves"]) == 1
            and self._find_wrong_move(p) is not None
        )
        self.web.dispatch("startPuzzle", {"id": one_step["id"]})
        self.assertEqual(self.web.mode, "practice")
        snap = self.published[-1]
        self.assertEqual(snap["mode"], "practice")
        self.assertEqual(snap["practice"]["kind"], "puzzle")
        self.assertFalse(snap["practice"]["canSave"])
        self.assertFalse(snap["practice"]["canCompare"])
        for pt in one_step["black"]:
            self.assertEqual(snap["board"][pt], 1)
        for pt in one_step["white"]:
            self.assertEqual(snap["board"][pt], -1)
        self._assert_no_temp_saves()

        # 3. puzzleHint 验证提示标志、notes 提示语以及 marks 包含正解落子点
        sol_move = one_step["solutions"][0]["moves"][0]
        self.web.dispatch("puzzleHint", {})
        hint_snap = self.published[-1]
        self.assertTrue(hint_snap["practice"]["puzzleHintShown"])
        self.assertIn(one_step["hint"], hint_snap["notes"])
        self.assertIn(sol_move, self.web.snapshot()["marks"])

        # 4. 走错落子 -> failed & attempted >= 1；practiceReset 重置回 playing；再走正解 -> solved & solved == 1
        wrong_pt = self._find_wrong_move(one_step)
        self.assertIsNotNone(wrong_pt)
        self.web.dispatch("place", {"point": wrong_pt})
        fail_snap = self.published[-1]
        self.assertEqual(fail_snap["practice"]["puzzleStatus"], "failed")
        self.assertGreaterEqual(fail_snap["puzzleSummary"]["attempted"], 1)

        self.web.dispatch("practiceReset", {})
        reset_snap = self.published[-1]
        self.assertEqual(reset_snap["practice"]["puzzleStatus"], "playing")
        self.assertFalse(reset_snap["practice"]["puzzleHintShown"])

        self.web.dispatch("place", {"point": sol_move})
        solved_snap = self.published[-1]
        self.assertEqual(solved_snap["practice"]["puzzleStatus"], "solved")
        self.assertEqual(solved_snap["puzzleSummary"]["solved"], 1)
        self._assert_no_temp_saves()

        # 退出后恢复原棋谱与模式
        self.web.dispatch("practiceExit", {})
        exit_snap = self.published[-1]
        self.assertEqual(self.web.mode, "review")
        self.assertEqual(exit_snap["mode"], "review")
        self.assertEqual(exit_snap["recordId"], "rec-puzzle-test")
        self.assertEqual(self.web.record["moves"], [40, 41])

    def test_2_multistep_solution_demo_next_and_exit(self):
        # 5. 启动一道多步题（len(solutions[0]["moves"]) >= 3）
        multi = next(
            (p for p in self.web.list_puzzles() if len(p["solutions"][0]["moves"]) >= 3),
            None,
        )
        if multi is None:
            self._install_multistep_bank()
            multi = next(
                p for p in self.web.list_puzzles()
                if len(p["solutions"][0]["moves"]) >= 3
            )

        sol_moves = multi["solutions"][0]["moves"]
        self.assertGreaterEqual(len(sol_moves), 3)

        self.web.dispatch("startPuzzle", {"id": multi["id"]})
        # 走第 1 手正解 -> 自动落出对手第 2 手应手并保持 puzzleStatus == "playing"
        self.web.dispatch("place", {"point": sol_moves[0]})
        mid_snap = self.published[-1]
        self.assertEqual(mid_snap["practice"]["puzzleStatus"], "playing")
        self.assertEqual(mid_snap["board"][sol_moves[0]], multi["turn"])
        self.assertEqual(mid_snap["board"][sol_moves[1]], -multi["turn"])
        self.assertEqual(mid_snap["moves"], 2)

        # 走第 3 手正解 -> puzzleStatus == "solved"
        self.web.dispatch("place", {"point": sol_moves[2]})
        solved_snap = self.published[-1]
        self.assertEqual(solved_snap["practice"]["puzzleStatus"], "solved")

        # 6. puzzleSolution 正解演示模式与 practiceStep 推进
        self.web.dispatch("practiceReset", {})
        self.web.dispatch("puzzleSolution", {})
        demo_snap = self.published[-1]
        self.assertTrue(demo_snap["practice"]["puzzleSolutionMode"])
        self.assertEqual(demo_snap["practice"]["line"], "reference")
        self.assertEqual(demo_snap["moves"], 1)
        self.assertTrue(demo_snap["practice"]["canStep"])
        self.assertEqual(demo_snap["board"][sol_moves[0]], multi["turn"])
        self.assertIn(multi["solutions"][0]["comment"], demo_snap["notes"])

        self.web.dispatch("practiceStep", {})
        step2_snap = self.published[-1]
        self.assertEqual(step2_snap["moves"], 2)
        self.assertEqual(step2_snap["board"][sol_moves[1]], -multi["turn"])
        self.assertTrue(step2_snap["practice"]["canStep"])

        self.web.dispatch("practiceStep", {})
        step3_snap = self.published[-1]
        self.assertEqual(step3_snap["moves"], 3)
        self.assertEqual(step3_snap["board"][sol_moves[2]], multi["turn"])
        self.assertFalse(step3_snap["practice"]["canStep"])

        # puzzleNext 跳转下一题
        next_id = step3_snap["practice"]["puzzleNextId"]
        self.assertIsNotNone(next_id)
        self.assertNotEqual(next_id, multi["id"])
        self.web.dispatch("puzzleNext", {})
        next_snap = self.published[-1]
        self.assertEqual(next_snap["practice"]["kind"], "puzzle")
        self.assertEqual(next_snap["practice"]["puzzleId"], next_id)
        self.assertEqual(next_snap["practice"]["puzzleStatus"], "playing")
        self._assert_no_temp_saves()

        # practiceExit 恢复原棋谱与模式
        self.web.dispatch("practiceExit", {})
        exit_snap = self.published[-1]
        self.assertEqual(self.web.mode, "review")
        self.assertIsNone(exit_snap["practice"])
        self.assertEqual(exit_snap["recordId"], "rec-puzzle-test")
        self.assertEqual(self.web.record["moves"], [40, 41])

    def test_3_parameter_validation(self):
        # startPuzzle 传非法 id 或不存在 id 抛 ValueError
        for bad_id in ("", "bad id!@#", "a" * 65, 123, "nonexistent_puzzle_999"):
            with self.assertRaises(ValueError):
                self.web.dispatch("startPuzzle", {"id": bad_id})
        with self.assertRaises(ValueError):
            self.web.dispatch("startPuzzle", {})

        # 非残局模式（review 与 play）调用 puzzleHint / puzzleSolution / puzzleNext 抛 ValueError
        for action in ("puzzleHint", "puzzleSolution", "puzzleNext"):
            with self.assertRaises(ValueError):
                self.web.dispatch(action, {})

        self.web.dispatch("play", {})
        self.assertEqual(self.web.mode, "play")
        for action in ("puzzleHint", "puzzleSolution", "puzzleNext"):
            with self.assertRaises(ValueError):
                self.web.dispatch(action, {})

    def test_4_threat_marks_and_multistep_vcf(self):
        # 1. 单步技巧题（gomoku_9_1 / gomoku_15_2）通关与正解演示末尾均带杀点高亮
        for pid in ("gomoku_9_1", "gomoku_15_2"):
            puzzle = self.web.puzzle_bank.get_puzzle(pid)
            self.assertIsNotNone(puzzle)
            sol_move = puzzle["solutions"][0]["moves"][0]
            self.web.dispatch("startPuzzle", {"id": pid})
            self.web.dispatch("place", {"point": sol_move})
            solved_snap = self.published[-1]
            self.assertEqual(solved_snap["practice"]["puzzleStatus"], "solved")
            self.assertGreaterEqual(len(solved_snap["marks"]), 2, f"{pid} 通关后应标出杀点")
            for pt in solved_snap["marks"]:
                self.assertEqual(solved_snap["board"][pt], 0, f"{pid} 杀点 {pt} 不得与已有棋子重叠")

            # 正解演示走到最后一步同样高亮杀点
            self.web.dispatch("practiceReset", {})
            self.web.dispatch("puzzleSolution", {})
            demo_snap = self.published[-1]
            self.assertTrue(demo_snap["practice"]["puzzleSolutionMode"])
            self.assertEqual(demo_snap["marks"], solved_snap["marks"])

        # 2. 多步 VCF 题（gomoku_15_5）一路走完 7 手，marks 包含五连高亮且 puzzleStatus == "solved"
        vcf_puzzle = self.web.puzzle_bank.get_puzzle("gomoku_15_5")
        self.assertIsNotNone(vcf_puzzle)
        vcf_moves = vcf_puzzle["solutions"][0]["moves"]
        self.assertEqual(len(vcf_moves), 7)
        self.web.dispatch("startPuzzle", {"id": "gomoku_15_5"})
        for idx in range(0, len(vcf_moves), 2):
            self.web.dispatch("place", {"point": vcf_moves[idx]})
            snap = self.published[-1]
            if idx < len(vcf_moves) - 1:
                self.assertEqual(snap["practice"]["puzzleStatus"], "playing")
                self.assertEqual(snap["board"][vcf_moves[idx + 1]], -vcf_puzzle["turn"])
            else:
                self.assertEqual(snap["practice"]["puzzleStatus"], "solved")
                self.assertTrue(snap["ended"])
                self.assertEqual(snap["marks"], [80, 96, 112, 128, 144])

        # 3. 多解路线（gomoku_15_4 第二条活四路线）同样支持一路走完连五通关
        alt_puzzle = self.web.puzzle_bank.get_puzzle("gomoku_15_4")
        self.assertEqual(len(alt_puzzle["solutions"]), 2)
        alt_moves = alt_puzzle["solutions"][1]["moves"]
        self.web.dispatch("startPuzzle", {"id": "gomoku_15_4"})
        for idx in range(0, len(alt_moves), 2):
            self.web.dispatch("place", {"point": alt_moves[idx]})
        alt_snap = self.published[-1]
        self.assertEqual(alt_snap["practice"]["puzzleStatus"], "solved")
        self.assertEqual(alt_snap["marks"], [111, 112, 113, 114, 115])

    def test_5_puzzle_mistake_auto_and_manual_loop(self):
        # 1. 非残局模式调用 addPuzzleMistake 抛 ValueError
        with self.assertRaises(ValueError):
            self.web.dispatch("addPuzzleMistake", {})

        # 2. 残局下错自动收录，并在重置后一次做对更新掌握度
        p1 = self.web.puzzle_bank.get_puzzle("gomoku_9_1")
        wrong_pt = self._find_wrong_move(p1)
        sol_pt = p1["solutions"][0]["moves"][0]
        self.web.dispatch("startPuzzle", {"id": "gomoku_9_1"})
        self.assertFalse(self.published[-1]["practice"]["puzzleInMistakes"])
        self.assertTrue(self.published[-1]["practice"]["canCollectPuzzle"])

        self.web.dispatch("place", {"point": wrong_pt})
        fail_snap = self.published[-1]
        self.assertTrue(self.web.practice.puzzle_had_mistake)
        self.assertTrue(fail_snap["practice"]["puzzleInMistakes"])
        self.assertFalse(fail_snap["practice"]["canCollectPuzzle"])
        self.assertEqual(fail_snap["mistakeNotice"], "已自动收录至错题本")

        self.web.dispatch("practiceReset", {})
        self.assertFalse(self.web.practice.puzzle_had_mistake)
        self.web.dispatch("place", {"point": sol_pt})
        solved_snap = self.published[-1]
        self.assertEqual(solved_snap["practice"]["mistakeStreak"], 1)
        self.assertEqual(solved_snap["practice"]["mistakeStatus"], "reviewing")
        # 同一通关不重复加分
        self.web.dispatch("place", {"point": sol_pt})
        self.assertEqual(self.web.snapshot()["practice"]["mistakeStreak"], 1)

        # 3. 手动加入错题本 addPuzzleMistake 与从错题本启动重做闭环
        p2 = self.web.puzzle_bank.get_puzzle("gomoku_15_2")
        sol2 = p2["solutions"][0]["moves"][0]
        self.web.dispatch("startPuzzle", {"id": "gomoku_15_2"})
        res1 = self.web.dispatch("addPuzzleMistake", {})
        self.assertTrue(res1["mistakeAdded"])
        self.assertEqual(res1["mistakeMessage"], "已加入错题本")
        self.assertTrue(self.web.snapshot()["practice"]["puzzleInMistakes"])
        self.assertFalse(self.web.snapshot()["practice"]["canCollectPuzzle"])

        res_dup = self.web.dispatch("addPuzzleMistake", {})
        self.assertFalse(res_dup["mistakeAdded"])

        self.web.dispatch("practiceExit", {})
        mid = self.web.mistake_book.get_puzzle_mistake_id("gomoku_15_2")
        self.assertIsNotNone(mid)

        self.web.dispatch("startMistake", {"id": mid})
        start_snap = self.published[-1]
        self.assertEqual(start_snap["practice"]["kind"], "puzzle")
        self.assertEqual(start_snap["practice"]["puzzleId"], "gomoku_15_2")
        self.assertEqual(start_snap["practice"]["mistakeId"], mid)

        # 查看正解会标记 puzzle_had_mistake，重置后重置该标记
        self.web.dispatch("puzzleSolution", {})
        self.assertTrue(self.web.practice.puzzle_had_mistake)
        self.web.dispatch("practiceReset", {})
        self.assertFalse(self.web.practice.puzzle_had_mistake)

        # 连对 2 次达到 mastered
        self.web.dispatch("place", {"point": sol2})
        self.assertEqual(self.published[-1]["practice"]["mistakeStreak"], 1)
        self.assertEqual(self.published[-1]["practice"]["mistakeStatus"], "reviewing")
        self.web.dispatch("practiceReset", {})
        self.web.dispatch("place", {"point": sol2})
        self.assertEqual(self.published[-1]["practice"]["mistakeStreak"], 2)
        self.assertEqual(self.published[-1]["practice"]["mistakeStatus"], "mastered")

    def test_6_import_export_and_delete_custom_puzzles(self):
        # 1. 导入 JSON 题包（含 1 道合法题 + 1 道非法题）
        json_pack = self.folder / "pack.json"
        json_pack.write_text(
            json.dumps(
                {
                    "version": 1,
                    "puzzles": [
                        {
                            "id": "custom_test_1",
                            "title": "自定义一步连五",
                            "game": "gomoku",
                            "size": 9,
                            "rules": "freestyle-9",
                            "difficulty": "beginner",
                            "category": "自定义",
                            "goal": "黑落子连五",
                            "turn": 1,
                            "black": [40, 41, 42, 43],
                            "white": [30, 31, 32],
                            "hint": "右端连五",
                            "solutions": [{"moves": [44], "comment": "五连！"}],
                        },
                        {"id": "bad_entry"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8-sig",
        )
        imp_json = self.web.dispatch("importPuzzles", {"path": str(json_pack)})
        self.assertFalse(imp_json["cancelled"])
        self.assertEqual(imp_json["imported"], 1)
        self.assertEqual(imp_json["skipped"], 1)
        self.assertEqual(imp_json["puzzleSummary"]["customCount"], 1)

        # 2. 导入 SGF 死活题
        sgf_pack = self.folder / "life_death.sgf"
        sgf_pack.write_text(
            "(;FF[4]GM[1]SZ[9]GN[SGF测试死活]PL[B]AB[cc][cd]AW[dc][dd];C[提一子];B[ce])",
            encoding="utf-8",
        )
        imp_sgf = self.web.dispatch("importPuzzles", {"path": str(sgf_pack)})
        self.assertFalse(imp_sgf["cancelled"])
        self.assertEqual(imp_sgf["imported"], 1)
        self.assertEqual(imp_sgf["puzzleSummary"]["customCount"], 2)

        # 3. 对话框取消与成功导入/导出
        with patch.object(self.web, "select_puzzles_open_file", return_value=""):
            self.assertEqual(self.web.dispatch("importPuzzles", {}), {"cancelled": True})
        with patch.object(self.web, "select_puzzles_save_file", return_value=""):
            self.assertEqual(self.web.dispatch("exportPuzzles", {}), {"cancelled": True})

        out_custom = self.folder / "custom_only.json"
        exp_custom = self.web.dispatch("exportPuzzles", {"customOnly": True, "path": str(out_custom)})
        self.assertFalse(exp_custom["cancelled"])
        self.assertEqual(exp_custom["count"], 2)
        self.assertEqual(len(json.loads(out_custom.read_text(encoding="utf-8"))["puzzles"]), 2)

        out_all = self.folder / "all_puzzles.json"
        with patch.object(self.web, "select_puzzles_save_file", return_value=str(out_all)):
            exp_all = self.web.dispatch("exportPuzzles", {"customOnly": False})
        self.assertFalse(exp_all["cancelled"])
        self.assertGreaterEqual(exp_all["count"], 26)

        # 4. 将自定义题加入错题本 -> 删除自定义题 -> 再从错题本启动应返回 False 并提示
        self.web.dispatch("startPuzzle", {"id": "custom_test_1"})
        self.web.dispatch("addPuzzleMistake", {})
        self.web.dispatch("practiceExit", {})
        m_id = self.web.mistake_book.get_puzzle_mistake_id("custom_test_1")
        self.assertIsNotNone(m_id)

        del_res = self.web.dispatch("deleteCustomPuzzle", {"id": "custom_test_1"})
        self.assertEqual(del_res["puzzleSummary"]["customCount"], 1)
        self.assertFalse(self.web.start_mistake(m_id))
        self.assertEqual(self.web.status.get(), "关联残局不存在或已删除")

        # 5. 内置题/不存在题/非法 ID 删除抛 ValueError
        for bad_id in ("gomoku_9_1", "nonexistent_999", "bad id!"):
            with self.assertRaises(ValueError):
                self.web.dispatch("deleteCustomPuzzle", {"id": bad_id})

        # 6. 参数校验
        with self.assertRaises(ValueError):
            self.web.dispatch("importPuzzles", {"path": ""})
        with self.assertRaises(ValueError):
            self.web.dispatch("exportPuzzles", {"customOnly": "yes"})


if __name__ == "__main__":
    unittest.main()
