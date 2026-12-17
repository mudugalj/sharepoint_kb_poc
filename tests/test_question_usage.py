"""Persist all model-stage token and cost totals with the answered question."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kb import config, llm, qa
from kb.db import connect, init_db


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        return iter(())

    def get_final_message(self):
        return self.message


class QuestionUsageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="kb_question_usage_")
        self.previous_db_path = config.SETTINGS["db_path"]
        config.SETTINGS["db_path"] = str(Path(self.temp_dir.name) / "usage.sqlite")
        init_db()

    def tearDown(self):
        config.SETTINGS["db_path"] = self.previous_db_path
        self.temp_dir.cleanup()

    def test_answer_persists_planner_answer_and_judge_usage_totals(self):
        message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="The answer.", citations=[])],
            usage=SimpleNamespace(input_tokens=200, output_tokens=50, cache_read_input_tokens=10,
                                  cache_creation_input_tokens=5),
            model="answer-model",
            stop_reason="end_turn",
        )
        chunk = {
            "chunk_id": 1, "file_id": 1, "name": "source.csv", "path": "source.csv", "locator": "row 1",
            "heading_path": "Source", "doc_type": "Dataset", "origin": "internal_authored",
            "primary_domain": "Data", "text": "source field to target field",
        }
        plan = {
            "in_scope": True, "understood_question": "How does the field map?", "identifiers": [],
            "answer_outline": [], "candidate_files": [], "_usage": {
                "input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 0,
                "cache_write_tokens": 0, "cost_usd": 0.001,
            },
        }
        judge_usage = {
            "input_tokens": 20, "output_tokens": 10, "cache_read_tokens": 0,
            "cache_write_tokens": 0, "cost_usd": 0.0005,
        }
        fake_judge = {"completeness": 4, "relevancy": 4, "groundedness": 5, "_usage": judge_usage}
        lineage_graph = {"status": "available", "nodes": [{"id": "question:1"}], "edges": []}

        with patch.object(qa, "has_api_key", return_value=True), \
                patch.object(qa, "retrieve", return_value=([chunk], {"queries": 1, "pool": 1,
                      "near_duplicates_removed": 0, "used": 1, "files": 1})), \
                patch.object(qa, "_question_lineage", return_value=lineage_graph), \
                patch("kb.llm.stream", return_value=FakeStream(message)), \
                patch("kb.llm.rate_headers", return_value={}), \
                patch("kb.llm.log_usage", return_value=0.003), \
                patch.object(qa, "judge", return_value=fake_judge):
            events = list(qa.answer_events(plan, "How does the field map?"))

        with connect() as conn:
            row = conn.execute("SELECT tokens_in, tokens_out, cost_usd, usage_json, plan, answer_json, completion_status FROM qa_log").fetchone()
        usage = json.loads(row["usage_json"])
        self.assertEqual(row["tokens_in"], 320)
        self.assertEqual(row["tokens_out"], 80)
        self.assertAlmostEqual(row["cost_usd"], 0.0045)
        self.assertEqual(set(usage["stages"]), {"plan", "answer", "judge"})
        self.assertEqual(usage["totals"]["cache_read_tokens"], 10)
        self.assertNotIn("_usage", json.loads(row["plan"]))
        self.assertEqual(row["completion_status"], "complete")
        final = next(event["data"] for event in events if event["event"] == "final")
        self.assertIn("qa_id", final)
        self.assertEqual(final["lineage_graph"], lineage_graph)
        self.assertEqual(json.loads(row["answer_json"])["lineage_graph"], lineage_graph)

    def test_truncated_answer_continues_and_only_complete_answer_is_cached(self):
        first = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="First half.", citations=[])],
            usage=SimpleNamespace(input_tokens=100, output_tokens=20),
            model="answer-model", stop_reason="max_tokens",
        )
        second = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=" Second half.", citations=[])],
            usage=SimpleNamespace(input_tokens=120, output_tokens=25),
            model="answer-model", stop_reason="end_turn",
        )
        chunk = {
            "chunk_id": 1, "file_id": 1, "name": "source.csv", "path": "source.csv", "locator": "row 1",
            "heading_path": "Source", "doc_type": "Dataset", "origin": "internal_authored",
            "primary_domain": "Data", "text": "source field to target field",
        }
        plan = {
            "in_scope": True, "understood_question": "How does the field map?", "identifiers": [],
            "answer_outline": [], "candidate_files": [],
        }
        fake_streams = [FakeStream(first), FakeStream(second)]
        with patch.object(qa, "has_api_key", return_value=True), \
                patch.object(qa, "retrieve", return_value=([chunk], {"queries": 1, "pool": 1,
                      "near_duplicates_removed": 0, "used": 1, "files": 1})), \
                patch("kb.llm.stream", side_effect=fake_streams) as streamed, \
                patch("kb.llm.rate_headers", return_value={}), \
                patch("kb.llm.log_usage", side_effect=[0.002, 0.003]) as usage_log, \
                patch.object(qa, "judge", return_value=None):
            events = list(qa.answer_events(plan, "How does the field map?"))
            cached_events = list(qa.answer_events(plan, "How does the field map?"))

        final = next(event["data"] for event in events if event["event"] == "final")
        cached_final = next(event["data"] for event in cached_events if event["event"] == "final")
        self.assertEqual(final["completion_status"], "complete")
        self.assertFalse(final["truncated"])
        self.assertIn("Second half.", "".join(part["text"] for part in final["segments"]))
        self.assertTrue(cached_final["cache_hit"])
        self.assertEqual(streamed.call_count, 2)
        self.assertEqual(usage_log.call_count, 2)

        with connect() as conn:
            rows = conn.execute("SELECT id, completion_status, answer_cache_key, reused_from FROM qa_log ORDER BY id").fetchall()
            cache_requests = conn.execute("SELECT status, cache_hit FROM llm_requests WHERE stage='answerer'").fetchall()
        self.assertEqual([row["completion_status"] for row in rows], ["complete", "complete"])
        self.assertTrue(rows[0]["answer_cache_key"])
        self.assertEqual(rows[1]["reused_from"], rows[0]["id"])
        self.assertEqual(cache_requests[-1]["status"], "cached")
        self.assertEqual(cache_requests[-1]["cache_hit"], 1)

    def test_llm_request_log_records_truncated_completion(self):
        request_id = llm._start_request("answerer", "answer", "request-key", "answerer")
        llm._mark_running(request_id)
        message = SimpleNamespace(
            usage=SimpleNamespace(input_tokens=10, output_tokens=20),
            model="answer-model", stop_reason="max_tokens", _request_id="req-1",
        )
        llm._finish_request(request_id, message)

        with connect() as conn:
            row = conn.execute("SELECT status, request_id, stop_reason, input_tokens, output_tokens FROM llm_requests WHERE id=?",
                               (request_id,)).fetchone()
        self.assertEqual(row["status"], "truncated")
        self.assertEqual(row["request_id"], "req-1")
        self.assertEqual(row["stop_reason"], "max_tokens")
        self.assertEqual(row["input_tokens"], 10)
        self.assertEqual(row["output_tokens"], 20)

    def test_answer_still_truncated_after_continuations_is_persisted_as_incomplete(self):
        messages = [
            SimpleNamespace(
                content=[SimpleNamespace(type="text", text=f"Partial {n}.", citations=[])],
                usage=SimpleNamespace(input_tokens=10, output_tokens=20),
                model="answer-model", stop_reason="max_tokens",
            )
            for n in range(3)
        ]
        chunk = {
            "chunk_id": 1, "file_id": 1, "name": "source.csv", "path": "source.csv", "locator": "row 1",
            "heading_path": "Source", "doc_type": "Dataset", "origin": "internal_authored",
            "primary_domain": "Data", "text": "source field to target field",
        }
        plan = {
            "in_scope": True, "understood_question": "How does the field map?", "identifiers": [],
            "answer_outline": [], "candidate_files": [],
        }
        with patch.object(qa, "has_api_key", return_value=True), \
                patch.object(qa, "retrieve", return_value=([chunk], {"queries": 1, "pool": 1,
                      "near_duplicates_removed": 0, "used": 1, "files": 1})), \
                patch("kb.llm.stream", side_effect=[FakeStream(msg) for msg in messages]), \
                patch("kb.llm.rate_headers", return_value={}), \
                patch("kb.llm.log_usage", return_value=0.001), \
                patch.object(qa, "judge") as judge_call:
            events = list(qa.answer_events(plan, "How does the field map?"))

        final = next(event["data"] for event in events if event["event"] == "final")
        self.assertTrue(final["incomplete"])
        self.assertEqual(final["completion_status"], "incomplete")
        judge_call.assert_not_called()
        with connect() as conn:
            row = conn.execute("SELECT completion_status, answer_cache_key FROM qa_log").fetchone()
            cached = conn.execute(
                "SELECT COUNT(*) FROM qa_log WHERE answer_cache_key=? AND completion_status='complete'",
                (row["answer_cache_key"],),
            ).fetchone()[0]
        self.assertEqual(row["completion_status"], "incomplete")
        self.assertEqual(cached, 0)


if __name__ == "__main__":
    unittest.main()
