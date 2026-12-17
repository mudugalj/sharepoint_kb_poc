"""Per-file cleanup report coverage; all writes use a temporary report directory."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kb.quality import write_cleanup_report


class ScanAssessmentTests(unittest.TestCase):
    def test_report_lists_blocked_and_weakly_structured_files_with_actions(self):
        with tempfile.TemporaryDirectory(prefix="kb_assessment_test_") as temp:
            conn = sqlite3.connect(":memory:")
            conn.row_factory = sqlite3.Row
            conn.execute(
                "CREATE TABLE files(id INTEGER, path TEXT, name TEXT, ext TEXT, size INTEGER, status TEXT, "
                "skip_reason TEXT, extractor TEXT, text_chars INTEGER, n_sections INTEGER, n_chunks INTEGER, "
                "quality_flags TEXT, error TEXT, kb_relevant TEXT, confidence REAL, reason TEXT, summary TEXT, deleted INTEGER)"
            )
            conn.executemany(
                "INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (1, "scans/annual.pdf", "annual.pdf", ".pdf", 2_000_000, "Skipped", "no_text",
                     "pdf", 0, 0, 0, None, None, "N", None, None, None, 0),
                    (2, "procedures/operations.docx", "operations.docx", ".docx", 40_000, "Indexed", None,
                     "docx", 20_000, 1, 15, '["low_confidence"]', None, "Y", 0.4,
                     "Unclear source structure", "Operations procedure text", 0),
                    (3, "good/notes.pdf", "notes.pdf", ".pdf", 10_000, "Indexed", None,
                     "pdf", 4_000, 5, 6, '["rules_only"]', None, "Y", 0.9, None, None, 0),
                ],
            )

            with patch("kb.quality.resolve", return_value=Path(temp)):
                report_path = write_cleanup_report(conn)

            report = report_path.read_text(encoding="utf-8")
            conn.close()

        self.assertIn("scans/annual.pdf", report)
        self.assertIn("No searchable text was extracted", report)
        self.assertIn("operations.docx", report)
        self.assertIn("Long prose has little detectable heading structure", report)
        self.assertIn("Suggested Markdown structure", report)
        self.assertNotIn("good/notes.pdf", report)


if __name__ == "__main__":
    unittest.main()
