# Knowledge Compass approach documents

| Old name | New name | File path |
|---|---|---|
| PRESCAN | Prepare Documents (optional, dormant) | [optional/prepare-documents-prescan.md](./optional/prepare-documents-prescan.md) |
| SCAN | Scan & Index | [01-scan-and-index.md](./01-scan-and-index.md) |
| THINK | Plan & Approve | [02-plan-and-approve.md](./02-plan-and-approve.md) |
| RENDER | Answer with Citations | [03-answer-with-citations.md](./03-answer-with-citations.md) |
| RESULT | Review & Feedback | [04-review-and-feedback.md](./04-review-and-feedback.md) |
| STORE | Store & Audit (foundation) | [foundations/storage-and-audit.md](./foundations/storage-and-audit.md) |

These notes describe the implementation as it exists in this pilot. The lifecycle has two phases; Store & Audit supports all of them. The legacy names are mapped above for readers of earlier documentation.

## Follow the lifecycle

### Phase A — Build the knowledge (one-time, then incremental)

1. [Scan & Index](./01-scan-and-index.md): inventory, extract, tag, deduplicate, quality-check and index the selected corpus. Run it once to build the knowledge base, then incrementally for new or changed files.

### Phase B — Answer a question (every time)

2. [Plan & Approve](./02-plan-and-approve.md): find candidate evidence, show a reviewable plan, and wait for user approval.
3. [Answer with Citations](./03-answer-with-citations.md): stream an answer built only from approved evidence.
4. [Review & Feedback](./04-review-and-feedback.md): inspect sources and quality signals, then accept or reject and provide feedback.

**Store & Audit** is a foundation used throughout both phases: SQLite stores the index, history, usage and feedback. **Prepare Documents** is optional and dormant, with no UI entry point. Content safety, Graphify lineage, and evaluation and judge guidance are cross-cutting.

The UI keeps its existing labels: **Scan** corresponds to Scan & Index; **Ask** covers Plan & Approve and Answer with Citations; the answer's **Metrics** and **Accept/Reject** controls are part of Review & Feedback. There is no Prepare Documents UI entry point. Usage stage labels such as `planner`, `structured_sql`, `answer` and `judge` are unchanged.

For rollout and operating instructions, see [Operations and setup](./operations.md). The business-user flow is in [THINKING_MIND_MAP.md](../THINKING_MIND_MAP.md); the detailed metadata, RAG and reconciliation initiative is [SCANNING_AND_TAGGING_INITIATIVE.md](../SCANNING_AND_TAGGING_INITIATIVE.md). The implementation contract and decision summary are in [SPEC.md §0](../SPEC.md).

For cross-cutting guidance, see [Evaluation and judge](./cross-cutting/evaluation-and-judge.md), [Content safety](./cross-cutting/content-safety.md), and [Graphify lineage](./cross-cutting/graphify-lineage.md). For a critical assessment of the whole pilot and prioritized next steps, see the [Project challenger review](./project-review.md).

For a student/instructor walkthrough from beginner concepts to the Pro capstone, see the [Knowledge Compass Jupyter tutor](../training/Knowledge_Compass_Tutor.ipynb). The in-app [business user guide](../kb/static/user_guide.md) stays focused on using the UI.

## Where LLMs are used

Model names below are the current defaults in `config/models.yaml`; they are configurable. Calls require an API key unless the stage is explicitly described as optional. Before an organization pilot, confirm that sending the listed content to the configured model service is approved.

| Stage | LLM and purpose | Input sent / when it runs | No-call or fallback behavior |
|---|---|---|---|
| Prepare Documents (optional) | Claude Sonnet 5.5 (`prescanner`): organization and answerability recommendations. | Extracted sections, split into bounded 16,000-character segments; only if the retained preparation operation is invoked for a selected file. | Not part of the current UI flow. No automatic corpus-wide preparation. |
| Scan & Index | Claude Sonnet 5.5 (`tagger`): suggest relevance and descriptive file metadata. Graphify also runs a local code AST batch with no model call. | The tagger sees a changed, eligible, non-duplicate file's metadata, outline, identifiers and content sample capped at 14,000 characters. Graphify reads supported source files locally and emits tagged, source-linked graph artifacts. | Cached tags may be reused. Without model access, deterministic rules tag the file; tagger errors fall back to rules, with quality flags. Graphify is separately configurable and bounded. |
| Plan & Approve | Claude Sonnet 5.5 (`planner`): interpret the question, check scope, propose candidate files/searches and identify ambiguity. | The question, KB catalog, candidate metadata and matching snippets, identifiers, and relevant prior-question summaries. | Without model access, a rule-based plan is returned. No substantive passage evidence means the app blocks answer generation. |
| Plan & Approve — optional structured query | Claude Sonnet 5.5 (`sqlwriter`): generate a read-only query after the user approves the plan and selects eligible files. | The question plus selected table schemas, descriptions and approved join rules; raw table rows are not sent to this generator. | This branch requires model access. The query runs locally under read-only and size/time limits. |
| Answer with Citations | Claude Sonnet 5.5 (`answerer`): compose the answer from approved evidence. | Retrieved passages and, when selected, the bounded structured-query result. | Without model access, the app shows relevant passages rather than a generated answer. |
| Review & Feedback | Claude Haiku 5.5 (`judge`, enabled by default): score a completed answer for completeness, relevancy and groundedness. | The approved question, answer and cited passages. | Local lexical/structural metrics need no LLM. Human accept/reject feedback is not model-generated. |
| Store & Audit (foundation) | No LLM. | SQLite persists scan/index records, model request/usage records, caches, completed answers, citations, metrics and feedback. | Local persistence continues regardless of model availability. |

These are distinct from deterministic work: local inventory and reconciliation, file extraction, identifier matching, deduplication, FTS5/BM25 retrieval, Tree-sitter and Graphify AST parsing, Graphify question-graph construction, SQL execution, citation mapping, local metrics and SQLite writes do not require an LLM.

## Usage and cost shape

The Usage tab's per-question row shows a stage line with tokens, cache reads/writes and cost where recorded: `planner` (Plan & Approve), optional `structured_sql` (approved SQL branch), `answer` (Answer with Citations) and `judge` (Review & Feedback). These configured usage labels remain unchanged. Reused or cached work can have zero new model cost; older question rows may not have recoverable stage detail.

The first full scan/index is a one-time setup activity for the current corpus. Local inventory, extraction, deduplication and indexing are not LLM charges; model-assisted tagging of eligible files can incur a one-time initial tagging cost. That scan-time usage appears in overall/stage totals, **not** on a question row. Later incremental scans normally process only new or changed files; forced re-tagging can create more tagging calls, while the tag cache may avoid repeat calls.

Graphify's scan-time code AST and per-question lineage graph add local CPU/cache work, not LLM tokens. Their output sizes and runtime should still be measured on the target corpus.

## Current decisions in one view

| Need | Current choice | Why it fits the pilot | Where another technique may help |
|---|---|---|---|
| Find business evidence | RAG with SQLite FTS5/BM25, exact identifiers and metadata-aware ranking. | Inspectable, locally indexed passages and source citations; exact report/field codes matter. | Embeddings may improve paraphrase recall; they can also return semantically similar but wrong periods, products or fields. Benchmark before blending them in. |
| Assign file labels | Rules plus optional LLM classification on a bounded sample; human overrides and a reviewed taxonomy. | Combines repeatable hints with content interpretation while keeping the vocabulary governable. | Ontology-assisted tagging could improve synonym and relationship consistency, but requires approved concepts, relations and evaluation examples. |
| Support lineage | Exact identifiers, selected structured-data SQL, Tree-sitter summaries, and bounded Graphify code plus question-to-evidence graphs. | Adds source-linked static code relationships and a visible metadata/tag → file → hierarchy → evidence path without changing originals or adding query-time LLM use. | This is not a complete semantic/business ontology or runtime data-flow proof. Validate graph edges against source and benchmark lexical misses before considering embeddings or a broader ontology. |
| Keep knowledge current | Incremental local inventory and optional remote metadata sync. | Reprocesses changed content and records source/index state. | A managed ingestion service may be preferable for very large, rapidly changing libraries; the current pilot needs measured volume and hydration tests first. |

No measured, corpus-wide precision or recall is claimed. The existing answer metrics are heuristic proxies, and the focused fixture tests are not a labelled business-question benchmark. See [Review & Feedback](./04-review-and-feedback.md) and the [scanning initiative](../SCANNING_AND_TAGGING_INITIATIVE.md).
