from __future__ import annotations

import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from kb import config
from kb.db import connect, init_db
from kb.scan import Progress, run_scan


class ScanProgressTests(unittest.TestCase):
    def test_file_timings_and_nested_folder_completion_are_tracked(self):
        with tempfile.TemporaryDirectory() as temp:
            progress = Progress(log_dir=Path(temp) / "logs")
            progress.start()
            progress.phase("Extract", 2, paths=["architecture/overview.md", "architecture/data/schema.md"])

            progress.file_done("architecture/overview.md", 0.125, "extracted")
            folders = {item["path"]: item for item in progress.state["folder_progress"]}
            self.assertEqual(folders["architecture"]["done"], 1)
            self.assertEqual(folders["architecture/data"]["done"], 0)
            self.assertFalse(folders["architecture"]["complete"])

            progress.file_done("architecture/data/schema.md", 0.25, "extracted")
            folders = {item["path"]: item for item in progress.state["folder_progress"]}
            self.assertEqual(folders["architecture"]["done"], 2)
            self.assertTrue(folders["architecture"]["complete"])
            self.assertTrue(folders["architecture/data"]["complete"])
            self.assertEqual(progress.state["file_timings"][0]["seconds"], 0.125)
            self.assertEqual(progress.state["done"], 2)
            progress.close("complete")

    def test_inventory_can_update_folder_progress_without_persisting_each_timing(self):
        with tempfile.TemporaryDirectory() as temp:
            progress = Progress(log_dir=Path(temp) / "logs")
            progress.start()
            progress.phase("Inventory")
            progress.set_items(["business/guide.md"])

            progress.file_done("business/guide.md", 0.03, "unchanged", persist=False)

            self.assertEqual(progress.state["recent_file_timings"][0]["outcome"], "unchanged")
            self.assertEqual(progress.state["file_timings"], [])
            self.assertTrue(progress.state["folder_progress"][0]["complete"])
            progress.close("complete")

    def test_scan_persists_extraction_and_tag_timings_without_inventory_rows(self):
        with tempfile.TemporaryDirectory(prefix="kb_scan_timing_test_") as temp:
            root = Path(temp) / "source"
            root.mkdir()
            (root / "guide.md").write_text(
                "# Approved guide\n\n" + ("This source describes an approved procedure and its owner. " * 8),
                encoding="utf-8",
            )
            original_bytes = (root / "guide.md").read_bytes()
            previous_db = config.SETTINGS["db_path"]
            previous_reports = config.SETTINGS["reports_dir"]
            previous_graphify = config.SETTINGS["graphify"]
            config.SETTINGS["db_path"] = str(Path(temp) / "kb.sqlite")
            config.SETTINGS["reports_dir"] = str(Path(temp) / "reports")
            config.SETTINGS["graphify"] = {
                **previous_graphify, "output_dir": str(Path(temp) / "graphify"),
            }
            progress = Progress(log_dir=Path(temp) / "logs")
            try:
                init_db()
                with patch("kb.scan.llm_enabled", return_value=False):
                    run_scan(root=root, progress=progress)
                conn = connect()
                try:
                    records = [dict(row) for row in conn.execute(
                        "SELECT path, phase, seconds FROM scan_file_timings ORDER BY sequence"
                    )]
                finally:
                    conn.close()
                from kb import server
                previous_state = server.SCAN.state.copy()
                previous_log_dir = server.SCAN.log_dir
                try:
                    server.SCAN.log_dir = progress.log_dir
                    server.SCAN.state.clear()
                    server.SCAN.state.update(progress.state)
                    timing_response = server.api_scan_file_timings(limit=1)
                    activity_response = server.api_scan_activity(after=0, limit=100)
                    logs_response = server.api_scan_logs()
                finally:
                    server.SCAN.state.clear()
                    server.SCAN.state.update(previous_state)
                    server.SCAN.log_dir = previous_log_dir
                log_path = progress.log_dir / progress.state["log_file"]
                log_text = log_path.read_text(encoding="utf-8")
                events = [json.loads(line) for line in log_text.splitlines()]
                original_unchanged = (root / "guide.md").read_bytes() == original_bytes
            finally:
                config.SETTINGS["db_path"] = previous_db
                config.SETTINGS["reports_dir"] = previous_reports
                config.SETTINGS["graphify"] = previous_graphify

        self.assertTrue(any(row["phase"] == "Extract" for row in records))
        self.assertTrue(any(row["phase"].startswith("Tag ") for row in records))
        self.assertTrue(all(row["path"] == "guide.md" for row in records))
        self.assertTrue(all(row["seconds"] >= 0 for row in records))
        self.assertFalse(any(row["phase"] == "Inventory" for row in records))
        self.assertEqual(timing_response["total"], len(records))
        self.assertEqual(len(timing_response["items"]), 1)
        self.assertTrue(original_unchanged)
        self.assertTrue(progress.state["log_file"].startswith("scan_"))
        self.assertTrue(progress.state["log_file"].endswith(".jsonl"))
        scan_started = next(event for event in events if event["event"] == "scan_started")
        self.assertEqual(scan_started["methods"]["graphify"], "local Graphify AST for eligible code files; no model calls")
        self.assertEqual(scan_started["methods"]["vector_embeddings"], "not used")
        tag_event = next(event for event in events
                         if event["event"] == "file_stage_completed" and event["stage"].startswith("Tag "))
        self.assertIn("metadata_tags", tag_event["details"])
        self.assertEqual(tag_event["details"]["llm"]["status"], "not_used")
        self.assertNotIn("This source describes", log_text)
        self.assertEqual(activity_response["log_file"], progress.state["log_file"])
        self.assertEqual(logs_response["items"][0]["name"], progress.state["log_file"])

    def test_scan_rejects_output_directories_inside_source_root(self):
        with tempfile.TemporaryDirectory(prefix="kb_scan_output_guardrail_") as temp:
            root = Path(temp) / "source"
            root.mkdir()
            source = root / "guide.md"
            source.write_text("# Source\n\nOriginal content stays in place.\n", encoding="utf-8")
            original_bytes = source.read_bytes()
            progress = Progress(log_dir=root / "logs")

            with self.assertRaisesRegex(ValueError, "must be outside the scanned source root"):
                run_scan(root=root, progress=progress)

            self.assertEqual(source.read_bytes(), original_bytes)
            self.assertFalse((root / "logs").exists())


if __name__ == "__main__":
    unittest.main()
