import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from game_library import (RecordLibrary, is_record_id, is_record_revision,
                          normalize_record_title, read_record, summarize_record)
from rules import PASS, RESUME, rules_for


def record(record_id="20260101-010101-abcdef01", game="go", size=9, moves=None, **extra):
    data = {"id": record_id, "game": game, "size": size,
            "rules": rules_for(game, size), "moves": moves or [], "branches": [],
            "dead": [], "scored": False, "opponent": "本地双人", "player": 1, "model": None}
    data.update(extra)
    return data


class GameLibraryTests(unittest.TestCase):
    def test_id_validation(self):
        self.assertTrue(is_record_id("20260101-010101-abcdef01"))
        for value in (None, 3, "20260101-010101-ABCDEF01", "x20260101-010101-abcdef01"):
            self.assertFalse(is_record_id(value))

    def test_title_normalization_and_invalid_optional_title(self):
        self.assertEqual(normalize_record_title("  对局  "), "对局")
        self.assertEqual(normalize_record_title("   "), "")
        for value in (None, "x" * 81, "a\nb", "a\x00b", "\na", "\u2028", "\ud800"):
            with self.assertRaises(ValueError):
                normalize_record_title(value)
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            path = Path(temp) / "record.json"
            item = record(moves=[0], title="bad\ntitle")
            path.write_text(json.dumps(item), encoding="utf-8")
            loaded = read_record(path)
            self.assertEqual(loaded["moves"], [0])
            self.assertNotIn("title", loaded)
            item.pop("title")
            path.write_text(json.dumps(item), encoding="utf-8")
            self.assertNotIn("title", read_record(path))

    def test_read_legacy_size_and_validate_branch_and_dead(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            item = record()
            item.pop("size")
            path = Path(temp) / "record.json"
            path.write_text(json.dumps(item), encoding="utf-8")
            self.assertEqual(read_record(path)["size"], 9)
            item["branches"] = [{"ply": 0, "moves": [999]}]
            path.write_text(json.dumps(item), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_record(path)

    def test_summary_go_double_pass_resume_and_scored(self):
        item = record(moves=[PASS, PASS])
        summary = summarize_record(item)
        self.assertEqual(summary["status"], "scoring")
        self.assertEqual(summary["moves"], 2)
        self.assertEqual((summary["opponent"], summary["model"]), ("本地双人", None))
        item["moves"].append(RESUME)
        self.assertEqual(summarize_record(item)["status"], "playing")
        self.assertEqual(summarize_record(item)["moves"], 2)
        item["moves"] = [PASS, PASS]
        item["scored"] = True
        self.assertEqual(summarize_record(item)["status"], "finished")

    def test_gomoku_win_summary_is_finished(self):
        moves = [0, 9, 1, 10, 2, 11, 3, 12, 4]
        summary = summarize_record(record(game="gomoku", moves=moves))
        self.assertEqual(summary["status"], "finished")
        self.assertEqual(summary["moves"], 9)

    def test_library_orders_by_real_mtime_and_ignores_bad_named_files(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            ids = ["20260101-010101-abcdef01", "20260101-010101-abcdef02"]
            for record_id in ids:
                (root / f"{record_id}.json").write_text(json.dumps(record(record_id)), encoding="utf-8")
            (root / "notes.json").write_text("{}", encoding="utf-8")
            (root / "20260101-010101-abcdef03.json").write_text("{", encoding="utf-8")
            now = 1_800_000_000_000_000_000
            os.utime(root / f"{ids[0]}.json", ns=(now, now))
            os.utime(root / f"{ids[1]}.json", ns=(now, now))
            library = RecordLibrary(root)
            summaries, failures = library.refresh()
            self.assertEqual([item["id"] for item in summaries], list(reversed(ids)))
            self.assertEqual(failures, 1)

    def test_refresh_retries_failed_read_and_detects_change_delete(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            record_id = "20260101-010101-abcdef01"
            path = root / f"{record_id}.json"
            path.write_text("{", encoding="utf-8")
            library = RecordLibrary(root)
            self.assertEqual(library.refresh()[1], 1)
            path.write_text(json.dumps(record(record_id, moves=[0])), encoding="utf-8")
            self.assertEqual(library.refresh()[0][0]["moves"], 1)
            path.unlink()
            self.assertEqual(library.refresh(), ([], 0))

    def test_read_saved_checks_id_and_symlink(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp, tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as outside:
            root, external = Path(temp), Path(outside)
            record_id = "20260101-010101-abcdef01"
            (root / f"{record_id}.json").write_text(json.dumps(record(record_id)), encoding="utf-8")
            self.assertEqual(RecordLibrary(root).read_saved(record_id)["id"], record_id)
            other = "20260101-010101-abcdef02"
            try:
                (external / "target.json").write_text(json.dumps(record(other)), encoding="utf-8")
                (root / f"{other}.json").symlink_to(external / "target.json")
            except (OSError, NotImplementedError):
                return
            with self.assertRaises((ValueError, FileNotFoundError)):
                RecordLibrary(root).read_saved(other)

    def test_missing_directory_is_empty(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            self.assertEqual(RecordLibrary(Path(temp) / "missing").refresh(), ([], 0))

    def test_custom_names_duplicates_and_published_entry(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            record_id = "20260101-010101-abcdef01"
            custom = root / "My Saved Game.JsOn"
            custom.write_text(json.dumps(record(record_id, moves=[0])), encoding="utf-8")
            library = RecordLibrary(root)
            summaries, failures = library.refresh()
            self.assertEqual(failures, 0)
            self.assertEqual(summaries[0]["savedAt"], custom.stat().st_mtime_ns // 1_000_000)
            self.assertEqual(library.duplicate_count, 0)
            self.assertEqual(library.read_saved_entry(record_id)[1], custom)

            canonical = root / f"{record_id}.json"
            canonical.write_text(json.dumps(record(record_id, moves=[0, 1])), encoding="utf-8")
            summaries, failures = library.refresh()
            self.assertEqual(failures, 0)
            self.assertEqual(library.duplicate_count, 1)
            self.assertEqual(library.read_saved_entry(record_id)[1], canonical)
            custom.unlink()
            canonical.unlink()
            self.assertEqual(library.refresh(), ([], 0))
            self.assertEqual(library.duplicate_count, 0)

    def test_read_saved_entry_does_not_switch_after_published_file_changes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            record_id = "20260101-010101-abcdef01"
            named = root / "custom.json"
            named.write_text(json.dumps(record(record_id)), encoding="utf-8")
            library = RecordLibrary(root)
            library.refresh()
            named.write_text(json.dumps(record(record_id, moves=[0])), encoding="utf-8")
            with self.assertRaises(ValueError):
                library.read_saved_entry(record_id)

    def test_managed_revision_requires_publication_and_rejects_stale_or_duplicate(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            record_id = "20260101-010101-abcdef01"
            custom = root / "custom.json"
            custom.write_text(json.dumps(record(record_id)), encoding="utf-8")
            library = RecordLibrary(root)
            with self.assertRaises(ValueError):
                library.read_managed(record_id, "a" * 64)
            summaries, _ = library.refresh()
            revision = summaries[0]["revision"]
            self.assertTrue(is_record_revision(revision))
            self.assertEqual(library.read_managed(record_id, revision)[1], custom)
            canonical = root / f"{record_id}.json"
            canonical.write_text(json.dumps(record(record_id, moves=[0])), encoding="utf-8")
            library.refresh()
            with self.assertRaises(ValueError):
                library.read_managed(record_id, revision)

    def test_atomic_local_write_create_update_and_stale_protection(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp) / "games"
            library = RecordLibrary(root)
            path = root / "saved.json"
            first = record()
            library.write_local(path, first)
            self.assertTrue(root.is_dir())
            with self.assertRaises(FileExistsError):
                library.write_local(path, first)
            updated = record(moves=[0])
            library.write_local(path, updated, previous=first)
            with self.assertRaises(OSError):
                library.write_local(path, first, previous=first)
            self.assertEqual(library.read_local(path)["moves"], [0])

    def test_read_local_requires_direct_regular_json(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            record_id = "20260101-010101-abcdef01"
            path = root / "custom.JSON"
            path.write_text(json.dumps(record(record_id)), encoding="utf-8")
            library = RecordLibrary(root)
            self.assertEqual(library.read_local(path)["id"], record_id)
            with self.assertRaises(ValueError):
                library.read_local(root / ".." / "outside.json")


if __name__ == "__main__":
    unittest.main()
