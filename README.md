# Knowledge Compass

Knowledge Compass turns a curated project knowledge folder into a searchable index and helps people ask questions with links back to source passages. It preserves original files and keeps the local source/index status visible for review.

## Current pilot status

Local-folder mode is the working baseline. An optional SharePoint profile reads the locally synchronized DriveX folder and synchronizes metadata through Microsoft Graph; it still needs tenant-specific permission, hydration and first-run validation before organizational use.

## The process at a glance

### Phase A — Build the knowledge (one-time, then incremental)

1. **Scan & Index:** inventory files, extract structure and content, identify and tag, deduplicate, check quality, and build the searchable index. Run once for the selected corpus, then incrementally for new or changed files.

### Phase B — Answer a question (every time)

2. **Plan & Approve:** find candidate evidence, show the question plan and sources, and wait for user approval.
3. **Answer with Citations:** stream an answer built only from the approved evidence, with citations mapped to source locators.
4. **Review & Feedback:** inspect the answer, sources and quality signals; accept or reject and provide feedback.

### Foundation and add-ons

- **Store & Audit** is used throughout: SQLite keeps the index, answer history, usage, citations and feedback.
- **Prepare Documents** is optional and currently dormant, with no UI entry point.
- Content-safety guardrails, Graphify lineage, and evaluation and judge guidance are cross-cutting.

## Important boundaries

- Search is RAG with lexical FTS5/BM25, exact identifiers and metadata filters. It is not metadata-only, and it does not currently use vector embeddings.
- Graphify is integrated as a bounded local code-lineage pass and a question-to-metadata/file/hierarchy/evidence graph, including relevant code edges. It complements Tree-sitter and lexical RAG; it is not a full business ontology or runtime code proof. It adds no LLM calls/tokens. Embeddings are not enabled.
- Optional SQL is limited to selected, configured, indexed CSV/Excel reference data; it is not for large transaction feeds or live operational queries.
- Extraction has file, page, row, cell and chunk limits. A successful scan does not by itself prove complete extraction or correct metadata.
- MarkItDown is not installed. Keep native PDF/Excel extraction primary and evaluate conversion only as a reviewed fallback for specific weak or unsupported files.
- Answer metrics are heuristic signals, not a corpus-level accuracy or precision/recall benchmark.
- The initial scan is a one-time corpus indexing/tagging setup cost; later incremental scans may incur tagging costs for new or changed files. Usage separates scan-time calls from per-question planning, optional SQL, answer and judge calls.

## Start here

- [Approach documents and LLM-by-stage map](./docs/README.md)
- [Answer judge and whether to add another scorer](./docs/cross-cutting/evaluation-and-judge.md)
- [Project challenger review and prioritized recommendations](./docs/project-review.md)
- [Content safety, source immutability and filtering guardrails](./docs/cross-cutting/content-safety.md)
- [Graphify code and question-lineage pilot](./docs/cross-cutting/graphify-lineage.md)
- [Beginner-to-advanced Jupyter tutor](./training/Knowledge_Compass_Tutor.ipynb)
- [Operations, setup, Org pilot and troubleshooting](./docs/operations.md)
- [In-app Knowledge Compass User Guide](./kb/static/user_guide.md)
- [Implementation SPEC and decision record](./SPEC.md)
- [Plain-language design flow](./THINKING_MIND_MAP.md)
- [Scanning, metadata tagging and source reconciliation initiative](./SCANNING_AND_TAGGING_INITIATIVE.md)

This codebase and its documents describe a pilot, not production certification. Reconcile the target source scope, review extraction and metadata exceptions, and test representative questions with business owners before relying on answers.
