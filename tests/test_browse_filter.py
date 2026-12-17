"""Browse file text filtering across indexed metadata."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from kb import config
from kb.db import connect, init_db

_IMPORT_DB = tempfile.TemporaryDirectory(prefix="kb_browse_import_")
config.SETTINGS["db_path"] = str(Path(_IMPORT_DB.name) / "import.sqlite")
from kb.server import api_files  # noqa: E402


class BrowseFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="kb_browse_test_")
        self.previous_db_path = config.SETTINGS["db_path"]
        config.SETTINGS["db_path"] = str(Path(self.temp_dir.name) / "browse.sqlite")
        init_db()
        with connect() as conn:
            file_id = conn.execute(
                "INSERT INTO files(path,name,ext,folder,status,summary,deleted) VALUES (?,?,?,?,?,?,0)",
                ("lineage/source_to_target.csv", "source_to_target.csv", ".csv", "lineage", "Indexed",
                 "MAS610 reporting field transformation"),
            ).lastrowid
            conn.execute(
                "INSERT INTO files_fts(rowid,name,path,summary,tags) VALUES (?,?,?,?,?)",
                (file_id, "source to target", "lineage/source_to_target.csv",
                 "MAS610 reporting field transformation", "identifier:MAS610"),
            )

    def tearDown(self):
        config.SETTINGS["db_path"] = self.previous_db_path
        self.temp_dir.cleanup()

    def test_search_filter_matches_indexed_metadata_and_identifiers(self):
        result = api_files(q="MAS610")

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["path"], "lineage/source_to_target.csv")

    def test_age_and_size_filters_distinguish_source_age_from_kb_age(self):
        now = time.time()
        old_source = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30 * 86400))
        old_kb = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 900 * 86400))
        with connect() as conn:
            conn.execute(
                "INSERT INTO files(path,name,status,mtime,first_seen,size,deleted) VALUES (?,?,?,?,?,?,0)",
                ("old-source.md", "old-source.md", "Indexed", now - 900 * 86400, old_source, 1024),
            )
            conn.execute(
                "INSERT INTO files(path,name,status,mtime,first_seen,size,deleted) VALUES (?,?,?,?,?,?,0)",
                ("old-kb.md", "old-kb.md", "Indexed", now - 10 * 86400, old_kb, 60 * 1024 * 1024),
            )

        old_sources = api_files(modified_older_than_days=365)
        old_kb_entries = api_files(indexed_older_than_days=365)
        large_files = api_files(min_size_bytes=50 * 1024 * 1024)

        self.assertEqual([item["path"] for item in old_sources["items"]], ["old-source.md"])
        self.assertEqual([item["path"] for item in old_kb_entries["items"]], ["old-kb.md"])
        self.assertEqual([item["path"] for item in large_files["items"]], ["old-kb.md"])
        self.assertIn("source_mtime", old_sources["items"][0])


if __name__ == "__main__":
    unittest.main()
