from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import patch

from kb.scan import scan_assessment


class ScanEstimationTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE files (id INTEGER, size INTEGER, status TEXT, n_chunks INTEGER, "
            "tagged_hash TEXT, text_hash TEXT, content_hash TEXT, tagger TEXT, deleted INTEGER)"
        )
        self.conn.executemany(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?,?,0)",
            [
                (1, 1_048_576, "Inventoried", 0, None, None, "new", None),
                (2, 3_145_728, "Indexed", 5, "same", "same", "same", "rules"),
                (3, 2_097_152, "Skipped", 0, None, None, None, None),
            ],
        )

    def tearDown(self):
        self.conn.close()

    @patch("kb.scan.llm_enabled", return_value=False)
    @patch("kb.scan.estimate", return_value={
        "seconds_per_file": {"Extract": 1.0, "Index": 1.0, "Tag": 1.0},
    })
    def test_assessment_counts_action_work_and_weights_time_by_file_size(self, _estimate, _llm):
        incremental = scan_assessment(self.conn, "incremental")
        rebuild = scan_assessment(self.conn, "reextract")

        self.assertEqual(incremental["files_involved"], 1)
        self.assertEqual(incremental["files_to_extract"], 1)
        self.assertEqual(incremental["size_bytes"], 1_048_576)
        self.assertEqual(incremental["est_seconds"], 2)

        self.assertEqual(rebuild["files_involved"], 2)
        self.assertEqual(rebuild["files_to_extract"], 2)
        self.assertEqual(rebuild["size_bytes"], 4_194_304)
        self.assertGreater(rebuild["est_seconds"], incremental["est_seconds"])

    def test_invalid_action_is_rejected(self):
        with self.assertRaises(ValueError):
            scan_assessment(self.conn, "unknown")


if __name__ == "__main__":
    unittest.main()
