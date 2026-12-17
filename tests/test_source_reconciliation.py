from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from kb.reconcile import reconcile_source


class SourceReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kb_reconcile_test_")
        self.root = Path(self.temp.name) / "source"
        self.root.mkdir()
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE files (id INTEGER, path TEXT, size INTEGER, mtime REAL, status TEXT, "
            "kb_relevant TEXT, primary_domain TEXT, doc_type TEXT, deleted INTEGER, prepared_from INTEGER)"
        )

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def add_db_file(self, file_id, path, size, mtime, status="Indexed", relevant="Y",
                    domain="Data", doc_type="Data Mapping", deleted=0):
        self.conn.execute(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,NULL)",
            (file_id, path, size, mtime, status, relevant, domain, doc_type, deleted),
        )

    def test_reports_new_changed_missing_and_metadata_gaps_without_writing(self):
        unchanged = self.root / "unchanged.md"
        unchanged.write_text("current", encoding="utf-8")
        changed = self.root / "changed.md"
        changed.write_text("longer source", encoding="utf-8")
        new = self.root / "new.md"
        new.write_text("new", encoding="utf-8")
        review = self.root / "review.md"
        review.write_text("review", encoding="utf-8")
        incomplete = self.root / "incomplete.md"
        incomplete.write_text("incomplete", encoding="utf-8")
        pending = self.root / "pending.md"
        pending.write_text("pending", encoding="utf-8")
        mtime = unchanged.stat().st_mtime

        self.add_db_file(1, "unchanged.md", unchanged.stat().st_size, mtime)
        self.add_db_file(2, "changed.md", 1, changed.stat().st_mtime)
        self.add_db_file(3, "missing.md", 10, mtime)
        self.add_db_file(4, "review.md", review.stat().st_size, review.stat().st_mtime, relevant="Review")
        self.add_db_file(5, "incomplete.md", incomplete.stat().st_size, incomplete.stat().st_mtime, domain=None)
        self.add_db_file(6, "pending.md", pending.stat().st_size, pending.stat().st_mtime, status="Inventoried")
        before = self.conn.execute("SELECT id, path, size, mtime, status, deleted FROM files ORDER BY id").fetchall()

        report = reconcile_source(self.conn, self.root)

        self.assertEqual(report["counts"]["new"], 1)
        self.assertEqual(report["counts"]["changed"], 1)
        self.assertEqual(report["counts"]["missing"], 1)
        self.assertEqual(report["counts"]["metadata_review"], 1)
        self.assertEqual(report["counts"]["metadata_incomplete"], 1)
        self.assertEqual(report["counts"]["needs_processing"], 3)
        self.assertEqual(report["counts"]["source_files"], 6)
        self.assertEqual(
            [tuple(row) for row in before],
            [tuple(row) for row in self.conn.execute("SELECT id, path, size, mtime, status, deleted FROM files ORDER BY id")],
        )
        self.assertIn("does not read file contents", report["comparison"])
        self.assertTrue(report["complete"])

    def test_reports_unfinished_and_incomplete_index_metadata(self):
        pending = self.root / "pending.md"
        pending.write_text("pending", encoding="utf-8")
        incomplete = self.root / "incomplete.md"
        incomplete.write_text("incomplete", encoding="utf-8")
        excluded = self.root / "excluded.md"
        excluded.write_text("excluded", encoding="utf-8")
        self.add_db_file(1, "pending.md", pending.stat().st_size, pending.stat().st_mtime, status="Inventoried")
        self.add_db_file(2, "incomplete.md", incomplete.stat().st_size, incomplete.stat().st_mtime, domain=None)
        self.add_db_file(3, "excluded.md", excluded.stat().st_size, excluded.stat().st_mtime,
                         status="Tagged", relevant="N")

        report = reconcile_source(self.conn, self.root)

        self.assertEqual(report["counts"]["needs_processing"], 1)
        self.assertEqual(report["counts"]["metadata_incomplete"], 1)
        self.assertEqual(report["details"]["needs_processing"][0]["path"], "pending.md")
        self.assertEqual(report["details"]["metadata_incomplete"][0]["path"], "incomplete.md")

    def test_missing_source_root_is_an_explicit_error(self):
        with self.assertRaises(FileNotFoundError):
            reconcile_source(self.conn, self.root / "not-present")

    def test_reappeared_tombstone_is_reported_as_new_not_missing(self):
        restored = self.root / "restored.md"
        restored.write_text("restored", encoding="utf-8")
        self.add_db_file(1, "restored.md", 8, restored.stat().st_mtime, deleted=1)
        self.add_db_file(2, "previously-removed.md", 8, restored.stat().st_mtime, deleted=1)

        report = reconcile_source(self.conn, self.root)

        self.assertEqual(report["counts"]["new"], 1)
        self.assertEqual(report["counts"]["missing"], 0)
        self.assertEqual(report["counts"]["database_files"], 0)

    def test_details_are_bounded_and_report_truncated_counts(self):
        for i in range(3):
            path = self.root / f"new-{i}.md"
            path.write_text(str(i), encoding="utf-8")

        report = reconcile_source(self.conn, self.root, detail_limit=1)

        self.assertEqual(report["counts"]["new"], 3)
        self.assertEqual(len(report["details"]["new"]), 1)
        self.assertEqual(report["truncated"]["new"], 2)


if __name__ == "__main__":
    unittest.main()
