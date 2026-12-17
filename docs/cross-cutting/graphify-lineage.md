# Cross-cutting: Graphify code and question lineage

Graphify is integrated in two bounded, local-only paths. It supplements Scan & Index and lexical RAG; it does not replace native extraction, Tree-sitter, metadata tagging, source citations or human review.

## Scan & Index: build source-linked code lineage

After normal extraction, Scan & Index sends eligible supported code files to the installed `graphifyy` Python API (`graphify.extract.extract`). It does not invoke Graphify's CLI. Graphify runs locally as a static AST pass and must report zero model input/output tokens; otherwise the graph is rejected. Tree-sitter summaries and source-code text remain the baseline indexed content.

- Eligibility is limited to the supported code extensions in [`kb/code_graph.py`](../../kb/code_graph.py), files at or below the existing 2 MiB AST size limit, and at most 5,000 sources per batch. A batch over the source limit is reported without writing a partial graph.
- `graphify.max_workers` defaults to 2. `graphify.enabled` defaults to `true`.
- Setting `graphify.enabled: false` disables both Graphify paths and removes previously generated Graphify summaries from the searchable index during the next scan.
- The default output is `data/graphify/code_lineage_graph.json`; Graphify's AST cache is also stored under the configured output directory. Both must remain outside the selected source root, whether that root is a local folder or the locally synchronized DriveX library. Scan & Index rejects an output path inside the source root.
- The JSON artifact carries deterministic metadata tags, Graphify version, generation time, source hashes, coverage/skipped/error details and token counts. Nodes and edges retain source-relative file paths and available symbol/line locations.
- A compact generated “Graphify code lineage” section is added to the indexed chunks for each eligible source file, so code relations can be found with the existing lexical search. It is derived index content: original source bytes are not changed, and the graph JSON is not scanned as a source file.
- The Scan activity feed records per-file completion/status and a batch-completion duration, edge/node counts, token counts, tags and errors. The Graphify API runs a batch to preserve cross-file relationships and does not provide trustworthy per-file runtime measurements; do not interpret batch time divided by file count as a measured file duration.

The graph is static evidence, not proof of runtime behavior. Dynamic dispatch, reflection, generated code, framework conventions, configuration and unsupported syntax can produce missing or misleading relationships. Review important edges against the cited source. `partial` coverage, skipped files, extraction errors, and absent locations must remain visible.

## Plan & Approve / Answer with Citations: connect a question to metadata and evidence

For each question, the app uses Graphify's local graph builder to create a question-specific graph from:

1. the question and its planned identifiers, domains, document types and projects;
2. selected/candidate files and their stored metadata tags;
3. section-heading hierarchy for retrieved passages; and
4. retrieved or cited evidence, including structured-query source files where applicable.

When selected files contain code, the graph also includes source-linked Graphify edges filtered to those file paths. This is a question-scoped view, not a second corpus search or a complete business ontology. The user can inspect it through **Show plan graph**. After retrieval, the graph also connects the question to the actual retrieved/cited passages; the graph payload is saved with the answer history.

Question lineage construction uses no LLM call and adds no model tokens or query cost. It complements—not replaces—the configured planner, lexical FTS5/BM25 retrieval, answer model, citations, or optional SQL branch. If Graphify is disabled or graph construction fails, the answer flow continues and the lineage status/error is shown.

## Metadata tags and source protection

The code graph JSON uses deterministic tags: `artifact_type=code_lineage_graph`, `primary_domain=Technology`, `doc_type=Code Graph`, `origin=generated_output`, `topics=[code_lineage]`, and `systems=[Graphify]`. These describe the generated graph artifact; they do not overwrite source-file tags or claim that a generated edge is authoritative. Question graph metadata identifies its purpose and includes code-graph coverage when applicable.

All generated artifacts and caches must remain outside the selected source root. The scanner reads source bytes but does not edit, rename, move or convert originals. Remote sync may separately update the local mirror or approved metadata. For broader prompt-injection, content-eligibility and privacy controls, see [Content safety](./content-safety.md).

## Limits and pilot acceptance

- The code graph covers only the application's configured code extensions and size/file caps. It is not a general document, spreadsheet, PDF or image graph.
- Graphify does not parse every business meaning from arbitrary metadata JSON. Normal native extractors and the current tagger remain responsible for content and file metadata.
- MarkItDown and OCR are not part of this Graphify integration. Native PDF, spreadsheet and structured-file extraction remains primary.
- Graph nodes/edges and current lexical answer metrics are not a measured precision/recall benchmark. For the Org/DriveX pilot, review representative cross-file questions and verify each proposed path in source. Track missing paths, unsupported edges, source-location fidelity, coverage, scan time and cache size before expanding scope.
- The development/runtime dependency is pinned as `graphifyy==0.9.130`; deploy on a Python version supported by that distribution (the current pilot environment is Python 3.12). Validate installation and policy approval in the target Org environment before scanning its corpus.

See also [Scan & Index](../01-scan-and-index.md), [Plan & Approve](../02-plan-and-approve.md), [Operations](../operations.md), and the [project challenger review](../project-review.md).
