"""单元测试：验证残局引擎、题库密度、棋理合法性与多步推理正确性。"""
import json
import sys
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "app"))

from puzzles import is_puzzle_id, PuzzleBank, from_stones, puzzle_threat_marks
from rules import (
    Position,
    applies_forbidden,
    forbidden_mode,
    forbidden_reason,
    group,
    liberties,
    neighbors,
    replay_from,
    wins,
)


def _nearby_empty(board, size, dist=2):
    """返回距离盘面已有棋子切比雪夫距离 <= dist 的所有空点。"""
    stones = [i for i, v in enumerate(board) if v != 0]
    if not stones:
        return [i for i, v in enumerate(board) if v == 0]
    pts = set()
    for s in stones:
        sx, sy = s % size, s // size
        y0, y1 = max(0, sy - dist), min(size - 1, sy + dist)
        x0, x1 = max(0, sx - dist), min(size - 1, sx + dist)
        for y in range(y0, y1 + 1):
            row = y * size
            for x in range(x0, x1 + 1):
                q = row + x
                if board[q] == 0:
                    pts.add(q)
    return sorted(pts)


def forcing_fours(state, color):
    """返回 color 落子后能制造至少 1 个成五威胁的合法空点及威胁点列表。"""
    board, size, f_mode = state.board, state.size, state.forbidden
    restricted = applies_forbidden(f_mode, color)
    win_now = set(wins(state, color))
    res = []
    for p in _nearby_empty(board, size, dist=2):
        if p in win_now:
            continue
        if restricted and forbidden_reason(board, p, size, color) is not None:
            continue
        nxt = state.play(p) if state.turn == color else Position(
            "gomoku",
            tuple(v if idx != p else color for idx, v in enumerate(board)),
            -color,
            forbidden=f_mode,
        )
        w = wins(nxt, color)
        if w:
            res.append((p, w))
    return res


def open_fours(state, color):
    """返回 color 落子后能制造 >= 2 个成五点（活四或双冲四）的合法点。"""
    return [(p, w) for p, w in forcing_fours(state, color) if len(w) >= 2]


def can_force_win(state, attacker, max_moves=3):
    """基于局部邻近点与冲四/活四剪枝的五子棋必胜战术求解器。"""
    if state.result is not None:
        return state.result == attacker
    if max_moves <= 0:
        return False

    defender = -attacker
    size, board, f_mode = state.size, state.board, state.forbidden

    if state.turn == attacker:
        if wins(state, attacker):
            return True
        if max_moves == 1:
            return False

        def_wins = wins(state, defender)
        if len(def_wins) >= 2:
            return False
        if len(def_wins) == 1:
            block = def_wins[0]
            if applies_forbidden(f_mode, attacker) and forbidden_reason(board, block, size, attacker) is not None:
                return False
            return can_force_win(state.play(block), attacker, max_moves - 1)

        f4 = forcing_fours(state, attacker)
        f4.sort(key=lambda item: -len(item[1]))
        for p, _ in f4:
            if can_force_win(state.play(p), attacker, max_moves - 1):
                return True

        if max_moves >= 3:
            f4_pts = {p for p, _ in f4}
            restricted = applies_forbidden(f_mode, attacker)
            for p in _nearby_empty(board, size, dist=2):
                if p in f4_pts:
                    continue
                if restricted and forbidden_reason(board, p, size, attacker) is not None:
                    continue
                nxt = state.play(p)
                if open_fours(nxt, attacker) and can_force_win(nxt, attacker, max_moves - 1):
                    return True
        return False

    if wins(state, defender):
        return False
    att_wins = wins(state, attacker)
    if len(att_wins) >= 2:
        return True
    if len(att_wins) == 1:
        block = att_wins[0]
        if applies_forbidden(f_mode, defender) and forbidden_reason(board, block, size, defender) is not None:
            return True
        return can_force_win(state.play(block), attacker, max_moves)

    for p, _ in forcing_fours(state, defender):
        if not can_force_win(state.play(p), attacker, max_moves):
            return False

    att_o4 = open_fours(state, attacker)
    if not att_o4:
        att_f4 = forcing_fours(state, attacker)
        if not att_f4:
            return False
        cands = set()
        for p, ws in att_f4:
            cands.add(p)
            cands.update(ws)
    else:
        cands = set()
        for p, ws in att_o4:
            cands.add(p)
            cands.update(ws)
            px, py = p % size, p // size
            for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
                for step in range(-4, 5):
                    nx, ny = px + step * dx, py + step * dy
                    if 0 <= nx < size and 0 <= ny < size:
                        q = ny * size + nx
                        if board[q] == 0:
                            cands.add(q)

    for p in cands:
        if applies_forbidden(f_mode, defender) and forbidden_reason(board, p, size, defender) is not None:
            continue
        if not can_force_win(state.play(p), attacker, max_moves):
            return False
    return True


class TestPuzzles(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.puzzles_dir = PROJECT / "app" / "puzzles"
        self.progress_dir = Path(self.tmp_dir.name)
        self.bank = PuzzleBank(self.puzzles_dir, self.progress_dir)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_ranked_sgf_collection_keeps_variations_and_source(self):
        text = ("(;GM[1]SZ[9]GN[角部 12K+]SO[练习来源]AB[ee]AW[ef]"
                "(;B[aa];W[bb];B[ab])(;B[cc];W[dd];B[cd])(;B[ff]BM[1]))"
                "(;GM[1]SZ[19]GN[1D 练习]PL[W];W[dc])")
        result = self.bank.import_sgf_text(text)
        self.assertEqual(result["imported"], 2)
        bank = PuzzleBank(self.puzzles_dir, self.progress_dir)
        first, second = (bank.get_puzzle(pid) for pid in result["ids"])
        self.assertEqual((first["difficulty"], first["source"]), ("12K+", "练习来源"))
        self.assertEqual([s["moves"] for s in first["solutions"]], [[0, 10, 9], [20, 30, 29]])
        self.assertEqual(bank.evaluate_move(first, [], 20)["reply"], 30)
        self.assertEqual((second["difficulty"], second["turn"]), ("1D", -1))
        self.assertEqual(bank.evaluate_move(second, [], 41)["outcome"], "solved")
        exported = json.loads(bank.export_json_text(custom_only=True))
        self.assertEqual([p["difficulty"] for p in exported["puzzles"]], ["12K+", "1D"])

    def test_ranked_puzzle_excludes_refutations_and_finishes_on_reply(self):
        text = ("\ufeff(;GM[1]SZ[9]GN[101围棋 5k+]PL[W]"
                "(;W[cc]TE[1];B[cd])(;W[ee]C[错误])(;W[ff]))")
        record = self.bank.import_sgf_text(text)
        item = self.bank.get_puzzle(record["ids"][0])
        self.assertEqual((item["source"], item["difficulty"]), ("101 围棋", "5K+"))
        self.assertEqual([s["moves"] for s in item["solutions"]], [[20, 29]])
        result = self.bank.evaluate_move(item, [], 20)
        self.assertEqual((result["outcome"], result["reply"]), ("solved", 29))
        self.assertEqual(self.bank.evaluate_move(item, [], 40)["outcome"], "wrong")

    def test_sgf_import_preserves_existing_bank_on_error(self):
        original = self.bank.list_puzzles()
        with patch.object(self.bank, "_atomic_write", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.bank.import_sgf_text("(;SZ[9];B[ab])")
        self.assertEqual(self.bank.list_puzzles(), original)
        self.bank.custom_path.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "取消导入"):
            self.bank.import_sgf_text("(;SZ[9];B[ab])")
        self.assertEqual(self.bank.custom_path.read_text(encoding="utf-8"), "{")

    def test_sgf_rank_in_problem_precedes_pack_filename(self):
        record = self.bank.import_sgf_text("(;SZ[9]GN[题一]C[3D+];B[ab])", "101围棋 5K")
        item = self.bank.get_puzzle(record["ids"][0])
        self.assertEqual((item["source"], item["difficulty"]), ("101 围棋", "3D+"))
        with self.assertRaises(ValueError):
            self.bank.import_sgf_text("(;SZ[9];B[aa][bb])")

    def test_offline_weekly_collection(self):
        packs = sorted((self.puzzles_dir / "collections").glob("*.json"))
        bank = PuzzleBank(self.puzzles_dir, self.progress_dir, collections=packs)
        self.assertEqual(bank.warning, "")
        all_items = bank.list_puzzles()
        self.assertEqual(len(all_items), 444)
        items = [p for p in all_items if p["id"].startswith("ggg_")]
        self.assertEqual(len(items), 420)
        self.assertEqual(len({(tuple(sorted(p["black"])), tuple(sorted(p["white"]))) for p in items}), 420)
        for level in ("beginner", "intermediate", "advanced"):
            self.assertEqual(sum(p["difficulty"] == level for p in items), 140)
        for item in items:
            self.assertEqual(item["attribution"]["license"], "CC BY-NC-SA 4.0")
            self.assertEqual((item["size"], item["turn"]), (19, 1))
            moves = []
            # 按桌面端选中的应手逐步答题，所有题目都必须能够通关。
            for _ in range(181):
                choice = next(s["moves"] for s in item["solutions"]
                              if s["moves"][:len(moves)] == moves)
                move = choice[len(moves)]
                result = bank.evaluate_move(item, moves, move)
                if result["outcome"] == "solved":
                    break
                self.assertEqual(result["outcome"], "continue", item["id"])
                moves.extend([move, result["reply"]])
            else:
                self.fail(item["id"])

    def test_id_validation(self):
        self.assertTrue(is_puzzle_id("gomoku_9_1"))
        self.assertTrue(is_puzzle_id("abc-123_XYZ"))
        self.assertFalse(is_puzzle_id(""))
        self.assertFalse(is_puzzle_id(None))
        self.assertFalse(is_puzzle_id("a" * 65))
        self.assertFalse(is_puzzle_id("bad id!"))

    def test_builtin_puzzles_loaded(self):
        puzzles = self.bank.list_puzzles()
        self.assertEqual(len(puzzles), 24, "内置题库应当恰好包含 24 道题")
        self.assertEqual(self.bank.warning, "", f"加载时不应有警告: {self.bank.warning}")

        counts = {"gomoku_9": 0, "gomoku_15": 0, "go_9": 0, "go_19": 0}
        for p in puzzles:
            key = f"{p['game']}_{p['size']}"
            if key in counts:
                counts[key] += 1

        for key, cnt in counts.items():
            self.assertEqual(cnt, 6, f"棋种 {key} 应当有 6 道题，实际 {cnt}")

    def test_density_and_balance(self):
        """密度与子力均衡校验：杜绝空荡盘面与无脑残局。"""
        bounds = {
            ("gomoku", 9): (10, 20),
            ("gomoku", 15): (16, 28),
            ("go", 9): (14, 26),
            ("go", 19): (18, 34),
        }
        for p in self.bank.list_puzzles():
            total = len(p["black"]) + len(p["white"])
            lo, hi = bounds[(p["game"], p["size"])]
            self.assertGreaterEqual(total, lo, f"{p['id']} 总子数 {total} 低于下限 {lo}")
            self.assertLessEqual(total, hi, f"{p['id']} 总子数 {total} 高于上限 {hi}")
            if p["game"] == "gomoku":
                diff = abs(len(p["black"]) - len(p["white"]))
                self.assertLessEqual(diff, 2, f"{p['id']} 五子棋黑白子数差值过大: {diff}")

    def test_go_initial_liberties_and_snapback(self):
        """围棋初始盘面不得有 0 气死子，并实盘校验倒扑与多步吃子。"""
        go_puzzles = [p for p in self.bank.list_puzzles() if p["game"] == "go"]
        self.assertTrue(any(len(p["solutions"][0]["moves"]) >= 3 for p in go_puzzles))

        snapbacks = [p for p in go_puzzles if p["category"] == "倒扑"]
        self.assertGreaterEqual(len(snapbacks), 2, "9路与19路围棋应各至少包含 1 道倒扑题")

        for p in go_puzzles:
            size = p["size"]
            start = from_stones("go", size, p["black"], p["white"], turn=p["turn"], forbidden=p["rules"])
            for pt in p["black"] + p["white"]:
                libs = liberties(start.board, pt)
                self.assertGreaterEqual(len(libs), 1, f"{p['id']} 初始棋子 {pt} 只有 0 气")

            moves = p["solutions"][0]["moves"]
            if p["category"] == "倒扑":
                self.assertGreaterEqual(len(moves), 3, f"{p['id']} 倒扑题应至少 3 手")
                s1 = start.play(moves[0])
                s2 = s1.play(moves[1])
                self.assertLess(s2.board.count(1), s1.board.count(1), f"{p['id']} 倒扑第2手白应提吃黑子")
                s3 = s2.play(moves[2])
                captured_white = s2.board.count(-1) - s3.board.count(-1)
                self.assertGreaterEqual(captured_white, 2, f"{p['id']} 倒扑第3手黑应反提至少 2 颗白子")

    def test_gomoku_tactics_and_no_trivial_fours(self):
        """五子棋防无脑校验、双活三校验、VCF 唯一逼防校验与禁手陷阱校验。"""
        gomoku_puzzles = [p for p in self.bank.list_puzzles() if p["game"] == "gomoku"]
        self.assertTrue(any(len(p["solutions"][0]["moves"]) >= 3 for p in gomoku_puzzles))
        self.assertTrue(any(len(p["solutions"][0]["moves"]) >= 5 for p in gomoku_puzzles))

        double_three_count = {9: 0, 15: 0}
        vcf_count = {9: 0, 15: 0}
        renju_count = {9: 0, 15: 0}

        for p in gomoku_puzzles:
            size = p["size"]
            rules = p["rules"]
            mode = forbidden_mode(rules)
            start = from_stones("gomoku", size, p["black"], p["white"], turn=p["turn"], forbidden=mode)
            start_off = from_stones("gomoku", size, p["black"], p["white"], turn=p["turn"], forbidden="off")

            self.assertEqual(wins(start, p["turn"]), [], f"{p['id']} 初始盘面不应已有成五点")
            self.assertEqual(wins(start_off, p["turn"]), [], f"{p['id']} 无禁视角下初始盘面也不应已有四连")
            self.assertEqual(wins(start, -p["turn"]), [], f"{p['id']} 对手初始盘面不应已有四连")

            moves = p["solutions"][0]["moves"]
            if p["category"] == "双活三":
                double_three_count[size] += 1
                reason = forbidden_reason(start.board, moves[0], size, p["turn"])
                self.assertEqual(reason, "三三禁手", f"{p['id']} 双活三首手应同时形成两个活三")

            if p["category"] == "VCF追胜":
                vcf_count[size] += 1
                self.assertGreaterEqual(len(moves), 5, f"{p['id']} VCF 题应延续到至少 5 手")
                for sol in p["solutions"]:
                    s_moves = sol["moves"]
                    self.assertGreaterEqual(len(s_moves), 5, f"{p['id']} VCF 题应延续到至少 5 手")
                    st = start
                    for idx in range(0, len(s_moves) - 1, 2):
                        st = st.play(s_moves[idx])
                        threats = wins(st, p["turn"])
                        if idx == len(s_moves) - 3 and len(threats) == 2:
                            self.assertIn(s_moves[idx + 1], threats, f"{p['id']} 第 {idx+2} 手须堵住活四或双冲四之一")
                        else:
                            self.assertEqual(len(threats), 1, f"{p['id']} VCF 第 {idx+1} 手必须制造唯一冲四威胁")
                            self.assertEqual(threats[0], s_moves[idx + 1], f"{p['id']} 第 {idx+2} 手必须是唯一被迫防守点")
                        st = st.play(s_moves[idx + 1])
                    st = st.play(s_moves[-1])
                    self.assertTrue(st.winning, f"{p['id']} VCF 所有正解走完后必须真正连五")
                    self.assertEqual(st.result, p["turn"], f"{p['id']} VCF 终手胜方必须为执方")

            if rules.startswith("renju-"):
                renju_count[size] += 1
                traps = [
                    pt for pt in start.empty
                    if forbidden_reason(start.board, pt, size, p["turn"]) is not None
                ]
                self.assertTrue(traps, f"{p['id']} 禁手破局盘面应当存在真实的禁手陷阱点")
                self.assertIsNone(
                    forbidden_reason(start.board, moves[0], size, p["turn"]),
                    f"{p['id']} 正解首手不能触发禁手",
                )

        self.assertGreaterEqual(double_three_count[9], 2)
        self.assertGreaterEqual(double_three_count[15], 2)
        self.assertGreaterEqual(vcf_count[9], 2)
        self.assertGreaterEqual(vcf_count[15], 2)
        self.assertGreaterEqual(renju_count[9], 1)
        self.assertGreaterEqual(renju_count[15], 1)

    def test_replays_and_solutions(self):
        """遍历所有内置题目进行棋规实盘回放与反击应手校验。"""
        for p in self.bank.list_puzzles():
            game = p["game"]
            size = p["size"]
            rules = p["rules"]
            mode = forbidden_mode(rules) if game == "gomoku" else rules
            black = p["black"]
            white = p["white"]
            turn = p["turn"]

            state = from_stones(game, size, black, white, turn=turn, forbidden=mode)
            self.assertIsNotNone(state)

            for sol in p["solutions"]:
                st = from_stones(game, size, black, white, turn=turn, forbidden=mode)
                for m in sol["moves"]:
                    st_list = replay_from(st, [m])
                    st = st_list[-1] if st_list else None
                    self.assertIsNotNone(st, f"题目 {p['id']} 解法走法 {m} 不合法")

            self.assertTrue(p.get("refutations"), f"题目 {p['id']} 应配备诱导反击 refutations")
            for pt_str, ref in p["refutations"].items():
                pt = int(pt_str)
                st = from_stones(game, size, black, white, turn=turn, forbidden=mode)
                s2_list = replay_from(st, [pt])
                s2 = s2_list[-1] if s2_list else None
                self.assertIsNotNone(s2, f"题目 {p['id']} 诱手 {pt} 必须合法")
                if ref.get("reply") is not None:
                    s3_list = replay_from(s2, [ref["reply"]])
                    s3 = s3_list[-1] if s3_list else None
                    self.assertIsNotNone(s3, f"题目 {p['id']} 反击应手不合法")

    def test_evaluate_move_scenarios(self):
        puzzles = self.bank.list_puzzles()
        for p in puzzles:
            for sol in p["solutions"]:
                sol_moves = sol["moves"]
                current = []
                for idx in range(0, len(sol_moves), 2):
                    res = PuzzleBank.evaluate_move(p, current, sol_moves[idx])
                    if idx == len(sol_moves) - 1:
                        self.assertEqual(res["outcome"], "solved", f"{p['id']} 终手应判定 solved")
                    else:
                        self.assertEqual(res["outcome"], "continue", f"{p['id']} 第 {idx+1} 手应判定 continue")
                        self.assertEqual(res["reply"], sol_moves[idx + 1])
                        current.extend([sol_moves[idx], res["reply"]])

            first_ref = int(next(iter(p["refutations"])))
            ref_res = PuzzleBank.evaluate_move(p, [], first_ref)
            self.assertEqual(ref_res["outcome"], "refuted", f"{p['id']} 诱手应触发 refuted")

    def test_progress_persistence(self):
        puzzles = self.bank.list_puzzles()
        pid = puzzles[0]["id"]

        p = self.bank.get_puzzle(pid)
        self.assertEqual(p["status"], "unsolved")
        self.assertEqual(p["attempts"], 0)

        res = self.bank.record_attempt(pid, solved=False)
        self.assertEqual(res["status"], "attempted")
        self.assertEqual(res["attempts"], 1)

        res2 = self.bank.record_attempt(pid, solved=True)
        self.assertEqual(res2["status"], "solved")
        self.assertEqual(res2["attempts"], 2)

        res3 = self.bank.record_attempt(pid, solved=False)
        self.assertEqual(res3["status"], "solved")
        self.assertEqual(res3["attempts"], 3)

        sm = self.bank.summary()
        self.assertEqual(sm["total"], 24)
        self.assertEqual(sm["solved"], 1)

        bank2 = PuzzleBank(self.puzzles_dir, self.progress_dir)
        p2 = bank2.get_puzzle(pid)
        self.assertEqual(p2["status"], "solved")
        self.assertEqual(p2["attempts"], 3)

    def test_gomoku_tactical_solver_all_puzzles(self):
        """五子棋战术求解器测试：覆盖全部 12 题正解必胜、白方无反杀及诱手失效。"""
        gomoku_puzzles = [p for p in self.bank.list_puzzles() if p["game"] == "gomoku"]
        self.assertEqual(len(gomoku_puzzles), 12)

        for p in gomoku_puzzles:
            pid = p["id"]
            size = p["size"]
            mode = forbidden_mode(p["rules"])
            start = from_stones("gomoku", size, p["black"], p["white"], turn=p["turn"], forbidden=mode)

            self.assertEqual(wins(start, 1), [], f"{pid} 初始盘面黑棋不应已有一步连五")
            self.assertEqual(wins(start, -1), [], f"{pid} 初始盘面白棋不应已有一步连五")

            if p["category"] == "双活三":
                self.assertEqual(open_fours(start, -1), [], f"{pid} 双活三题初始盘面白棋不应有活三")
                self.assertEqual(forcing_fours(start, -1), [], f"{pid} 双活三题初始盘面白棋不应有冲四")

            for sol in p["solutions"]:
                moves = sol["moves"]
                st = start
                for idx, m in enumerate(moves):
                    is_black_turn = idx % 2 == 0
                    st = st.play(m)
                    if is_black_turn and idx < len(moves) - 1:
                        threats = wins(st, 1)
                        if idx == len(moves) - 3 and len(threats) == 2:
                            self.assertIn(moves[idx + 1], threats, f"{pid} 第 {idx + 2} 手白棋应手须堵住活四/双冲四威胁之一")
                        else:
                            self.assertEqual(len(threats), 1, f"{pid} 第 {idx + 1} 手黑棋必须制造唯一逼防冲四")
                            self.assertEqual(threats[0], moves[idx + 1], f"{pid} 第 {idx + 2} 手白棋应手须正好堵住唯一冲四点")

                self.assertEqual(wins(st, -1), [], f"{pid} 正解走完后白棋不应有一步连五")
                if st.winning:
                    self.assertEqual(st.result, 1, f"{pid} 连五终手胜方必须为黑棋")
                else:
                    if not wins(st, 1):
                        self.assertEqual(forcing_fours(st, -1), [], f"{pid} 正解走完且黑无即时连五时，白棋不应有任何冲四反击")
                        self.assertEqual(open_fours(st, -1), [], f"{pid} 正解走完且黑无即时连五时，白棋不应有任何活四反击")
                    self.assertTrue(can_force_win(st, 1, max_moves=3), f"{pid} 正解走完后黑棋必须 100% 必胜")

            for ref_pt_str, ref in p["refutations"].items():
                ref_pt = int(ref_pt_str)
                after_ref = start.play(ref_pt)
                if ref.get("reply") is not None:
                    after_ref = after_ref.play(ref["reply"])
                self.assertFalse(
                    can_force_win(after_ref, 1, max_moves=2),
                    f"{pid} 错手 {ref_pt} + 白棋反击 {ref.get('reply')} 后黑棋不应能 2 手内必胜",
                )

    def test_go_all_branches_and_life_death(self):
        """围棋全分支验证测试：覆盖倒扑/接不归/对杀、点杀与做活全部 12 题。"""
        go_puzzles = [p for p in self.bank.list_puzzles() if p["game"] == "go"]
        self.assertEqual(len(go_puzzles), 12)

        for p in go_puzzles:
            pid = p["id"]
            size = p["size"]
            start = from_stones("go", size, p["black"], p["white"], turn=p["turn"], forbidden=p["rules"])
            moves = p["solutions"][0]["moves"]

            if p["category"] in ("倒扑", "接不归", "对杀收气"):
                end_state = start
                for m in moves:
                    end_state = end_state.play(m)
                captured_total = start.board.count(-1) - end_state.board.count(-1)
                self.assertGreaterEqual(captured_total, 6, f"{pid} 正解走完应提吃至少 6 颗白子")

                s1 = start.play(moves[0])
                seen = set()
                w_groups = []
                for idx, val in enumerate(s1.board):
                    if val == -1 and idx not in seen:
                        grp, _ = group(s1.board, idx)
                        seen.update(grp)
                        w_groups.append((grp, liberties(s1.board, idx)))

                big_groups = [(grp, libs) for grp, libs in w_groups if len(grp) >= 6]
                if big_groups:
                    target_grp, target_libs = max(big_groups, key=lambda item: len(item[0]))
                    self.assertTrue(target_libs, f"{pid} 目标白块应有剩余气点")
                    for w2 in sorted(target_libs):
                        try:
                            s2 = s1.play(w2)
                        except ValueError:
                            continue
                        can_capture_big = False
                        for b3 in s2.empty:
                            try:
                                s3 = s2.play(b3)
                            except ValueError:
                                continue
                            if s2.board.count(-1) - s3.board.count(-1) >= 6:
                                can_capture_big = True
                                break
                        self.assertTrue(can_capture_big, f"{pid} 黑1后白走 {w2}，黑应有第3手提吃 >=6 子")
                else:
                    # 接不归：黑 1 后白棋为两块紧邻 3 子块，共享虎口连接点
                    atari_or_tight = [(grp, libs) for grp, libs in w_groups if len(grp) >= 3 and len(libs) <= 2]
                    self.assertGreaterEqual(len(atari_or_tight), 2, f"{pid} 接不归黑1后应迫使两块白棋受制")
                    all_libs = set()
                    for _, libs in atari_or_tight:
                        all_libs.update(libs)
                    for w2 in sorted(all_libs):
                        s2 = s1.play(w2)
                        # 若白连成 >=6 子大块，黑 3 直接提吃 >=6 子；若白未连，黑 3 直接提吃至少 3 子
                        merged_big = any(
                            val == -1 and len(group(s2.board, idx)[0]) >= 6
                            for idx, val in enumerate(s2.board)
                        )
                        threshold = 6 if merged_big else 3
                        can_cap = False
                        for b3 in s2.empty:
                            try:
                                s3 = s2.play(b3)
                            except ValueError:
                                continue
                            if s2.board.count(-1) - s3.board.count(-1) >= threshold:
                                can_cap = True
                                break
                        self.assertTrue(can_cap, f"{pid} 黑1后白走 {w2}，黑第3手应能提吃 >= {threshold} 子")

            elif pid == "go_9_5":
                s1 = start.play(72)
                for w2, b3 in ((63, 73), (73, 63)):
                    s2 = s1.play(w2)
                    s3 = s2.play(b3)
                    self.assertEqual(s2.board.count(-1) - s3.board.count(-1), 6, f"go_9_5 白走 {w2} 后黑走 {b3} 应提吃 6 白")

            elif pid == "go_19_4":
                s1 = start.play(359)
                eye_space = liberties(s1.board, 320)
                self.assertEqual(eye_space, {340, 358, 360}, "go_19_4 黑点 S1 后笠帽四眼位应恰好剩 R1, T1, S2")
                for w2 in sorted(eye_space):
                    s2 = s1.play(w2)
                    b3 = 340 if w2 in (358, 360) else 358
                    s3 = s2.play(b3)
                    rem_libs = liberties(s3.board, 359)
                    self.assertEqual(len(rem_libs), 1, f"go_19_4 白走 {w2}、黑走 {b3} 后黑棋应仅余 1 口气")
                    w4 = next(iter(rem_libs))
                    s4 = s3.play(w4)
                    # 白棋提吃黑2子后，眼位仅余 2 个相邻空点（直二死形，只有 1 只眼）
                    final_eye = liberties(s4.board, 320)
                    self.assertEqual(len(final_eye), 2, "go_19_4 白提后角内仅余直二死形")
                    p_a, p_b = tuple(final_eye)
                    self.assertIn(p_b, neighbors(size)[p_a], "go_19_4 所余两空点必须相邻构成直二")

            elif pid in ("go_9_6", "go_19_5"):
                s1 = start.play(moves[0])
                eyes = (71, 79) if pid == "go_9_6" else (2, 4)
                for pt in eyes:
                    self.assertEqual(s1.board[pt], 0, f"{pid} 真眼点位 {pt} 必须为空")
                self.assertNotIn(eyes[1], neighbors(size)[eyes[0]], f"{pid} 两只真眼必须互不相邻")
                for w2 in eyes:
                    with self.assertRaises(ValueError, msg=f"{pid} 白棋点入真眼 {w2} 应为自杀禁着点"):
                        s1.play(w2)

    def test_puzzle_threat_marks(self):
        """验证 8 道单步技巧题通关后返回 >=2 个空点杀点，VCF 连五题走完返回空杀点。"""
        gomoku_puzzles = [p for p in self.bank.list_puzzles() if p["game"] == "gomoku"]
        one_step_puzzles = [
            p for p in gomoku_puzzles
            if p["category"] in ("双活三", "四三杀", "禁手破局")
        ]
        vcf_puzzles = [p for p in gomoku_puzzles if p["category"] == "VCF追胜"]
        self.assertEqual(len(one_step_puzzles), 8)
        self.assertEqual(len(vcf_puzzles), 4)

        for p in one_step_puzzles:
            size = p["size"]
            mode = forbidden_mode(p["rules"])
            st = from_stones("gomoku", size, p["black"], p["white"], turn=p["turn"], forbidden=mode)
            for m in p["solutions"][0]["moves"]:
                st = st.play(m)
            self.assertFalse(st.winning, f"{p['id']} 单步技巧题走完不应已连五")
            marks = puzzle_threat_marks(st, p["turn"])
            self.assertGreaterEqual(len(marks), 2, f"{p['id']} 通关后应至少返回 2 个杀点")
            for pt in marks:
                self.assertEqual(st.board[pt], 0, f"{p['id']} 杀点 {pt} 必须为空点")

        for p in vcf_puzzles:
            size = p["size"]
            mode = forbidden_mode(p["rules"])
            for sol in p["solutions"]:
                st = from_stones("gomoku", size, p["black"], p["white"], turn=p["turn"], forbidden=mode)
                for m in sol["moves"]:
                    st = st.play(m)
                self.assertTrue(st.winning, f"{p['id']} VCF 走完后必须已连五")
                self.assertEqual(st.result, p["turn"])
                self.assertEqual(puzzle_threat_marks(st, p["turn"]), [], f"{p['id']} 已连五时杀点高亮应为空")

    def test_custom_puzzle_import_export_sgf_and_delete(self):
        # 1. import_json_text 支持单题格式，冲突 ID 自动分配唯一自定义 ID，builtin == False
        single_puzzle = {
            "id": "gomoku_9_1",  # 与内置题 ID 冲突
            "title": "单题导入连五",
            "game": "gomoku",
            "size": 9,
            "rules": "freestyle-9",
            "difficulty": "beginner",
            "category": "自定义",
            "goal": "黑落子连五",
            "turn": 1,
            "black": [40, 41, 42, 43],
            "white": [30, 31, 32],
            "hint": "右端成五",
            "solutions": [{"moves": [44], "comment": "五连获胜！"}],
        }
        res_single = self.bank.import_json_text(json.dumps(single_puzzle, ensure_ascii=False))
        self.assertEqual(res_single["imported"], 1)
        self.assertEqual(res_single["skipped"], 0)
        single_id = res_single["ids"][0]
        self.assertNotEqual(single_id, "gomoku_9_1")
        self.assertTrue(single_id.startswith("custom_"))
        p_single = self.bank.get_puzzle(single_id)
        self.assertIsNotNone(p_single)
        self.assertFalse(p_single["builtin"])

        # 2. import_json_text 支持题包格式，并跳过非法题目计数
        pack_payload = {
            "version": 1,
            "puzzles": [
                {
                    "id": "custom_pack_15_ok",
                    "title": "15路自定义连五",
                    "game": "gomoku",
                    "size": 15,
                    "rules": "freestyle-15",
                    "difficulty": "intermediate",
                    "category": "自定义",
                    "goal": "黑落子连五",
                    "turn": 1,
                    "black": [112, 113, 114, 115],
                    "white": [97, 98, 99],
                    "hint": "补齐五连",
                    "solutions": [{"moves": [116], "comment": "通关！"}],
                },
                {"id": "invalid_missing_fields"},
                "not_a_dict",
            ],
        }
        res_pack = self.bank.import_json_text(json.dumps(pack_payload, ensure_ascii=False))
        self.assertEqual(res_pack["imported"], 1)
        self.assertEqual(res_pack["skipped"], 2)
        pack_id = res_pack["ids"][0]
        self.assertEqual(pack_id, "custom_pack_15_ok")
        self.assertFalse(self.bank.get_puzzle(pack_id)["builtin"])

        # 3. import_sgf_text 解析带 SZ[9]/AB/AW/PL[B]/GN/C 与主线走子的围棋死活题并能判题通关
        sgf_text = "(;FF[4]GM[1]SZ[9]GN[提吃白子练习]PL[B]AB[ba][ab][cb]AW[bb];C[黑先提吃中间白一子];B[bc])"
        res_sgf = self.bank.import_sgf_text(sgf_text)
        self.assertEqual(res_sgf["imported"], 1)
        self.assertEqual(res_sgf["skipped"], 0)
        sgf_id = res_sgf["ids"][0]
        sgf_puzzle = self.bank.get_puzzle(sgf_id)
        self.assertIsNotNone(sgf_puzzle)
        self.assertFalse(sgf_puzzle["builtin"])
        self.assertEqual(sgf_puzzle["game"], "go")
        self.assertEqual(sgf_puzzle["size"], 9)
        self.assertEqual(sgf_puzzle["turn"], 1)
        self.assertEqual(sgf_puzzle["title"], "提吃白子练习")
        self.assertEqual(sgf_puzzle["difficulty"], "unrated")
        self.assertEqual(sgf_puzzle["goal"], "黑先提吃中间白一子")
        ev = PuzzleBank.evaluate_move(sgf_puzzle, [], sgf_puzzle["solutions"][0]["moves"][0])
        self.assertEqual(ev["outcome"], "solved")

        # 4. export_json_text(custom_only=True) 导出合法 JSON 且剥离运行时字段
        exported_text = self.bank.export_json_text(custom_only=True)
        exported_data = json.loads(exported_text)
        self.assertEqual(exported_data["version"], 1)
        exported_items = exported_data["puzzles"]
        self.assertEqual(len(exported_items), 3)
        runtime_fields = ("status", "attempts", "solvedAt", "lastAttemptAt", "builtin")
        for item in exported_items:
            for field in runtime_fields:
                self.assertNotIn(field, item)

        # 5. summary() 返回准确的 customCount、solveRate 与 byGame 分类统计
        self.bank.record_attempt(sgf_id, solved=True)
        sm = self.bank.summary()
        self.assertEqual(sm["total"], 27)
        self.assertEqual(sm["solved"], 1)
        self.assertEqual(sm["customCount"], 3)
        self.assertEqual(sm["solveRate"], int(round(1 * 100 / 27)))
        self.assertEqual(sm["byGame"]["gomoku_9"], {"total": 7, "solved": 0})
        self.assertEqual(sm["byGame"]["gomoku_15"], {"total": 7, "solved": 0})
        self.assertEqual(sm["byGame"]["go_9"], {"total": 7, "solved": 1})
        self.assertEqual(sm["byGame"]["go_19"], {"total": 6, "solved": 0})

        # 6. delete_custom_puzzle 能删自定义题、对内置题返回 False
        self.assertFalse(self.bank.delete_custom_puzzle("gomoku_9_1"))
        self.assertFalse(self.bank.delete_custom_puzzle("nonexistent_id"))
        self.assertTrue(self.bank.delete_custom_puzzle(single_id))
        self.assertIsNone(self.bank.get_puzzle(single_id))
        sm_after = self.bank.summary()
        self.assertEqual(sm_after["customCount"], 2)
        self.assertEqual(sm_after["total"], 26)
        self.assertEqual(sm_after["byGame"]["gomoku_9"]["total"], 6)


if __name__ == "__main__":
    unittest.main()
