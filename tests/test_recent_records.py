"""Test the recent-record actions through the shared desktop flow."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import desk
from rules import PASS, rules_for
from web_desk import WebDesk


class RecentRecordTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(folder.cleanup)
        self.saves = Path(folder.name)
        savedir = patch.object(desk, "SAVES", self.saves)
        savedir.start()
        self.addCleanup(savedir.stop)
        self.root = desk.tk.Tk()
        self.root.withdraw()
        self.web = WebDesk(self.root)
        self.addCleanup(self.close_desk)

    def close_desk(self):
        if self.web is not None:
            self.web.close()
            self.web = None

    def record_file(self, suffix, game, size, moves, *, scored=False, opponent=desk.HUMAN, model=None):
        record_id = f"20260101-010101-{suffix:08x}"
        path = self.saves / (record_id + ".json")
        record = dict(id=record_id, game=game, size=size, rules=rules_for(game, size),
                      opponent=opponent, player=1, moves=moves, branches=[], dead=[],
                      scored=scored, model=model)
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return path

    def refresh(self):
        self.web.dispatch("refreshRecentRecords", {})
        return self.web.snapshot()

    def open_recent(self, path):
        self.web.dispatch("openRecentRecord", {"id": path.stem})
        return self.web.snapshot()

    def test_go_scoring_resumes_and_confirmed_go_opens_in_review(self):
        path = self.record_file(1, "go", 19, [0, PASS, PASS], opponent="KataGo", model="旧版引擎")
        self.assertEqual(self.refresh()["continueRecordId"], path.stem)
        snapshot = self.open_recent(path)
        self.assertEqual((snapshot["mode"], snapshot["moves"], snapshot["canScore"]), ("play", 3, True))
        self.assertFalse(snapshot["busy"])
        self.web.dispatch("score", {})
        self.assertIsNone(self.web.snapshot()["continueRecordId"])
        saved = path.stat().st_mtime_ns
        snapshot = self.open_recent(path)
        self.assertEqual((snapshot["mode"], snapshot["total"], snapshot["canScore"]), ("review", 3, False))
        self.assertEqual(path.stat().st_mtime_ns, saved)

    def test_library_review_opens_each_record_without_resuming(self):
        playing = self.record_file(1, "go", 9, [0, 1])
        scoring = self.record_file(2, "go", 9, [0, PASS, PASS])
        finished = self.record_file(3, "gomoku", 9, [0, 9, 1, 10, 2, 11, 3, 12, 4])
        empty = self.record_file(4, "go", 9, [])
        self.refresh()
        for path, moves in ((playing, [0, 1]), (scoring, [0, PASS, PASS]),
                            (finished, [0, 9, 1, 10, 2, 11, 3, 12, 4]), (empty, [])):
            with self.subTest(record=path.stem):
                content = path.read_bytes()
                with patch.object(self.web, "submit") as submit:
                    self.web.dispatch("openRecentRecord", {"id": path.stem, "review": True})
                snapshot = self.web.snapshot()
                self.assertFalse(snapshot["recentRecordError"])
                self.assertEqual(snapshot["mode"], "review")
                self.assertEqual(self.web.history(), moves)
                self.assertEqual(path.read_bytes(), content)
                submit.assert_not_called()

        self.web.dispatch("openRecentRecord", {"id": scoring.stem, "review": True})
        self.web.dispatch("play", {})
        self.assertTrue(self.web.snapshot()["canScore"])
        self.assertEqual(self.open_recent(playing)["mode"], "play")

    def test_external_json_can_open_directly_in_review(self):
        original = self.record_file(1, "go", 9, [0])
        folder = self.saves / "external"
        folder.mkdir()
        external = folder / "外部棋谱.json"
        external.write_bytes(original.read_bytes())
        content = external.read_bytes()
        with patch.object(self.web, "select_record_file", return_value=str(external)):
            result = self.web.dispatch("openRecord", {"review": True})
        self.assertTrue(result["recordOpened"])
        self.assertEqual((self.web.mode, self.web.history()), ("review", [0]))
        self.assertEqual(external.read_bytes(), content)
        self.web.dispatch("play", {})
        self.assertEqual(self.web.mode, "play")

    def test_review_option_requires_a_boolean(self):
        path = self.record_file(1, "go", 9, [0])
        for action, args in (("openRecord", {"review": "true"}),
                             ("openRecentRecord", {"id": path.stem, "review": 1})):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.web.dispatch(action, args)

    def test_old_and_unavailable_models_remain_browsable(self):
        ready = self.record_file(1, "gomoku", 15, [0, 1])
        old = self.record_file(2, "gomoku", 9, [0, 1], opponent=next(iter(desk.LEGACY_OPPONENTS)))
        missing = self.record_file(3, "gomoku", 15, [0, 1], opponent="初级", model="0" * 64)
        changed = self.record_file(4, "gomoku", 9, [0, 1], opponent=next(iter(desk.CHECKPOINTS)), model="0" * 64)
        self.web.engines.folder = self.saves / "missing-models"
        snapshot = self.refresh()
        rows = {row["id"]: row for row in snapshot["recentRecords"]}
        self.assertEqual([rows[item.stem]["availability"] for item in (ready, old, missing, changed)],
                         ["ready", "legacy", "missing", "missing"])
        self.assertEqual(snapshot["continueRecordId"], ready.stem)
        self.assertEqual(self.open_recent(old)["mode"], "review")
        snapshot = self.open_recent(missing)
        self.assertEqual(snapshot["mode"], "review")
        self.assertIn("权重", snapshot["status"])
        self.assertFalse(snapshot["busy"])

    def test_disappearing_file_or_save_failure_preserves_active_game(self):
        target = self.record_file(1, "gomoku", 9, [0, 1])
        missing = self.record_file(2, "go", 9, [0])
        self.refresh()
        active = self.web.record
        missing.unlink()
        snapshot = self.open_recent(missing)
        self.assertIs(self.web.record, active)
        self.assertNotIn(missing.stem, [row["id"] for row in snapshot["recentRecords"]])
        self.assertIn("找不到", snapshot["recentRecordError"])
        with patch.object(self.web, "save", side_effect=PermissionError):
            snapshot = self.open_recent(target)
        self.assertIs(self.web.record, active)
        self.assertIn("保存", snapshot["recentRecordError"])
        self.assertFalse(self.open_recent(target)["recentRecordError"])

    def test_open_unchanged_file_preserves_timestamp_and_rejects_paths(self):
        path = self.record_file(1, "gomoku", 15, [0, 1])
        saved = path.stat().st_mtime_ns
        self.open_recent(path)
        self.open_recent(path)
        self.assertEqual(path.stat().st_mtime_ns, saved)
        with self.assertRaises(ValueError):
            self.web.dispatch("openRecentRecord", {"id": "../elsewhere.json"})

    def test_continuable_game_below_recent_limit_and_bad_record_warning_clears(self):
        ready = self.record_file(1, "go", 9, [0])
        os.utime(ready, (1700000000, 1700000000))
        won = [0, 9, 1, 10, 2, 11, 3, 12, 4]
        for suffix in range(2, 8):
            self.record_file(suffix, "gomoku", 9, won)
        bad = self.record_file(8, "gomoku", 9, ["x"])
        snapshot = self.refresh()
        self.assertEqual(snapshot["continueRecordId"], ready.stem)
        self.assertEqual(len(snapshot["recentRecords"]), 6)
        self.assertEqual({row["status"] for row in snapshot["recentRecords"]}, {"finished"})
        self.assertIn("1 份棋谱", snapshot["recentRecordsWarning"])
        bad.unlink()
        self.assertFalse(self.refresh()["recentRecordsWarning"])

    def test_saved_game_is_available_on_restart(self):
        self.web.dispatch("newGame", {"game": "gomoku15", "side": "执黑", "opponent": desk.HUMAN})
        self.web.dispatch("place", {"point": 0})
        self.web.dispatch("place", {"point": 1})
        record_id = self.web.record["id"]
        self.close_desk()
        self.root = desk.tk.Tk()
        self.root.withdraw()
        self.web = WebDesk(self.root)
        self.assertEqual(self.web.snapshot()["continueRecordId"], record_id)
        self.web.dispatch("openRecentRecord", {"id": record_id})
        self.assertEqual((self.web.mode, self.web.history()), ("play", [0, 1]))

    def test_external_file_still_opens_through_the_dialog(self):
        original = self.record_file(1, "go", 9, [0])
        folder = self.saves / "external"
        folder.mkdir()
        renamed = original.rename(folder / "外部棋谱.json")
        self.assertFalse(self.refresh()["recentRecords"])
        with patch.object(self.web, "select_record_file", return_value=str(renamed)):
            self.web.dispatch("openRecord", {})
        self.assertEqual((self.web.mode, self.web.history()), ("play", [0]))

    def test_full_library_includes_older_and_renamed_records(self):
        original = self.record_file(1, "go", 19, [0])
        renamed = original.rename(self.saves / "周末对局.JSON")
        os.utime(renamed, (1700000000, 1700000000))
        for suffix in range(2, 9):
            self.record_file(suffix, "gomoku", 15, [0])
        result = self.web.dispatch("listRecords", {})["recordLibrary"]
        self.assertEqual(len(result["records"]), 8)
        self.assertEqual(len(self.web.snapshot()["recentRecords"]), 6)
        self.assertNotIn("recordLibrary", self.web.snapshot())
        row = result["records"][-1].copy()
        self.assertTrue(row.pop("revision", None))
        self.assertEqual(row, dict(id=original.stem, game="go", size=19, title="",
                         moves=1, status="playing", opponent=desk.HUMAN,
                         availability="ready", savedAt=1700000000000))
        self.assertEqual(result["warning"], "")
        self.open_recent(original)
        self.web.dispatch("place", {"point": 1})
        self.assertEqual(json.loads(renamed.read_text(encoding="utf-8"))["moves"], [0, 1])
        self.assertFalse(original.exists())

    def test_unchanged_renamed_record_does_not_overwrite_a_newer_canonical_copy(self):
        original = self.record_file(1, "go", 19, [0])
        renamed = original.rename(self.saves / "周末对局.json")
        self.refresh()
        self.open_recent(original)
        self.record_file(1, "go", 19, [1])
        result = self.web.dispatch("listRecords", {})["recordLibrary"]
        self.assertIn("编号重复", result["warning"])
        self.open_recent(original)
        self.assertEqual(self.web.history(), [1])
        self.assertEqual(json.loads(renamed.read_text(encoding="utf-8"))["moves"], [0])
        self.assertEqual(json.loads(original.read_text(encoding="utf-8"))["moves"], [1])

    def test_save_protects_renamed_record_edited_outside_the_app(self):
        original = self.record_file(1, "go", 19, [0])
        renamed = original.rename(self.saves / "周末对局.json")
        self.refresh()
        self.open_recent(original)
        external = json.loads(renamed.read_text(encoding="utf-8"))
        external["moves"] = [9]
        edited = json.dumps(external)
        renamed.write_text(edited, encoding="utf-8")
        self.web.record["moves"].append(1)
        try:
            with self.assertRaises(OSError):
                self.web.save()
            self.assertEqual(renamed.read_text(encoding="utf-8"), edited)
            self.assertFalse(original.exists())
        finally:
            self.web.record["moves"].pop()

    def test_external_picker_reports_cancel_invalid_and_conflicting_record(self):
        original = self.record_file(1, "go", 9, [0])
        external_dir = self.saves / "external"
        external_dir.mkdir()
        external = external_dir / "外部.json"
        external.write_text("{}", encoding="utf-8")
        before = self.web.record
        with patch.object(self.web, "select_record_file", return_value=""):
            self.assertEqual(self.web.dispatch("openRecord", {}),
                             {"recordOpened": False, "recordOpenError": ""})
        with patch.object(self.web, "select_record_file", return_value=str(external)):
            result = self.web.dispatch("openRecord", {})
        self.assertFalse(result["recordOpened"])
        self.assertTrue(result["recordOpenError"])
        self.assertIs(self.web.record, before)
        data = json.loads(original.read_text(encoding="utf-8"))
        data["moves"] = [4]
        external.write_text(json.dumps(data), encoding="utf-8")
        with patch.object(self.web, "select_record_file", return_value=str(external)):
            self.assertTrue(self.web.dispatch("openRecord", {})["recordOpened"])
        self.assertNotEqual(self.web.record["id"], original.stem)
        self.web.dispatch("place", {"point": 5})
        self.assertEqual(json.loads(original.read_text(encoding="utf-8"))["moves"], [0])
        self.assertEqual(json.loads(external.read_text(encoding="utf-8"))["moves"], [4])

    def manage_args(self, record_id):
        rows = self.web.dispatch("listRecords", {})["recordLibrary"]["records"]
        row = next(row for row in rows if row["id"] == record_id)
        return {key: row[key] for key in ("id", "revision")}

    def test_rename_active_alias_persists_through_autosave_and_can_be_cleared(self):
        original = self.record_file(1, "gomoku", 15, [0])
        alias = original.rename(self.saves / "周末.json")
        args = self.manage_args(original.stem)
        self.open_recent(original)
        result = self.web.dispatch("renameRecord", dict(args, title="  周末对局 🧩  "))
        self.assertFalse(result["recordManageError"])
        self.assertEqual(self.web.snapshot()["recentRecords"][0]["title"], "周末对局 🧩")
        self.web.dispatch("place", {"point": 1})
        saved = json.loads(alias.read_text(encoding="utf-8"))
        self.assertEqual((saved["title"], saved["moves"]), ("周末对局 🧩", [0, 1]))
        self.assertFalse(original.exists())
        result = self.web.dispatch("renameRecord", dict(self.manage_args(original.stem), title=" "))
        self.assertFalse(result["recordManageError"])
        self.assertNotIn("title", json.loads(alias.read_text(encoding="utf-8")))

    def test_rename_inactive_record_keeps_current_board(self):
        target = self.record_file(1, "go", 19, [0])
        args = self.manage_args(target.stem)
        active = self.web.record
        invalid = self.web.dispatch("renameRecord", dict(args, title="x" * 81))
        self.assertTrue(invalid["recordManageError"])
        result = self.web.dispatch("renameRecord", dict(args, title="旧局复盘"))
        self.assertFalse(result["recordManageError"])
        self.assertIs(self.web.record, active)
        self.assertEqual(desk.read_record(target)["title"], "旧局复盘")

    def test_delete_active_record_avoids_autosave_and_refreshes_continue(self):
        path = self.record_file(1, "go", 19, [0])
        other = self.record_file(2, "go", 9, [1])
        args = self.manage_args(path.stem)
        self.open_recent(path)
        recycled = self.saves / "recycled.json.bak"
        with patch.object(desk, "recycle_file", side_effect=lambda target: target.rename(recycled)) as recycle:
            result = self.web.dispatch("deleteRecord", args)
        recycle.assert_called_once_with(path)
        self.assertFalse(result["recordManageError"])
        self.assertEqual(self.web.history(), [])
        self.assertEqual(self.web.snapshot()["continueRecordId"], other.stem)
        self.close_desk()
        self.assertFalse(path.exists())
        self.assertEqual(desk.read_record(recycled)["moves"], [0])

    def test_stale_or_failed_delete_keeps_file_and_active_record(self):
        path = self.record_file(1, "go", 19, [0])
        args = self.manage_args(path.stem)
        self.open_recent(path)
        with patch.object(desk, "recycle_file", side_effect=OSError) as recycle:
            self.assertTrue(self.web.dispatch("deleteRecord", args)["recordManageError"])
            recycle.assert_called_once_with(path)
            recycle.reset_mock()
            self.record_file(1, "go", 19, [0, 4])
            self.assertTrue(self.web.dispatch("deleteRecord", args)["recordManageError"])
            recycle.assert_not_called()
        self.assertEqual(self.web.history(), [0])
        self.assertEqual(desk.read_record(path)["moves"], [0, 4])
