import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from recycle_bin import recycle_file


class RecycleBinTests(unittest.TestCase):
    def test_unsupported_platform_reports_error_without_deleting(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            path = Path(folder) / "isolated-recycle-test.txt"
            path.write_text("recycle test", encoding="utf-8")
            with patch("recycle_bin.os", SimpleNamespace(name="posix")), self.assertRaises(OSError):
                recycle_file(path)
            self.assertEqual(path.read_text(encoding="utf-8"), "recycle test")


if __name__ == "__main__":
    unittest.main()
