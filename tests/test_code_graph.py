"""Local Tree-sitter parsing returns symbols and functional call relationships."""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kb.code_graph import _parse
from kb.extract import extract


FIXTURES = Path(__file__).parent / "fixtures" / "foundation"
EXPECTED = {
    "samples.py": ("python", "load_report", "fetch"),
    "samples.js": ("javascript", "loadReport", "fetchReport"),
    "samples.ts": ("typescript", "loadReport", "fetchReport"),
    "Samples.java": ("java", "loadReport", "fetchReport"),
    "Samples.scala": ("scala", "loadReport", "fetchReport"),
    "samples.sql": ("sql", "reports", None),
    "samples.sh": ("bash", "load_report", "fetch_report"),
}


class CodeGraphTests(unittest.TestCase):
    def test_supported_tree_sitter_grammars_return_symbols_and_calls(self):
        known_paths = [path.as_posix() for path in FIXTURES.iterdir()]
        for filename, (language, caller, callee) in EXPECTED.items():
            with self.subTest(language=language):
                result = _parse(FIXTURES / filename, known_paths)
                self.assertEqual(result["language"], language)
                names = {symbol["name"] for symbol in result["symbols"]}
                self.assertIn(caller, names)
                self.assertTrue(result["ast_nodes"])
                if callee:
                    self.assertTrue(any(
                        edge["type"] == "call" and edge["label"] == callee
                        for edge in result["edges"]
                    ))
                    summary = " ".join(result["functional_summary"])
                    self.assertIn(callee, summary)

    def test_import_edges_have_corresponding_file_nodes(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "main.py"
            target = Path(directory) / "reports.py"
            source.write_text("from reports import fetch_report\n", encoding="utf-8")
            target.write_text("def fetch_report():\n    return None\n", encoding="utf-8")

            result = _parse(source, [source.as_posix(), target.as_posix()])

        import_edge = next(edge for edge in result["edges"] if edge["type"] == "imports")
        self.assertIn(import_edge["target"], {node["id"] for node in result["nodes"]})

    def test_scan_extraction_indexes_tree_sitter_behavior_summary(self):
        extractor, sections = extract(FIXTURES / "samples.py")

        self.assertEqual(extractor, "code")
        structural = next(section for section in sections if section.locator == "Tree-sitter AST")
        summary = " ".join(structural.paras)
        self.assertIn("load_report", summary)
        self.assertIn("calls fetch", summary)


if __name__ == "__main__":
    unittest.main()
