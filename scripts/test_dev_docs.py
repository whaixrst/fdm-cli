"""Regression coverage for the local handbook tools."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_dev_docs as docs
import generate_dev_index as index


class Handbook(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.page = self.root / "index.md"
        for package in ("src/fdm", "tests"):
            (self.root / package).mkdir(parents=True)
        (self.root / "src/fdm/run.py").write_text(
            "def start(): pass\n", encoding="utf-8"
        )
        (self.root / "tests/test_run.py").write_text(
            "class Run:\n    def test_start(self): pass\n", encoding="utf-8"
        )

    def check(self, text):
        self.page.write_text(text, encoding="utf-8")
        return list(docs.problems(self.page, self.root))

    def test_valid_references(self):
        self.assertEqual(
            self.check(
                "[run](src/fdm/run.py) `run.py::start` `tests/test_run.py::test_start`"
            ),
            [],
        )

    def test_broken_link_and_missing_file(self):
        self.assertEqual(len(self.check("[gone](gone.md) `other.py::start`")), 2)

    def test_symbol_must_belong_to_named_file(self):
        self.assertEqual(
            len(self.check("`run.py::test_start` `tests/test_run.py::test_old`")), 2
        )

    def test_navigation_requires_a_test(self):
        self.page = self.root / "docs/dev/index.md"
        self.page.parent.mkdir(parents=True)
        self.assertEqual(len(self.check("| [run](index.md) | `run.py::start` | |")), 1)

    def test_stale_or_absent_index(self):
        with patch.object(index, "OUTPUT", self.page):
            self.assertFalse(index.current("new"))
            self.page.write_text("old", encoding="utf-8")
            self.assertFalse(index.current("new"))
            self.assertTrue(index.current("old"))
