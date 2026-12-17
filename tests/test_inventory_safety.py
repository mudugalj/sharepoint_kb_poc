from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kb.inventory import run_inventory


class InventorySafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kb_inventory_safety_")
        self.root = Path(self.temp.name) / "source"
        self.root.mkdir()
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT, size INTEGER, mtime REAL, "
            "content_hash TEXT, status TEXT, prepared_from INTEGER, deleted INTEGER DEFAULT 0)"
        )
        self.conn.execute(
            "CREATE TABLE prescan_recommendations (status TEXT, updated TEXT, file_id INTEGER, source_hash TEXT)"
        )
        self.conn.execute(
            "INSERT INTO files (id,path,size,mtime,content_hash,status,prepared_from,deleted) "
            "VALUES (1,'unreadable/previous.csv',10,1.0,'hash','Indexed',NULL,0)"
        )

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def test_incomplete_walk_does_not_mark_unseen_files_deleted(self):
        unreadable = self.root / "unreadable"

        def partial_walk(_root, onerror=None):
            yield str(self.root), ["unreadable"], ["visible.csv"]
            if onerror:
                onerror(PermissionError(13, "Permission denied", str(unreadable)))

        with patch("kb.inventory.os.walk", side_effect=partial_walk):
            with self.assertRaisesRegex(OSError, "refusing to mark unseen files as deleted"):
                run_inventory(self.conn, self.root)

        deleted = self.conn.execute("SELECT deleted FROM files WHERE id=1").fetchone()["deleted"]
        self.assertEqual(deleted, 0)

    def test_missing_source_root_fails_before_deletion_reconciliation(self):
        with self.assertRaises(FileNotFoundError):
            run_inventory(self.conn, self.root / "missing")

        deleted = self.conn.execute("SELECT deleted FROM files WHERE id=1").fetchone()["deleted"]
        self.assertEqual(deleted, 0)


if __name__ == "__main__":
    unittest.main()
