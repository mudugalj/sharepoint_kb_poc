"""Approval and source-change behavior for prepared Pre-scan copies."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kb import config, prescan
from kb.chunker import store_sections
from kb.db import connect, init_db, text_hash
from kb.extract import extract
from kb.inventory import sha256
from kb.search import file_detail
from kb.scan import Progress, run_scan


class PreScanTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="kb_prescan_")
        self.root = Path(self.temp_dir.name) / "source"
        self.root.mkdir()
        self.output = Path(self.temp_dir.name) / "prepared"
        self.output.mkdir()
        self.previous_db_path = config.SETTINGS["db_path"]
        self.previous_root = config.SETTINGS["source"]["root"]
        self.previous_reports_dir = config.SETTINGS["reports_dir"]
        self.previous_graphify = config.SETTINGS["graphify"]
        self.previous_output = prescan.OUTPUT_DIR
        config.SETTINGS["db_path"] = str(Path(self.temp_dir.name) / "prescan.sqlite")
        config.SETTINGS["source"]["root"] = str(self.root)
        config.SETTINGS["reports_dir"] = str(Path(self.temp_dir.name) / "reports")
        config.SETTINGS["graphify"] = {
            **self.previous_graphify, "output_dir": str(Path(self.temp_dir.name) / "graphify"),
        }
        prescan.OUTPUT_DIR = self.output
        init_db()
        self.source = self.root / "source.md"
        self.source.write_text("# Source\n\nA MAS610 report uses a monthly frequency.\n", encoding="utf-8")
        self.digest = sha256(self.source)
        extractor, sections = extract(self.source)
        with connect() as conn:
            self.file_id = conn.execute(
                "INSERT INTO files(path,name,ext,folder,size,mtime,content_hash,status,extractor,kb_relevant,"
                "primary_domain,doc_type,summary,first_seen,scanned_at) "
                "VALUES (?,?,?,?,?,?,?,'Indexed',?,'Y','Business','Reference','Source record',?,?)",
                ("source.md", "source.md", ".md", "", self.source.stat().st_size, self.source.stat().st_mtime,
                 self.digest, extractor, "2024-01-01T00:00:00Z", "2024-01-01T00:00:00Z"),
            ).lastrowid
            store_sections(conn, self.file_id, sections)
            conn.execute("UPDATE files SET text_hash=? WHERE id=?", (text_hash(conn, self.file_id), self.file_id))
            self.prepared_path = self.output / "report" / "prepared.md"
            self.prepared_path.parent.mkdir(parents=True)
            self.prepared_path.write_text(
                prescan._prepared_markdown("source.md", "Prepared report", sections), encoding="utf-8",
            )
            recommendation = {
                "title": "Prepared report", "suggested_folder": "report", "summary": "Monthly report frequency.",
                "structure_notes": ["Separate definitions from reporting periods."],
                "suggested_headings": ["Reporting frequency"], "limitations": [], "confidence": 0.9,
            }
            conn.execute(
                "INSERT INTO prescan_recommendations(file_id,source_hash,status,recommendation,prepared_path,updated) "
                "VALUES (?,?, 'ready', ?, ?, '2024-01-01T00:00:00Z')",
                (self.file_id, self.digest, json.dumps(recommendation), str(self.prepared_path)),
            )
            conn.commit()

    def tearDown(self):
        config.SETTINGS["db_path"] = self.previous_db_path
        config.SETTINGS["source"]["root"] = self.previous_root
        config.SETTINGS["reports_dir"] = self.previous_reports_dir
        config.SETTINGS["graphify"] = self.previous_graphify
        prescan.OUTPUT_DIR = self.previous_output
        self.temp_dir.cleanup()

    def test_approval_indexes_prepared_copy_and_preserves_original(self):
        result = prescan.decide(self.file_id, "approve")
        self.assertEqual(result["status"], "approved")
        self.assertIn("monthly frequency", self.source.read_text(encoding="utf-8"))
        with connect() as conn:
            detail = file_detail(conn, self.file_id)
            prepared_id = result["prepared_file_id"]
            indexed_ids = {row[0] for row in conn.execute(
                "SELECT DISTINCT c.file_id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid")}
        self.assertEqual(detail["prepared_copy"]["prepared_file_id"], prepared_id)
        self.assertEqual(indexed_ids, {prepared_id})

        prescan.decide(self.file_id, "reject")
        with connect() as conn:
            indexed_ids = {row[0] for row in conn.execute(
                "SELECT DISTINCT c.file_id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid")}
        self.assertEqual(indexed_ids, {self.file_id})

    def test_source_change_invalidates_approval_and_uses_original_again(self):
        approved = prescan.decide(self.file_id, "approve")
        self.source.write_text("# Source\n\nA MAS610 report uses a quarterly frequency.\n", encoding="utf-8")

        def mark_relevant(conn, ids, _use_llm, _progress):
            for file_id in ids:
                conn.execute("UPDATE files SET kb_relevant='Y' WHERE id=?", (file_id,))
            conn.commit()
            return {"tagged": len(ids)}

        with patch("kb.scan.llm_enabled", return_value=False), \
                patch("kb.scan.tag_files", side_effect=mark_relevant):
            result = run_scan(root=self.root, progress=Progress(log_dir=Path(self.temp_dir.name) / "logs"))
        with connect() as conn:
            status = conn.execute(
                "SELECT status FROM prescan_recommendations WHERE file_id=?", (self.file_id,),
            ).fetchone()["status"]
            indexed_ids = {row[0] for row in conn.execute(
                "SELECT DISTINCT c.file_id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid")}
        self.assertEqual(status, "stale")
        self.assertEqual(result["index"]["files_indexed"], 1)
        self.assertEqual(indexed_ids, {self.file_id})
        self.assertNotEqual(approved["prepared_file_id"], self.file_id)

    def test_decision_detecting_source_change_restores_original_index(self):
        approved = prescan.decide(self.file_id, "approve")
        self.source.write_text("# Source\n\nA MAS610 report uses a quarterly frequency.\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "source changed"):
            prescan.decide(self.file_id, "reject")

        with connect() as conn:
            status = conn.execute(
                "SELECT status FROM prescan_recommendations WHERE file_id=?", (self.file_id,),
            ).fetchone()["status"]
            prepared_deleted = conn.execute(
                "SELECT deleted FROM files WHERE id=?", (approved["prepared_file_id"],),
            ).fetchone()["deleted"]
            indexed_ids = {row[0] for row in conn.execute(
                "SELECT DISTINCT c.file_id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid")}
        self.assertEqual(status, "stale")
        self.assertEqual(prepared_deleted, 1)
        self.assertEqual(indexed_ids, {self.file_id})


if __name__ == "__main__":
    unittest.main()
