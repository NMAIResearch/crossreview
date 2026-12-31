#!/usr/bin/env python3
"""Crossreview speaks in the third person: no "we" for NMAI Research in its own words."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = re.compile(r"(?<![\w.:|/&=-])(?:[Ww]e|[Oo]urs?|[Uu]s|[Oo]urselves)(?=(?:['’](?:re|ve|ll|d))?(?![\w-]))")
OWN = ("*.md", "docs/*.html", "docs/*.js", "docs/*.txt", "docs/media/*.md", "review-templates/*.md", "tools/*.py",
       ".github/ISSUE_TEMPLATE/*.yml", ".github/workflows/*.yml")


def first_person(text):
    return [" ".join(text[max(0, m.start() - 60):m.end() + 40].split()) for m in WORDS.finditer(text)]


class ThirdPersonTests(unittest.TestCase):
    def test_the_finder_knows_the_words_and_leaves_the_rest(self):
        for text in ("what we read", "Our rubric", "tell us", "we're done"):
            self.assertEqual(len(first_person(text)), 1, text)
        for text in ("the US and the U.S.", "example.org/us/our-work", "your reuse", "hours"):
            self.assertEqual(first_person(text), [], text)

    def test_own_words(self):
        for pattern in OWN:
            paths = sorted(ROOT.glob(pattern))
            self.assertTrue(paths, pattern)
            for path in paths:
                with self.subTest(file=str(path.relative_to(ROOT))):
                    self.assertEqual(first_person(path.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
