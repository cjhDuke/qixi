"""围棋与五子棋统一 SGF 导入导出测试。"""
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import desk as desk_module
from rules import PASS, RESUME
from sgf import decode_sgf, export_sgf, parse_sgf, to_record_moves
from web_desk import WebDesk
from tk_cleanup import close_tk


class SgfCodecTests(unittest.TestCase):
    def test_komi_limits(self):
        for value in ("0", "6.5", "100"):
            with self.subTest(value=value):
                self.assertEqual(parse_sgf(f"(;GM[1]KM[{value}])")["komi"], float(value))
        for value in ("-0.5", "101", "NaN", "inf", "-inf", "1e999"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "贴点"):
                parse_sgf(f"(;GM[1]KM[{value}])")

    def test_go_roundtrip_9_and_default_komi(self):
        record = {
            "id": "20261211-120000-abcdef12",
            "game": "go",
            "size": 9,
            "player": 1,
            "opponent": "KataGo",
            "title": "测试9路对局",
            "moves": [2 * 9 + 2, 6 * 9 + 6, PASS, RESUME, 4 * 9 + 4],
        }
        text = export_sgf(record)
        self.assertIn("GM[1]", text)
        self.assertIn("SZ[9]", text)
        self.assertIn("KM[7.5]", text)
        self.assertIn(";B[cc]", text)
        self.assertIn(";W[gg]", text)
        self.assertIn(";B[]", text)
        self.assertIn(";W[ee]", text)
        self.assertIn("DT[2026-12-11]", text)

        parsed = parse_sgf(text)
        self.assertEqual(parsed["game"], "go")
        self.assertEqual(parsed["size"], 9)
        self.assertEqual(parsed["title"], "测试9路对局")
        self.assertEqual(parsed["komi"], 7.5)
        self.assertEqual(parsed["moves"], [2 * 9 + 2, 6 * 9 + 6, PASS, 4 * 9 + 4])

    def test_go_19_legacy_tt_pass(self):
        parsed = parse_sgf("(;FF[4]GM[1]SZ[19];B[dd];W[pp];B[tt])")
        self.assertEqual(parsed["size"], 19)
        self.assertEqual(parsed["moves"], [3 * 19 + 3, 15 * 19 + 15, PASS])

    def test_gomoku_roundtrip_15_with_derived_result(self):
        moves = []
        for column in range(4):
            moves.append(column * 15 + 7)
            moves.append(column * 15 + 8)
        moves.append(4 * 15 + 7)
        record = {
            "id": "20261211-120000-1234abcd",
            "game": "gomoku",
            "size": 15,
            "player": 1,
            "opponent": "本地双人",
            "moves": moves,
        }
        text = export_sgf(record)
        self.assertIn("GM[4]", text)
        self.assertIn("SZ[15]", text)
        self.assertNotIn("KM[", text)
        self.assertIn("RE[B+R]", text)
        self.assertIn(";B[ha]", text)

        parsed = parse_sgf(text)
        self.assertEqual(parsed["game"], "gomoku")
        self.assertEqual(parsed["size"], 15)
        self.assertEqual(parsed["moves"], moves)
        self.assertEqual(parsed["result"], "B+R")
        self.assertEqual(parsed["komi"], None)

    def test_gomoku_roundtrip_9(self):
        record = {"game": "gomoku", "size": 9, "player": -1, "opponent": "AI",
                  "moves": [0, 1, 9]}
        parsed = parse_sgf(export_sgf(record))
        self.assertEqual(parsed["game"], "gomoku")
        self.assertEqual(parsed["size"], 9)
        self.assertEqual(parsed["moves"], [0, 1, 9])

    def test_parse_keeps_first_variation_and_unescapes(self):
        text = "(;GM[1]SZ[9]GN[对局\\]测试]C[注释\\]内容];B[cc](;W[ee];B[dd])(;W[ff];B[gg]))"
        parsed = parse_sgf(text)
        self.assertEqual(parsed["title"], "对局]测试")
        self.assertEqual(parsed["moves"], [2 * 9 + 2, 4 * 9 + 4, 3 * 9 + 3])

    def test_resumption_is_mapped_to_internal_resume(self):
        text = "(;FF[4]GM[1]SZ[9];B[cc];W[gg];B[];W[];B[ee])"
        parsed = parse_sgf(text)
        self.assertEqual(parsed["moves"], [2 * 9 + 2, 6 * 9 + 6, PASS, PASS, 4 * 9 + 4])
        moves = to_record_moves("go", 9, parsed["moves"])
        self.assertEqual(moves, [2 * 9 + 2, 6 * 9 + 6, PASS, PASS, RESUME, 4 * 9 + 4])
        again = parse_sgf(export_sgf({"game": "go", "size": 9, "moves": moves}))
        self.assertEqual(again["moves"], parsed["moves"])

    def test_rejects_unsupported_shapes(self):
        with self.assertRaises(ValueError):
            export_sgf({"game": "go", "size": 13, "moves": []})
        with self.assertRaises(ValueError):
            parse_sgf("(;GM[1]SZ[13];B[dd])")
        with self.assertRaises(ValueError):
            parse_sgf("(;GM[40]SZ[15];B[hh])")
        with self.assertRaises(ValueError):
            parse_sgf("(;GM[4]SZ[15];B[hh];W[])")
        with self.assertRaises(ValueError):
            parse_sgf("(;GM[1]SZ[9]AB[cc];W[ee])")
        with self.assertRaises(ValueError):
            export_sgf({"game": "gomoku", "size": 15, "moves": [PASS]})

    def test_decode_gb18030(self):
        raw = "(;GM[1]SZ[9]GN[中文标题];B[cc])".encode("gb18030")
        self.assertIn("中文标题", decode_sgf(raw))


class SgfWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saves = Path(self.tmp.name) / "games"
        self.saves.mkdir()
        patcher = mock.patch.object(desk_module, "SAVES", self.saves)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = None
        self.addCleanup(close_tk, self, "app", "root")
        self.app = WebDesk(self.root)

    def test_invalid_komi_does_not_replace_or_save_game(self):
        source = Path(self.tmp.name) / "invalid.sgf"
        source.write_text("(;GM[1]SZ[9]KM[NaN];B[cc])", encoding="utf-8")
        original = self.app.record["id"]
        files = set(self.saves.iterdir())
        with mock.patch.object(self.app, "select_record_file", return_value=str(source)):
            result = self.app.dispatch("openRecord", {})
        self.assertFalse(result["recordOpened"])
        self.assertIn("贴点", result["recordOpenError"])
        self.assertEqual(self.app.record["id"], original)
        self.assertEqual(set(self.saves.iterdir()), files)

    def test_import_go_sgf_and_export_roundtrip(self):
        source = Path(self.tmp.name) / "sample.sgf"
        source.write_text(
            "(;FF[4]GM[1]SZ[9]KM[6.5]PB[小明]PW[小红]GN[导入示例]RE[W+2.5]"
            ";B[cc];W[gg];B[ee])",
            encoding="utf-8",
        )
        with mock.patch.object(self.app, "select_record_file", return_value=str(source)):
            result = self.app.dispatch("openRecord", {})
        self.assertTrue(result["recordOpened"])
        self.assertEqual(result["recordOpenError"], "")
        self.assertEqual(self.app.record["game"], "go")
        self.assertEqual(self.app.record["size"], 9)
        self.assertEqual(self.app.record["komi"], 6.5)
        self.assertEqual(self.app.record["title"], "导入示例")
        self.assertEqual(self.app.record["moves"], [2 * 9 + 2, 6 * 9 + 6, 4 * 9 + 4])
        self.assertEqual(self.app.record["sgf"]["black"], "小明")
        self.assertEqual(self.app.mode, "review")
        self.assertEqual(self.app.cursor, 3)
        self.assertTrue(self.app.snapshot()["canExportSgf"])
        self.assertTrue(list(self.saves.glob("*.json")))

        target = Path(self.tmp.name) / "exported.sgf"
        with mock.patch.object(self.app, "select_sgf_save_file", return_value=str(target)):
            exported = self.app.dispatch("exportSgf", {})
        self.assertTrue(exported["sgfExported"])
        self.assertEqual(exported["sgfExportError"], "")
        parsed = parse_sgf(target.read_text(encoding="utf-8"))
        self.assertEqual(parsed["game"], "go")
        self.assertEqual(parsed["komi"], 6.5)
        self.assertEqual(parsed["black"], "小明")
        self.assertEqual(parsed["white"], "小红")
        self.assertEqual(parsed["result"], "W+2.5")
        self.assertEqual(parsed["moves"], [2 * 9 + 2, 6 * 9 + 6, 4 * 9 + 4])

    def test_import_gomoku_sgf(self):
        source = Path(self.tmp.name) / "gomoku.sgf"
        source.write_text("(;FF[4]GM[4]SZ[15]PB[甲]PW[乙];B[hh];W[hi];B[ii])", encoding="utf-8")
        with mock.patch.object(self.app, "select_record_file", return_value=str(source)):
            result = self.app.dispatch("openRecord", {})
        self.assertTrue(result["recordOpened"])
        self.assertEqual(self.app.record["game"], "gomoku")
        self.assertEqual(self.app.record["size"], 15)
        self.assertEqual(self.app.record["moves"], [7 * 15 + 7, 8 * 15 + 7, 8 * 15 + 8])
        self.assertEqual(self.app.mode, "review")

        target = Path(self.tmp.name) / "gomoku-out.sgf"
        with mock.patch.object(self.app, "select_sgf_save_file", return_value=str(target)):
            exported = self.app.dispatch("exportSgf", {})
        self.assertTrue(exported["sgfExported"])
        parsed = parse_sgf(target.read_text(encoding="utf-8"))
        self.assertEqual(parsed["game"], "gomoku")
        self.assertEqual(parsed["moves"], self.app.record["moves"])


if __name__ == "__main__":
    unittest.main()
