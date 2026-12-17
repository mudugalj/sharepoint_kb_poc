"""Graphify is local-only, source-linked, and limited to derived artifacts."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kb import config
from kb.db import connect, init_db
from kb.graphify_integration import (
    build_question_lineage,
    extract_code_lineage,
)
from kb.scan import Progress, run_scan


class GraphifyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._cache_temp = tempfile.TemporaryDirectory(prefix="kb_graphify_cache_")
        cls.graphify_output = Path(cls._cache_temp.name) / "derived"

    @classmethod
    def tearDownClass(cls):
        cls._cache_temp.cleanup()

    def test_code_extraction_writes_tagged_external_graph_without_changing_sources(self):
        with tempfile.TemporaryDirectory(prefix="kb_graphify_code_") as temp:
            root = Path(temp) / "source"
            root.mkdir()
            source = root / "calculator.py"
            source.write_text(
                "def total(values):\n    return sum(values)\n\n"
                "def run():\n    return total([1, 2, 3])\n",
                encoding="utf-8",
            )
            original = source.read_bytes()
            output_dir = self.graphify_output

            result = extract_code_lineage(
                root, [{"path": "calculator.py", "content_hash": "test-hash"}], output_dir
            )

            artifact = json.loads((output_dir / "code_lineage_graph.json").read_text(encoding="utf-8"))
            self.assertEqual(result["input_tokens"], 0)
            self.assertEqual(result["output_tokens"], 0)
            self.assertIn(result["status"], {"complete", "partial"})
            self.assertEqual(artifact["metadata_tags"]["artifact_type"], "code_lineage_graph")
            self.assertEqual(artifact["source_hashes"], {"calculator.py": "test-hash"})
            self.assertEqual(source.read_bytes(), original)
            self.assertIn("calculator.py", result["summaries"])
            self.assertIn("Graphify static AST lineage", result["summaries"]["calculator.py"])

    def test_question_graph_links_tags_hierarchy_evidence_and_selected_code_edges(self):
        with tempfile.TemporaryDirectory(prefix="kb_graphify_question_") as temp:
            base = Path(temp)
            root = base / "source"
            (root / "src").mkdir(parents=True)
            (root / "src" / "calculator.py").write_text(
                "def total(values):\n    return sum(values)\n",
                encoding="utf-8",
            )
            (root / "guide.md").write_text(
                "# Engineering\n\nThe calculator computes a total from approved values.\n",
                encoding="utf-8",
            )
            old_settings = {
                key: config.SETTINGS[key]
                for key in ("db_path", "reports_dir", "graphify", "tagging")
            }
            old_settings["graphify"] = dict(config.SETTINGS["graphify"])
            config.SETTINGS["db_path"] = str(base / "kb.sqlite")
            config.SETTINGS["reports_dir"] = str(base / "reports")
            config.SETTINGS["graphify"] = {
                "enabled": True, "output_dir": str(self.graphify_output), "max_workers": 1,
            }
            config.SETTINGS["tagging"] = {**old_settings["tagging"], "use_llm": False}
            try:
                init_db()
                run_scan(root=root, progress=Progress(log_dir=base / "logs"))
                with connect() as conn:
                    file_row = conn.execute(
                        "SELECT id,path,content_hash FROM files WHERE path='src/calculator.py'"
                    ).fetchone()
                    conn.execute(
                        "INSERT INTO file_tags(file_id,tag_type,value) VALUES (?,?,?)",
                        (file_row["id"], "topic", "calculation"),
                    )
                    evidence_row = conn.execute(
                        "SELECT id,locator,heading_path FROM chunks WHERE file_id=? ORDER BY id LIMIT 1",
                        (file_row["id"],),
                    ).fetchone()
                    (self.graphify_output / "code_lineage_graph.json").write_text(json.dumps({
                        "coverage": {"status": "complete"},
                        "source_hashes": {"src/calculator.py": file_row["content_hash"]},
                        "nodes": [
                            {"id": "symbol:total", "label": "total", "source_file": "src/calculator.py"},
                            {"id": "symbol:sum", "label": "sum", "source_file": "src/calculator.py"},
                        ],
                        "edges": [{
                            "source": "symbol:total", "target": "symbol:sum",
                            "relation": "calls", "source_file": "src/calculator.py",
                            "source_location": "2",
                        }],
                    }), encoding="utf-8")
                    graph = build_question_lineage(
                        conn,
                        "How does the calculator total values?",
                        {
                            "identifiers": [], "domains": ["Technology"], "doc_types": [],
                            "projects": [],
                            "candidate_files": [{"file_id": file_row["id"], "path": file_row["path"]}],
                        },
                        [{
                            "file_id": file_row["id"], "chunk_id": evidence_row["id"],
                            "path": file_row["path"], "heading": evidence_row["heading_path"],
                            "locator": evidence_row["locator"], "n": 1, "cited": ["return sum(values)"],
                        }],
                    )
                    self.assertTrue(conn.execute(
                        "SELECT 1 FROM sections WHERE file_id=? AND title='Graphify code lineage'",
                        (file_row["id"],),
                    ).fetchone())
                config.SETTINGS["graphify"]["enabled"] = False
                run_scan(root=root, progress=Progress(log_dir=base / "logs"))
                with connect() as conn:
                    self.assertFalse(conn.execute(
                        "SELECT 1 FROM sections WHERE title='Graphify code lineage' LIMIT 1"
                    ).fetchone())
            finally:
                for key, value in old_settings.items():
                    config.SETTINGS[key] = value

        relations = {edge["relation"] for edge in graph["edges"]}
        self.assertIn("candidate_file", relations)
        self.assertIn("tagged_as", relations)
        self.assertIn("contains_section", relations)
        self.assertIn("cites", relations)
        self.assertEqual(graph["code_lineage"]["status"], "complete")
        self.assertEqual(graph["code_lineage"]["edge_count"], 1)
        self.assertTrue(any(edge.get("code_lineage") for edge in graph["edges"]))

    def test_question_lineage_respects_disabled_configuration(self):
        with patch.dict(config.SETTINGS["graphify"], {"enabled": False}):
            graph = build_question_lineage(None, "question", {})

        self.assertEqual(graph["status"], "disabled")
        self.assertEqual(graph["nodes"], [])
        self.assertEqual(graph["code_lineage"]["status"], "disabled")


if __name__ == "__main__":
    unittest.main()
