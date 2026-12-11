"""围棋 SGF 导入导出单元测试。"""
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
from sgf import export_sgf, parse_sgf
from web_desk import WebDesk


class SgfTests(unittest.TestCase):
    def test_export_and_parse_9_line_roundtrip(self):
        record = {
            "game": "go",
            "size": 9,
            "player": 1,
            "opponent": "KataGo",
            "title": "测试9路对局",
            "date": "2026-12-11",
            "result": "B+R",
            "moves": [2 * 9 + 2, 6 * 9 + 6, PASS, RESUME, 4 * 9 + 4],
        }
        sgf_str = export_sgf(record)
        self.assertIn("SZ[9]", sgf_str)
        self.assertIn("KM[7.5]", sgf_str)
        self.assertIn(";B[cc]", sgf_str)
        self.assertIn(";W[gg]", sgf_str)
        self.assertIn(";B[]", sgf_str)
        self.assertIn(";W[ee]", sgf_str)

        parsed = parse_sgf(sgf_str)
        self.assertEqual(parsed["game"], "go")
        self.assertEqual(parsed["size"], 9)
        self.assertEqual(parsed["title"], "测试9路对局")
        self.assertEqual(parsed["moves"], [2 * 9 + 2, 6 * 9 + 6, PASS, 4 * 9 + 4])

    def test_export_and_parse_19_line_roundtrip_and_tt_pass(self):
        record = {
            "game": "go",
            "size": 19,
            "player": -1,
            "opponent": "KataGo",
            "title": "19路测试",
            "moves": [3 * 19 + 3, 15 * 19 + 15, PASS],
        }
        sgf_str = export_sgf(record)
        self.assertIn("SZ[19]", sgf_str)
        self.assertIn(";B[dd]", sgf_str)
        self.assertIn(";W[pp]", sgf_str)
        self.assertIn(";B[]", sgf_str)

        parsed = parse_sgf(sgf_str.replace(";B[]", ";B[tt]"))
        self.assertEqual(parsed["size"], 19)
        self.assertEqual(parsed["moves"], [3 * 19 + 3, 15 * 19 + 15, PASS])

    def test_invalid_size_and_non_go_raise(self):
        with self.assertRaises(ValueError):
            export_sgf({"game": "go", "size": 13, "moves": []})
        with self.assertRaises(ValueError):
            parse_sgf("(;GM[1]SZ[13];B[dd])")
        with self.assertRaises(ValueError):
            export_sgf({"game": "gomoku", "size": 15, "moves": []})
        with self.assertRaises(ValueError):
            parse_sgf("(;GM[4]SZ[15];B[hh])")

    def test_parse_ignores_side_variations_and_unescapes(self):
        text = "(;GM[1]SZ[9]GN[对局\\]测试]C[注释\\]内容];B[cc](;W[ee];B[dd])(;W[ff];B[gg]))"
        parsed = parse_sgf(text)
        self.assertEqual(parsed["title"], "对局]测试")
        self.assertEqual(parsed["moves"], [2 * 9 + 2, 4 * 9 + 4, 3 * 9 + 3])

    def test_web_desk_import_and_export_sgf(self):
        with tempfile.TemporaryDirectory() as tmp:
            saves = Path(tmp) / "games"
            saves.mkdir()
            sgf_in = Path(tmp) / "sample.sgf"
            sgf_in.write_text("(;FF[4]GM[1]SZ[9]GN[导入示例];B[cc];W[gg];B[ee])", encoding="utf-8")
            sgf_out = Path(tmp) / "exported.sgf"

            root = tk.Tk()
            try:
                with mock.patch.object(desk_module, "SAVES", saves):
                    app = WebDesk(root)
                    with mock.patch.object(app, "select_sgf_open_file", return_value=str(sgf_in)):
                        result = app.dispatch("importSgf", {})
                    self.assertTrue(result["recordOpened"])
                    self.assertEqual(app.record["game"], "go")
                    self.assertEqual(app.record["size"], 9)
                    self.assertEqual(app.record["title"], "导入示例")
                    self.assertEqual(app.record["moves"], [2 * 9 + 2, 6 * 9 + 6, 4 * 9 + 4])
                    self.assertEqual(app.mode, "review")

                    with mock.patch.object(app, "select_sgf_save_file", return_value=str(sgf_out)):
                        exported = app.dispatch("exportSgf", {})
                    self.assertTrue(exported["sgfExported"])
                    self.assertTrue(sgf_out.exists())
                    reparsed = parse_sgf(sgf_out.read_text(encoding="utf-8"))
                    self.assertEqual(reparsed["moves"], [2 * 9 + 2, 6 * 9 + 6, 4 * 9 + 4])
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
