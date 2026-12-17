import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from kb import config
from kb.qa import (
    assemble_cited_answer, context_relevance, enrich, plan_events, question_suggestions,
    reuse, sanitize_plan, similar_answers, source_entry,
)

_IMPORT_DB = tempfile.TemporaryDirectory(prefix="kb_scope_import_")
config.SETTINGS["db_path"] = str(Path(_IMPORT_DB.name) / "scope.sqlite")
from kb import server  # noqa: E402


class QAScopeTests(unittest.TestCase):
    def test_context_relevance_distinguishes_evidence_strength(self):
        self.assertEqual(context_relevance([])["status"], "none")
        self.assertEqual(context_relevance([{"file_id": 1}])["status"], "metadata_only")
        self.assertEqual(context_relevance([{"file_id": 1, "matched_passages": 1, "coverage": 0.2}])["status"], "weak")
        self.assertEqual(context_relevance([{"file_id": 1, "matched_passages": 1, "coverage": 0.4}])["status"], "partial")
        self.assertEqual(context_relevance([{"file_id": 1, "matched_passages": 1, "coverage": 0.8}])["status"], "strong")

    def test_plan_with_no_passage_evidence_cannot_be_answered(self):
        plan = {"candidate_files": [], "in_scope": True}
        candidate = {"file_id": 7, "path": "report.xlsx", "name": "report.xlsx", "domain": "Data",
                     "doc_type": "Report Output", "origin": "generated_output"}

        enriched = enrich(plan, [candidate])

        self.assertFalse(enriched["in_scope"])
        self.assertEqual(enriched["context_relevance"]["status"], "metadata_only")
        self.assertIn("no supporting text passages", enriched["scope_note"])

    def test_plan_with_passage_evidence_retains_scope(self):
        plan = {"candidate_files": [], "in_scope": True}
        candidate = {"file_id": 7, "path": "report.xlsx", "name": "report.xlsx", "domain": "Data",
                     "doc_type": "Report Output", "origin": "generated_output",
                     "matched_passages": 2, "coverage": 0.72}

        enriched = enrich(plan, [candidate])

        self.assertTrue(enriched["in_scope"])
        self.assertEqual(enriched["context_relevance"], {
            "status": "strong", "score": 0.72, "matched_files": 1, "matched_passages": 2,
        })

    def test_planner_cannot_invent_identifiers_or_unrelated_search_terms(self):
        question = "What are the key dimensions used in D2 reports?"
        plan = {"identifiers": ["CTRL-1"], "search_queries": ["review"]}

        result = sanitize_plan(plan, question, [], [{
            "name": "MAS610_FS_D2_II.xlsx",
            "summary": "MAS 610 D2 report dimension keys and tags.",
            "snippets": ["Dimension keys are derived from MAS dimensions."],
        }])

        self.assertEqual(result["identifiers"], [])
        self.assertEqual(result["search_queries"], [question])

    def test_sanitized_plan_keeps_a_bounded_clarifying_question(self):
        question = "Count reports by frequency"
        result = sanitize_plan({"clarifying_question": "Which reporting profile should be counted?"},
                               question, [], [])
        self.assertEqual(result["clarifying_question"], "Which reporting profile should be counted?")

        too_long = sanitize_plan({"clarifying_question": "x" * 600}, question, [], [])
        self.assertEqual(len(too_long["clarifying_question"]), 500)

        invalid = sanitize_plan({"clarifying_question": {"unexpected": "object"}}, question, [], [])
        self.assertEqual(invalid["clarifying_question"], "")

    def test_unknown_candidate_ids_fall_back_to_retrieved_evidence(self):
        candidate = {"file_id": 7, "path": "MAS610_FS_D2_II.xlsx", "name": "MAS610_FS_D2_II.xlsx",
                     "domain": "Data", "doc_type": "Functional Spec", "origin": "external_authoritative",
                     "matched_passages": 1, "coverage": 0.6}

        result = enrich({"candidate_files": [{"file_id": 999, "why": "model-invented"}]}, [candidate])

        self.assertEqual(result["candidate_files"][0]["file_id"], 7)
        self.assertIn("Top-ranked evidence", result["candidate_files"][0]["why"])

    def test_prior_questions_are_suggested_without_reusing_an_answer(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE qa_log(question TEXT, approved_question TEXT, answer_json TEXT, reused_from INTEGER, id INTEGER, feedback TEXT)")
        conn.executemany("INSERT INTO qa_log VALUES (?, ?, ?, ?, ?, ?)", [
            ("How many dimensions are considered for D2 reporting?", "How many dimensions are considered for D2 reporting?", "{}", None, 1, None),
            ("How many dimensions are considered for D2 reporting?", "How many dimensions are considered for D2 reporting?", "{}", None, 2, "like"),
            ("What is the D2 source for loan interest?", "What is the D2 source for loan interest?", "{}", 1, 3, None),
            ("What is the wrong D2 mapping?", "What is the wrong D2 mapping?", "{}", None, 4, "dislike"),
        ])

        suggestions = question_suggestions(conn, "dimensions D2")

        self.assertEqual(len(suggestions["questions"]), 1)
        self.assertEqual(suggestions["questions"][0]["uses"], 2)
        self.assertEqual(suggestions["faq_matches"], [])

    def test_structured_sql_answers_are_not_suggested_for_reuse(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE qa_log (id INTEGER, ts TEXT, question TEXT, approved_question TEXT, plan TEXT, "
            "answer_json TEXT, feedback TEXT, reused_from INTEGER)"
        )
        conn.executemany("INSERT INTO qa_log VALUES (?,?,?,?,?,?,?,?)", [
            (1, "now", "How many rows are in B1?", "How many rows are in B1?", "{}", '{"sources":[]}', "like", None),
            (2, "now", "How many rows are in B1?", "How many rows are in B1?",
             '{"structured_file_ids":[7]}',
             '{"sources":[{"source_kind":"structured_sql"}]}', "like", None),
        ])

        with patch("kb.qa.ident.detect_in_query", return_value=[]):
            suggestions = similar_answers(conn, "How many rows are in B1?", [])

        self.assertEqual([item["qa_id"] for item in suggestions], [1])

    def test_structured_sql_answer_cannot_be_manually_reused(self):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = {
            "plan": '{"structured_file_ids":[7]}',
            "answer_json": '{"sources":[{"source_kind":"structured_sql"}]}',
        }
        with patch("kb.qa.connect", return_value=conn):
            with self.assertRaisesRegex(ValueError, "cannot be reused"):
                reuse(7, "Count rows")

    def test_reuse_api_forwards_selected_structured_file_ids(self):
        with patch.object(server.qa, "reuse", side_effect=ValueError("selected sources require a fresh answer")) as reuse_call:
            with self.assertRaises(HTTPException) as raised:
                server.api_reuse({"qa_id": 7, "question": "Count rows", "structured_file_ids": [41]})

        self.assertEqual(raised.exception.status_code, 400)
        reuse_call.assert_called_once_with(7, "Count rows", "", None, [41])

    def test_empty_question_does_not_show_a_recent_or_popular_list(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE qa_log(question TEXT, approved_question TEXT, answer_json TEXT, reused_from INTEGER, id INTEGER, feedback TEXT)")
        conn.execute("INSERT INTO qa_log VALUES ('How many dimensions for D2?', 'How many dimensions for D2?', '{}', NULL, 1, NULL)")

        self.assertEqual(question_suggestions(conn, ""), {"questions": [], "faq_matches": []})

    def test_structured_sql_source_keeps_all_file_links_and_generated_query(self):
        source = source_entry(1, {
            "chunk_id": -1, "file_id": 12, "name": "Structured SQL result",
            "path": "structured_data/a.csv, structured_data/b.xlsx", "locator": "dataset_1",
            "heading_path": "SQL result", "doc_type": "Structured SQL", "origin": "internal_authored",
            "primary_domain": "Structured data", "text": "count=2", "source_kind": "structured_sql",
            "sql": "SELECT COUNT(*) FROM dataset_1",
            "source_files": [
                {"id": 12, "name": "a.csv", "path": "structured_data/a.csv"},
                {"id": 18, "name": "b.xlsx", "path": "structured_data/b.xlsx"},
            ],
        }, ["count=2"])

        self.assertEqual(source["source_kind"], "structured_sql")
        self.assertEqual(source["sql"], "SELECT COUNT(*) FROM dataset_1")
        self.assertEqual([item["id"] for item in source["source_files"]], [12, 18])

    def test_faq_passages_are_suggested_from_indexed_faq_files(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE qa_log(question TEXT, approved_question TEXT, answer_json TEXT, reused_from INTEGER, id INTEGER, feedback TEXT)")
        hit = {"doc_type": "FAQ", "name": "MAS610_FAQ.md", "heading_path": "FAQ > Loan reporting",
               "locator": "line 12", "snip": "How do I report loan balances?"}

        with patch("kb.qa.search.content_search", return_value=[hit]):
            suggestions = question_suggestions(conn, "loan reporting")

        self.assertEqual(suggestions["faq_matches"][0]["heading"], "FAQ > Loan reporting")

    def test_question_suggestions_return_an_empty_state_when_nothing_matches(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE qa_log(question TEXT, approved_question TEXT, answer_json TEXT, reused_from INTEGER, id INTEGER, feedback TEXT)")

        with patch.object(server, "connect", return_value=conn), patch("kb.qa.search.content_search", return_value=[]):
            suggestions = server.api_question_suggestions(q="unlinked topic")

        self.assertEqual(suggestions, {"questions": [], "faq_matches": []})

    def test_api_blocks_an_out_of_scope_plan_before_answer_generation(self):
        with patch.object(server.qa, "answer_events") as answer_events:
            with self.assertRaises(HTTPException) as raised:
                server.api_answer({"plan": {"understood_question": "unrelated question", "in_scope": False}})

        self.assertEqual(raised.exception.status_code, 422)
        answer_events.assert_not_called()

    def test_api_blocks_answering_until_plan_clarification_is_resolved(self):
        with patch.object(server.qa, "answer_events") as answer_events:
            with self.assertRaises(HTTPException) as raised:
                server.api_answer({"plan": {
                    "understood_question": "Count reports by frequency",
                    "in_scope": True,
                    "clarifying_question": "Which reporting profile should be counted?",
                }})

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("clarification", raised.exception.detail.lower())
        answer_events.assert_not_called()

    def test_plan_without_matches_returns_a_normal_out_of_scope_plan(self):
        conn = Mock()
        with (
            patch("kb.qa.connect", return_value=conn),
            patch("kb.qa.ident.detect_in_query", return_value=[]),
            patch("kb.qa.similar_answers", return_value=[]),
            patch("kb.qa.candidates", return_value=[]),
            patch("kb.qa.has_api_key", return_value=True),
            patch("kb.llm.stream") as model_stream,
        ):
            events = list(plan_events("Question with no indexed match"))

        plan = next(event["data"] for event in events if event["event"] == "plan")
        self.assertFalse(plan["in_scope"])
        self.assertEqual(plan["candidate_files"], [])
        self.assertEqual(plan["context_relevance"]["status"], "none")
        self.assertIn("No matching files", plan["scope_note"])
        self.assertFalse(any(event["event"] in {"error", "notice"} for event in events))
        model_stream.assert_not_called()
        conn.close.assert_called_once()

    def test_selected_structured_sources_skip_saved_answer_reuse(self):
        conn = Mock()
        source = {
            "id": 41, "path": "structured_data/reports.csv", "name": "reports.csv",
            "ext": ".csv", "size": 20, "primary_domain": "Structured data",
            "doc_type": "Structured table",
        }
        with (
            patch("kb.qa.connect", return_value=conn),
            patch("kb.qa.ident.detect_in_query", return_value=[]),
            patch("kb.qa.similar_answers") as answer_memory,
            patch("kb.qa.candidates", return_value=[]),
            patch("kb.text2sql.structured_sources", return_value=[source]),
            patch("kb.qa.has_api_key", return_value=False),
            patch("kb.qa.rule_plan", return_value={"candidate_files": [], "in_scope": True}),
            patch("kb.qa.enrich", side_effect=lambda plan, *_: plan),
        ):
            events = list(plan_events("Count reports", structured_file_ids=[41]))

        plan = next(event["data"] for event in events if event["event"] == "plan")
        self.assertEqual(plan["structured_file_ids"], [41])
        self.assertFalse(any(event["event"] == "reuse" for event in events))
        answer_memory.assert_not_called()
        conn.close.assert_called_once()

    def test_metadata_only_matches_do_not_trigger_a_model_request(self):
        conn = Mock()
        candidate = {"file_id": 7, "path": "report.xlsx", "name": "report.xlsx", "domain": "Data",
                    "doc_type": "Report Output", "origin": "generated_output",
                    "matched_passages": 0, "coverage": 0}
        with (
            patch("kb.qa.connect", return_value=conn),
            patch("kb.qa.ident.detect_in_query", return_value=[]),
            patch("kb.qa.similar_answers", return_value=[]),
            patch("kb.qa.candidates", return_value=[candidate]),
            patch("kb.qa.has_api_key", return_value=True),
            patch("kb.qa._question_lineage", return_value={"status": "available"}) as graph_builder,
            patch("kb.llm.stream") as model_stream,
        ):
            events = list(plan_events("Question matching only metadata"))

        plan = next(event["data"] for event in events if event["event"] == "plan")
        self.assertFalse(plan["in_scope"])
        self.assertEqual(plan["context_relevance"]["status"], "metadata_only")
        self.assertIn("no supporting text passages", plan["scope_note"])
        self.assertEqual(plan["lineage_graph"], {"status": "available"})
        graph_builder.assert_called_once()
        self.assertFalse(any(event["event"] in {"error", "notice"} for event in events))
        model_stream.assert_not_called()

    def test_citations_are_numbered_only_for_known_sources_and_deduplicated(self):
        def source(chunk_id, name):
            return {
                "chunk_id": chunk_id, "file_id": chunk_id, "name": name, "path": name,
                "locator": "rows 1-2", "heading_path": "Lineage", "doc_type": "Data Lineage",
                "origin": "internal_authored", "primary_domain": "Data", "text": "source passage",
            }
        by_source = {"kb:1": source(1, "lineage.xlsx"), "kb:2": source(2, "spark.json"),
                     "kb:3": source(3, "unused.md")}
        content = [
            SimpleNamespace(type="text", text="Loan interest is converted.",
                            citations=[
                                SimpleNamespace(source="kb:2", cited_text="FX conversion"),
                                SimpleNamespace(source="kb:2", cited_text="FX conversion"),
                                SimpleNamespace(source="missing", cited_text="unknown"),
                            ]),
            SimpleNamespace(type="thinking", text="hidden", citations=[]),
            SimpleNamespace(type="text", text="It maps to the D2 target.",
                            citations=[SimpleNamespace(source="kb:1", cited_text="D2 target field")]),
        ]

        segments, sources, consulted, order = assemble_cited_answer(content, by_source)

        self.assertEqual([segment["cites"] for segment in segments], [[1], [2]])
        self.assertEqual([source["name"] for source in sources], ["spark.json", "lineage.xlsx"])
        self.assertEqual(sources[0]["cited"], ["FX conversion"])
        self.assertEqual([source["name"] for source in consulted], ["unused.md"])
        self.assertEqual(order, {"kb:2": 1, "kb:1": 2})


if __name__ == "__main__":
    unittest.main()
