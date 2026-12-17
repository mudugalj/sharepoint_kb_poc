# How Knowledge Compass works

Knowledge Compass first builds a searchable knowledge base, then uses it to answer each question with inspectable evidence. **Phase A is run once and then incrementally; Phase B runs for every question. Store & Audit supports the work throughout.**

## Before building the knowledge

Agree what knowledge is in scope and what counts as an authoritative source. Keep originals unchanged; separate current approved materials from drafts, generated outputs, old versions and raw transaction extracts. Decide who owns the vocabulary, business definitions, lineage mappings and review of uncertain tags.

Use an understandable folder layout for people, for example:

`architecture/` · `business/` · `applications/` · `source-code/` · `infrastructure/` · `data/schemas/` · `data/mappings/` · `data/lineage/` · `operations/` · `governance/` · `change-management/`

Folder names aid navigation but do not define meaning by themselves. Use clear filenames and headings, stable identifiers, owners, effective dates, versions and reporting periods. Maintain a glossary of approved names and aliases, and document lineage grain, source, target, joins, filters and transformations. Keep the controlled taxonomy and structured-data schema reviewed by business owners.

## Phase A — Build the knowledge (one-time, then incremental)

### 1. Scan & Index

Inventory the configured local folder, extract supported files into sections and locators, discover identifiers, remove duplicate or superseded evidence, apply file-level metadata, flag quality issues and build the local search index. A DriveX setup reads the locally synchronized copy, not cloud-only content.

Tags help filter and rank evidence; they do not replace passage search. The configured model can help tag changed files from a bounded sample; rules and human overrides remain available. Large workbooks and variable JSON have explicit row/cell/chunk limits, so a completed scan is not proof every value was indexed.

Run this phase once to build the knowledge base, then incrementally for new or changed files.

→ [Scan & Index details](./docs/01-scan-and-index.md)

## Phase B — Answer a question (every time)

### 2. Plan & Approve

The app combines lexical passage search, exact identifiers and file metadata. It shows a proposed interpretation, candidate files, search terms, context-fit signal and answer outline. The user may clarify, edit and approve the plan. No supporting passage means no generated answer.

Optional structured SQL is a separate, explicit path for selected, configured CSV/Excel reference data. It is not a general transaction-query feature.

→ [Plan & Approve details](./docs/02-plan-and-approve.md)

### 3. Answer with Citations

After approval, the app streams a concise answer from retrieved passages and maps citations to source locators. The user can open the citation to inspect the excerpt. A citation shows provenance; it does not prove the source is correct or current.

→ [Answer with Citations details](./docs/03-answer-with-citations.md)

### 4. Review & Feedback

The answer view provides sources, operational trace, heuristic metrics, delivery information and human accept/reject feedback. Metrics are not benchmark precision/recall; no organization-labelled accuracy score is claimed. A rejected or weak answer should lead to better source coverage, tags, vocabulary or schema—not an unsupported guess.

→ [Review & Feedback details](./docs/04-review-and-feedback.md)

## Foundation and add-ons

### Store & Audit

SQLite stores inventory, extracted hierarchy, tags, identifiers, search index, model usage, completed answers, citations, metrics and feedback. Source files remain in their original folder; the Org profile keeps a separate local database and optionally synchronizes SharePoint metadata. This foundation is active throughout both phases.

→ [Store & Audit details](./docs/foundations/storage-and-audit.md)

### Prepare Documents

This optional capability is dormant and has no current UI entry point. When explicitly invoked and approved, it can create a separate prepared Markdown copy; it does not overwrite the original.

→ [Prepare Documents details](./docs/optional/prepare-documents-prescan.md)

## Cross-cutting guidance

- **Content safety:** keep source protection, prompt injection, content eligibility and safe-response boundaries visible; model prompts are not a guarantee. See [Content safety](./docs/cross-cutting/content-safety.md).
- **Graphify lineage:** bounded local code lineage and question-to-evidence links complement, but do not replace, lexical retrieval. See [Graphify lineage](./docs/cross-cutting/graphify-lineage.md).
- **Evaluation and judge:** local metrics and model scores are advisory signals, not measured accuracy. See [Evaluation and judge](./docs/cross-cutting/evaluation-and-judge.md).

## Where models are used

Configured models can support optional document preparation, changed-file tagging, question planning, selected-file SQL generation, answer writing and judging. Inventory, parsing, lexical retrieval, code summaries, local metrics, citation mapping and storage do not require an LLM. See the [complete LLM-by-phase map](./docs/README.md#where-llms-are-used).

## Principles and boundaries

- **Don't** treat a scan as proof of coverage. Reconcile the source and review skipped, error, truncation and metadata-quality flags.
- **Don't** index huge transactional files as a substitute for a warehouse or live reporting system. Use bounded, curated reference/mapping files for the optional SQL path.
- **Do** keep folder structure clean, source versions explicit and the taxonomy/data dictionary governed.
- **Do** distinguish Graphify's bounded local code/evidence lineage views from retrieval: the answer search remains lexical RAG, and Graphify is not a complete business ontology or runtime code proof. Embeddings are not enabled.
- **Do** test questions with business owners and cite the exact source before using an answer operationally.

For deployment, setup and troubleshooting, use [docs/operations.md](./docs/operations.md). For detailed RAG, graph/ontology and reconciliation rationale, see [SCANNING_AND_TAGGING_INITIATIVE.md](./SCANNING_AND_TAGGING_INITIATIVE.md).
