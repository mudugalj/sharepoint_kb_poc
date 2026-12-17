import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from kb import qa


class LocalMetricsReasonTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "understood_question": "How is MAS610 reported?",
            "identifiers": ["MAS610"],
            "answer_outline": ["MAS610 is reported monthly"],
        }
        self.sources = [{
            "n": 1,
            "name": "source.txt",
            "locator": "section 1",
            "cited": ["MAS610 is reported monthly"],
            "preview": "",
            "file_id": 1,
            "origin": "internal_authored",
        }]
        self.segments = [{"text": "MAS610 is reported monthly in the source.", "cites": [1]}]
        self.chunks = [{}, {}]

    def test_fully_cited_answer_explains_character_share(self):
        metrics = qa.local_metrics(self.plan, self.segments, self.sources, self.chunks, "How is MAS610 reported?")

        self.assertEqual(metrics["grounding"], 1.0)
        self.assertEqual(metrics["reasons"]["grounding"], (
            "All 1 substantial segments cite sources. Cited characters: 41 of 41 (100%)."
        ))
        self.assertEqual(metrics["reasons"]["context_precision"], "1 of 2 passages provided were cited.")
        self.assertIn("found MAS610", metrics["reasons"]["context_recall"])
        self.assertIn("Covered planned points:", metrics["reasons"]["completeness_proxy"])

    def test_uncited_substantial_segment_is_snippet_in_reason(self):
        uncited = "A separate material claim has no source citation."
        segments = [*self.segments, {"text": uncited, "cites": []}]

        metrics = qa.local_metrics(self.plan, segments, self.sources, self.chunks, "How is MAS610 reported?")

        self.assertIn(uncited, metrics["reasons"]["grounding"])
        self.assertIn("Cited characters:", metrics["reasons"]["grounding"])
        self.assertEqual(metrics["grounding"], round(len(self.segments[0]["text"]) / (
            len(self.segments[0]["text"]) + len(uncited)
        ), 2))

    def test_missing_identifier_is_named_in_context_recall_reason(self):
        plan = {**self.plan, "identifiers": ["MAS610", "D2"]}

        metrics = qa.local_metrics(plan, self.segments, self.sources, self.chunks, "How is MAS610 reported?")

        self.assertIn("found MAS610", metrics["reasons"]["context_recall"])
        self.assertIn("missing D2", metrics["reasons"]["context_recall"])

    def test_uncovered_outline_point_is_named_in_completeness_reason(self):
        plan = {**self.plan, "answer_outline": [
            "MAS610 is reported monthly",
            "Compare the reporting period with the prior period",
        ]}

        metrics = qa.local_metrics(plan, self.segments, self.sources, self.chunks, "How is MAS610 reported?")

        self.assertEqual(metrics["completeness_proxy"], 0.5)
        self.assertIn("Covered planned points: MAS610 is reported monthly", metrics["reasons"]["completeness_proxy"])
        self.assertIn("not covered: Compare the reporting period", metrics["reasons"]["completeness_proxy"])

    def test_judge_reasons_use_existing_call_and_scores_remain_clamped(self):
        payload = {
            "completeness": 8,
            "relevancy": 0,
            "groundedness": 4,
            "reasons": {
                "completeness": "The answer omits a planned point.",
                "relevancy": "The answer addresses the approved question.",
                "groundedness": "The cited passage supports the stated field.",
            },
            "missing_points": ["period"],
            "unsupported_claims": [],
            "note": "The answer needs one additional detail.",
        }
        message = SimpleNamespace(
            stop_reason="end_turn", model="judge-model",
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
        )

        with patch.object(qa, "MODELS", {"judge": {"enabled": True}}), \
                patch.object(qa, "has_api_key", return_value=True), \
                patch("kb.llm.create", return_value=message) as create, \
                patch("kb.llm.text_of", return_value=json.dumps(payload)), \
                patch("kb.llm.cost", return_value=0.001):
            result = qa.judge("How is MAS610 reported?", self.plan, self.segments, self.sources)

        self.assertEqual(create.call_count, 1)
        self.assertEqual(result["completeness"], 5)
        self.assertEqual(result["relevancy"], 1)
        self.assertEqual(result["reasons"], payload["reasons"])


if __name__ == "__main__":
    unittest.main()
