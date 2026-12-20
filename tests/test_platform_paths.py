"""Cross-platform path behavior that does not require PDF dependencies."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_pipeline import infer_journal


class JournalPathTests(unittest.TestCase):
    def test_posix_nature_directory(self):
        self.assertEqual(infer_journal("/data/Nature/manuscript.pdf"), "Nature")

    def test_windows_nature_directory(self):
        self.assertEqual(infer_journal(r"C:\data\Nature\manuscript.pdf"), "Nature")

    def test_case_insensitive_directory(self):
        self.assertEqual(infer_journal(r"D:\DATA\nature\manuscript.pdf"), "Nature")

    def test_non_nature_path_is_empty(self):
        self.assertEqual(infer_journal(r"C:\data\other\manuscript.pdf"), "")

    def test_filename_containing_nature_is_not_a_directory_match(self):
        self.assertEqual(infer_journal("/data/nature_methods_manuscript.pdf"), "")


if __name__ == "__main__":
    unittest.main()
