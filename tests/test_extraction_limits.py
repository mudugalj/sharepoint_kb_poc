"""Extraction limits must be explicit, and long-file tail content must remain searchable.

Run: PYTHONPATH=. .venv/bin/python tests/test_extraction_limits.py
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kb import config
from kb.chunker import chunk_section
from kb.db import connect, init_db
from kb.extract import Section, ex_json, ex_pdf, ex_sqlite, ex_xml
from kb.indexer import build_index
from kb.scan import Progress, run_scan
from kb.search import content_search


class ExtractionLimitTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="kb_extract_test_")
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_jsonl_counts_records_after_row_limit_and_marks_truncation(self):
        path = self.root / "records.jsonl"
        path.write_text(
            "\n".join(f'{{"code":"D2_{i}","value":"row {i}"}}' for i in range(4)),
            encoding="utf-8",
        )

        with patch("kb.extract.MAX_ROWS", 2):
            section = ex_json(path)[0]

        self.assertEqual(section.total_rows, 4)
        self.assertEqual(len(section.rows), 2)
        self.assertIn("Only the first 2 rows are indexed", section.note)

    def test_xml_and_sqlite_report_rows_beyond_the_index_cap(self):
        xml_path = self.root / "records.xml"
        xml_path.write_text(
            "<root>" + "".join(f"<row><code>D2_{i}</code></row>" for i in range(4)) + "</root>",
            encoding="utf-8",
        )
        sqlite_path = self.root / "records.sqlite"
        with sqlite3.connect(sqlite_path) as db:
            db.execute("CREATE TABLE records(code TEXT)")
            db.executemany("INSERT INTO records VALUES (?)", [(f"D2_{i}",) for i in range(4)])

        with patch("kb.extract.MAX_ROWS", 2):
            xml_section = ex_xml(xml_path)[0]
            sqlite_section = ex_sqlite(sqlite_path)[0]

        self.assertEqual(xml_section.total_rows, 4)
        self.assertIn("Only the first 2 rows are indexed", xml_section.note)
        self.assertEqual(sqlite_section.total_rows, 4)
        self.assertIn("Only the first 2 rows are indexed", sqlite_section.note)

    def test_text_extraction_note_is_searchable(self):
        chunks = chunk_section(Section(
            trail=["Report"],
            locator="section",
            paras=["Report content."],
            note="Only the first 100 characters are indexed.",
        ))

        self.assertTrue(any("Only the first 100 characters" in text for _, text in chunks))

    def test_pdf_page_cap_limits_work_and_records_partial_extraction(self):
        doc = SimpleNamespace(
            metadata={"title": "Long source"},
            page_count=4,
            get_toc=lambda simple: [],
            close=lambda: None,
        )
        loaded_pages = []
        doc.load_page = lambda page: loaded_pages.append(page) or SimpleNamespace(
            get_text=lambda mode: f"Unique searchable text on page {page + 1}"
        )
        pdf_module = SimpleNamespace(open=lambda path: doc)

        with (
            patch.dict(sys.modules, {"pymupdf": pdf_module}),
            patch("kb.extract.EX", {**config.SETTINGS["extract"], "max_pdf_pages": 2}),
        ):
            sections = ex_pdf(self.root / "large.pdf")

        self.assertEqual(loaded_pages, [0, 1])
        self.assertEqual(len(sections), 2)
        self.assertIn("Only the first 2 of 4 PDF pages", sections[-1].note)

    def test_long_markdown_tail_is_retrievable(self):
        previous_db = config.SETTINGS["db_path"]
        previous_reports = config.SETTINGS["reports_dir"]
        previous_graphify = config.SETTINGS["graphify"]
        previous_use_llm = config.SETTINGS["tagging"]["use_llm"]
        config.SETTINGS["db_path"] = str(self.root / "long_file.sqlite")
        config.SETTINGS["reports_dir"] = str(self.root / "reports")
        config.SETTINGS["graphify"] = {
            **previous_graphify, "output_dir": str(self.root / "graphify"),
        }
        config.SETTINGS["tagging"]["use_llm"] = False
        try:
            docs = self.root / "docs"
            docs.mkdir()
            body = "# Long report\n\n" + ("Routine text about monthly reporting and reconciliations.\n\n" * 2500)
            body += "\nThe unique conclusion marker is rarequasarneedle in the final section.\n"
            (docs / "long_report.md").write_text(body, encoding="utf-8")
            init_db()
            run_scan(root=docs, progress=Progress(log_dir=self.root / "logs"))

            with connect() as db:
                db.execute("UPDATE files SET kb_relevant='Y', primary_domain='Data' WHERE name='long_report.md'")
                build_index(db)
                hits = content_search(db, "rarequasarneedle", limit=10)

            self.assertTrue(any("rarequasarneedle" in hit["text"] for hit in hits))
        finally:
            config.SETTINGS["db_path"] = previous_db
            config.SETTINGS["reports_dir"] = previous_reports
            config.SETTINGS["graphify"] = previous_graphify
            config.SETTINGS["tagging"]["use_llm"] = previous_use_llm


if __name__ == "__main__":
    unittest.main()
