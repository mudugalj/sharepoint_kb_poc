"""Text2SQL uses schema-only prompts and a read-only, table-scoped SQLite authorizer."""
from __future__ import annotations

import json
import os
import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook
import yaml

from kb import config, text2sql
from kb.db import connect, init_db
from kb.inventory import sha256


class Text2SQLTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="kb_text2sql_")
        self.previous_db_path = config.SETTINGS["db_path"]
        self.previous_source_root = config.SETTINGS["source"]["root"]
        self.previous_structured_data = config.SETTINGS.get("structured_data")
        self.source_root = Path(self.temp_dir.name) / "source"
        self.source_root.mkdir()
        self.structured_root = self.source_root / "queryable"
        self.structured_root.mkdir()
        config.SETTINGS["db_path"] = str(Path(self.temp_dir.name) / "query.sqlite")
        config.SETTINGS["source"]["root"] = str(self.source_root)
        config.SETTINGS["structured_data"] = {"folder": "queryable"}
        init_db()

    def tearDown(self):
        config.SETTINGS["db_path"] = self.previous_db_path
        config.SETTINGS["source"]["root"] = self.previous_source_root
        if self.previous_structured_data is None:
            config.SETTINGS.pop("structured_data", None)
        else:
            config.SETTINGS["structured_data"] = self.previous_structured_data
        self.temp_dir.cleanup()

    def _message(self, sql: str):
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps({
                "sql": sql, "explanation": "Counts records grouped by frequency.",
                "assumptions": [], "clarifying_question": "",
            }))],
            stop_reason="end_turn",
        )

    def _index_file(self, path: Path) -> int:
        relative = path.relative_to(self.source_root).as_posix()
        stat = path.stat()
        with connect() as conn:
            return conn.execute(
                "INSERT INTO files(path,name,ext,size,mtime,content_hash,status,kb_relevant,first_seen) "
                "VALUES (?,?,?,?,?,?,'Indexed','Y','2026-01-01')",
                (relative, path.name, path.suffix.lower(), stat.st_size, stat.st_mtime, sha256(path)),
            ).lastrowid

    def test_ask_sql_queries_selected_csv_without_sending_data_values_to_model(self):
        csv_path = self.structured_root / "lineage.csv"
        csv_path.write_text(
            "report,frequency,source_table\nR1,Quarterly,accounts\nR2,Monthly,loans\nR3,Quarterly,deposits\n",
            encoding="utf-8",
        )
        file_id = self._index_file(csv_path)

        captured = {}

        def fake_create(_job, _purpose, _system, messages, _schema):
            captured["prompt"] = messages[0]["content"]
            return self._message(
                "SELECT frequency, COUNT(*) AS reports FROM dataset_1 GROUP BY frequency ORDER BY frequency"
            )

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create", side_effect=fake_create):
            result = text2sql.query_files("Count reports by frequency", [file_id])

        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["rows"], [["Monthly", "1"], ["Quarterly", "2"]])
        self.assertEqual(result["sources"][0]["path"], "queryable/lineage.csv")
        self.assertNotIn("R1", captured["prompt"])
        self.assertNotIn("Quarterly", captured["prompt"])

    def test_ask_sql_authorizer_rejects_unselected_tables(self):
        csv_path = self.structured_root / "lineage.csv"
        csv_path.write_text("report,frequency\nR1,Quarterly\n", encoding="utf-8")
        file_id = self._index_file(csv_path)

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create", return_value=self._message("SELECT name FROM files")):
            with self.assertRaisesRegex(ValueError, "blocked or failed"):
                text2sql.query_files("List file names", [file_id])

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create", return_value=self._message("DELETE FROM dataset_1")):
            with self.assertRaisesRegex(ValueError, "safe SELECT"):
                text2sql.query_files("Delete rows", [file_id])

    def test_only_files_under_configured_folder_are_queryable(self):
        csv_path = self.source_root / "general.csv"
        csv_path.write_text("report,frequency\nR1,Monthly\n", encoding="utf-8")
        file_id = self._index_file(csv_path)

        self.assertEqual(text2sql.structured_sources(), [])
        with patch.object(text2sql, "has_api_key", return_value=True):
            with self.assertRaisesRegex(ValueError, "configured folder"):
                text2sql.query_files("Count reports", [file_id])

    def test_selected_excel_workbook_can_be_queried(self):
        workbook_path = self.structured_root / "lineage.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["report", "frequency"])
        sheet.append(["R1", "Monthly"])
        sheet.append(["R2", "Quarterly"])
        workbook.save(workbook_path)
        workbook.close()
        file_id = self._index_file(workbook_path)

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create", return_value=self._message(
                    "SELECT frequency, COUNT(*) AS reports FROM dataset_1 GROUP BY frequency ORDER BY frequency"
                )):
            result = text2sql.query_files("Count reports by frequency", [file_id])

        self.assertEqual(result["rows"], [["Monthly", "1"], ["Quarterly", "1"]])
        self.assertEqual(result["sources"][0]["path"], "queryable/lineage.xlsx")

    def test_schema_lookup_config_supplies_stable_tables_and_join_rules(self):
        (self.structured_root / "reports.csv").write_text(
            "report_code,product_code\nMAS610_B1,SYN-TERM-LOAN\n", encoding="utf-8",
        )
        (self.structured_root / "products.csv").write_text(
            "product_code,product_name\nSYN-TERM-LOAN,Term loan\n", encoding="utf-8",
        )
        schema_path = Path(self.temp_dir.name) / "structured-schema.yaml"
        schema_path.write_text(yaml.safe_dump({
            "datasets": [
                {"file": "reports.csv", "table": "report_catalog", "description": "Synthetic report map",
                 "grain": "one row per report", "primary_key": ["report_code"],
                 "columns": {"report_code": "Report identifier", "product_code": "Product key"}},
                {"file": "products.csv", "table": "product_dimension", "description": "Product lookup",
                 "grain": "one row per product", "primary_key": ["product_code"],
                 "columns": {"product_code": "Product key", "product_name": "Product label"}},
            ],
            "joins": [{
                "name": "report to product",
                "tables": ["report_catalog", "product_dimension"],
                "cardinality": "many-to-one",
                "on": [["product_code", "product_code"]],
            }],
        }), encoding="utf-8")
        config.SETTINGS["structured_data"]["schema_file"] = str(schema_path)
        report_id = self._index_file(self.structured_root / "reports.csv")
        product_id = self._index_file(self.structured_root / "products.csv")

        captured = {}

        def fake_create(_job, _purpose, _system, messages, _schema):
            captured["prompt"] = messages[0]["content"]
            return self._message(
                "SELECT r.report_code, p.product_name FROM report_catalog r "
                "JOIN product_dimension p ON r.product_code = p.product_code"
            )

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create", side_effect=fake_create):
            result = text2sql.query_files("Which product is in MAS610_B1?", [report_id, product_id])

        self.assertEqual(result["rows"], [["MAS610_B1", "Term loan"]])
        self.assertIn("report_catalog.product_code = product_dimension.product_code", captured["prompt"])
        self.assertIn("Synthetic report map", captured["prompt"])
        self.assertNotIn("Term loan", captured["prompt"])

    def test_configured_lineage_fixture_is_self_contained_and_marked_synthetic(self):
        sample_rows = {
            "mas610_report_catalog.csv": {
                "report_code": "MAS610_B1", "report_name": "Synthetic report",
                "report_cell": "B1-C08", "reporting_frequency": "Quarterly",
                "product_code": "SYN-TERM-LOAN", "counterparty_group": "CORPORATE",
                "country_code": "SG", "synthetic_status": "synthetic",
            },
            "product_counterparty_dimensions.csv": {
                "product_code": "SYN-TERM-LOAN", "product_name": "Term loan",
                "product_family": "Loan", "product_category": "Term",
                "counterparty_group": "CORPORATE", "counterparty_segment": "Business",
                "country_code": "SG", "country_name": "Singapore", "currency_code": "SGD",
                "synthetic_status": "synthetic",
            },
            "mas610_lineage_etl.csv": {
                "lineage_id": "SYN-LINEAGE-1", "report_code": "MAS610_B1",
                "report_cell": "B1-C08", "product_code": "SYN-TERM-LOAN",
                "step_order": "1", "step_name": "Filter active accounts",
                "source_system": "Synthetic source", "input_table": "accounts",
                "input_column": "status", "source_filter": "status = active",
                "join_rule": "synthetic product key", "transformation": "Filter active accounts",
                "target_table": "report_output", "target_column": "B1-C08",
                "aggregation": "", "synthetic_status": "synthetic",
            },
        }
        configured = {item["file"]: item for item in text2sql._schema_config()["datasets"]}
        selected_ids = []
        for name, row in sample_rows.items():
            path = self.structured_root / name
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(configured[name]["columns"]))
                writer.writeheader()
                writer.writerow(row)
            selected_ids.append(self._index_file(path))

        captured = {}

        def fake_create(_job, _purpose, _system, messages, _schema):
            captured["prompt"] = messages[0]["content"]
            return self._message(
                "SELECT r.report_cell, p.product_name, l.step_name FROM report_catalog r "
                "JOIN product_counterparty p ON r.product_code=p.product_code "
                "AND r.counterparty_group=p.counterparty_group AND r.country_code=p.country_code "
                "JOIN report_lineage_etl l ON r.report_code=l.report_code "
                "AND r.report_cell=l.report_cell AND r.product_code=l.product_code "
                "WHERE r.report_code='MAS610_B1' AND r.report_cell='B1-C08' AND l.step_order=1"
            )

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create", side_effect=fake_create):
            result = text2sql.query_files("Trace MAS610_B1 cell B1-C08 from source to product", selected_ids)

        self.assertEqual(result["rows"], [["B1-C08", "Term loan", "Filter active accounts"]])
        self.assertEqual({table["table"] for table in result["tables"]},
                         {"report_catalog", "product_counterparty", "report_lineage_etl"})
        self.assertTrue(result["data_notices"])
        self.assertIn("report_catalog.product_code = product_counterparty.product_code", captured["prompt"])
        self.assertIn("report_lineage_etl.product_code = product_counterparty.product_code", captured["prompt"])
        self.assertNotIn("Term loan", captured["prompt"])
        self.assertNotIn("100000", captured["prompt"])

    def test_changed_source_is_rejected_even_if_size_and_mtime_are_unchanged(self):
        csv_path = self.structured_root / "lineage.csv"
        csv_path.write_text("report,frequency\nR1,Monthly\n", encoding="utf-8")
        file_id = self._index_file(csv_path)
        original_stat = csv_path.stat()
        csv_path.write_text("report,frequency\nR1,January\n", encoding="utf-8")
        self.assertEqual(csv_path.stat().st_size, original_stat.st_size)
        os.utime(csv_path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))

        with patch.object(text2sql, "has_api_key", return_value=True), \
                patch.object(text2sql.llm, "create") as model_call:
            with self.assertRaisesRegex(ValueError, "changed since its last Scan & Index"):
                text2sql.query_files("Count reports", [file_id])

        model_call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
