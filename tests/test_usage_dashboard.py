"""Question-level token and cost reporting.

Run: PYTHONPATH=. .venv/bin/python tests/test_usage_dashboard.py
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kb import config
from kb.db import connect, init_db

_IMPORT_DB = tempfile.TemporaryDirectory(prefix="kb_usage_import_")
config.SETTINGS["db_path"] = str(Path(_IMPORT_DB.name) / "import.sqlite")
from kb.server import api_usage  # noqa: E402


class UsageDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="kb_usage_test_")
        self.previous_db_path = config.SETTINGS["db_path"]
        config.SETTINGS["db_path"] = str(Path(self.temp_dir.name) / "usage.sqlite")
        init_db()

    def tearDown(self):
        config.SETTINGS["db_path"] = self.previous_db_path
        self.temp_dir.cleanup()

    def add_question(self, question: str, usage: dict, reused_from: int | None = None):
        totals = usage["totals"]
        with connect() as conn:
            conn.execute(
                "INSERT INTO qa_log(ts, question, approved_question, reused_from, tokens_in, tokens_out, cost_usd, usage_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("2026-12-17T00:00:00Z", question, question, reused_from, totals["input_tokens"],
                 totals["output_tokens"], totals["cost_usd"], json.dumps(usage)),
            )

    def test_usage_lists_persisted_question_totals_and_stage_breakdown(self):
        usage = {
            "stages": {
                "plan": {"input_tokens": 100, "output_tokens": 20, "cost_usd": 0.001},
                "answer": {"input_tokens": 200, "output_tokens": 80, "cost_usd": 0.003},
            },
            "totals": {"input_tokens": 300, "output_tokens": 100, "cache_read_tokens": 10,
                       "cache_write_tokens": 5, "cost_usd": 0.004},
        }
        self.add_question("How is the report calculated?", usage)

        result = api_usage()

        self.assertNotIn("quality", result)
        self.assertEqual(result["question_usage"]["total"], 1)
        item = result["question_usage"]["items"][0]
        self.assertEqual(item["tokens_in"], 300)
        self.assertEqual(item["tokens_out"], 100)
        self.assertEqual(item["usage"]["stages"]["plan"]["input_tokens"], 100)
        self.assertEqual(item["cost_usd"], 0.004)

    def test_question_history_is_paged_and_reuse_cost_is_recorded_as_zero(self):
        zero = {"stages": {}, "totals": {"input_tokens": 0, "output_tokens": 0,
                                        "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0},
                "reused": True}
        self.add_question("Earlier question", {"stages": {}, "totals": {
            "input_tokens": 12, "output_tokens": 7, "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.001}})
        self.add_question("Reused question", zero, reused_from=1)

        page = api_usage(question_limit=1)
        older = api_usage(question_limit=1, question_offset=1)

        self.assertEqual(page["question_usage"]["total"], 2)
        self.assertEqual(page["question_usage"]["items"][0]["question"], "Reused question")
        self.assertEqual(page["question_usage"]["items"][0]["usage"]["totals"]["cost_usd"], 0)
        self.assertEqual(older["question_usage"]["items"][0]["question"], "Earlier question")


if __name__ == "__main__":
    unittest.main()
