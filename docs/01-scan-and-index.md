# 1. Scan & Index (formerly SCAN) — inventory, extraction, tagging and indexing

## Purpose and current sequence

Scan & Index is the active knowledge-ingestion path in Phase A. It reads a configured local folder (a DriveX-synced SharePoint folder in the Org profile), keeps originals in place and updates a local SQLite index:

**Inventory → extract structured sections → discover identifiers → deduplicate → tag → quality checks → build search index and links**

Run this phase once to build the knowledge base, then incrementally for new or changed files. Inventory preflight is not read-only: it can hash eligible files and update inventory rows. The separate source-reconciliation action is read-only and compares paths, size, modified time and saved status; it does not read content, hash files or contact SharePoint.

Unchanged files are generally skipped after the inventory check. Changed and newly eligible files are extracted and tagged. `force_retag` and `force_reextract` deliberately widen that work.

## Before the first scan: scope and knowledge design

1. Confirm the configured root is the intended and fully synchronized source scope. In the Org profile, cloud-only files not present locally are not indexed when `download_missing` is false.
2. Agree on which documents are authoritative, current and safe to send to the configured model service for tagging and answering.
3. Keep a stable, human-useful folder structure, for example:
   - `architecture/`, `business/`, `applications/`, `source-code/`, `infrastructure/`;
   - `data/schemas/`, `data/mappings/`, `data/lineage/`, `data/reference/`;
   - `operations/`, `governance/`, `change-management/` (approved decisions, change tickets and release notes).
4. Use meaningful file titles, owners, versions/effective dates, reporting periods and stable identifiers. Keep final sources separate from drafts, archives, generated extracts and duplicate snapshots.
5. Curate `config/taxonomy.yaml` and, for optional structured SQL, `config/structured_data.yaml`. Folder names are hints, not a substitute for controlled metadata or a data dictionary.

The scan does not impose this folder layout, move files, or automatically convert every Jira/change ticket into a trusted source.

## How formats and volume are handled

| Input | Current extraction behavior | Important boundaries |
|---|---|---|
| DOCX, Markdown, TXT, RST, YAML | Retains headings/sections and extracts text; DOCX tables are read as content. | Scanned images embedded in documents are not OCRed. |
| PDF | Extracts text by page and preserves page locators. | At most 500 pages per PDF by default. Image-only/scanned pages may yield little or no text; OCR is external. |
| Raster images and media | Skipped as `binary_media` by default. | No OCR, image captioning or transcription is performed by the current scanner. |
| PPTX | Extracts slide text into slide-level sections. | Visual meaning in images/charts is not interpreted as OCR or diagram understanding. |
| CSV/TSV | Uses the first row as the header and represents data as a table. | First 25,000 rows per table are indexed; cell text is capped at 400 characters. |
| XLSX/XLSM | Reads every worksheet separately. For each sheet, it chooses the fullest row among the first 15 rows as the header; a sheet with at most one populated header cell is treated as free text. | Formulas use saved/cached cell values; the app does not recalculate formulas. Tabular sheets are capped at 25,000 rows and 400 characters per cell. Free-text sheets are capped at 2,000 non-empty cell values. |
| JSON | Object arrays with consistent records become table-like sections; object keys and nested arrays retain section/key paths. | Repeated keys become columns/rows; nested values are serialized as text, not normalized into a relational model. Table rows are capped at 25,000 and cell values at 400 characters. A non-tabular list is capped at 5,000 items; a long object value at 400,000 characters. |
| JSONL | Object records are treated as rows; keys are discovered from the first 200 valid records. | Later-only keys are not added to the discovered columns. Malformed lines are skipped without a per-line error count. Records are subject to the 25,000-row and 400-character cell limits. |
| XML/XSD, SQLite, source code | XML is streamed into path/value/attribute rows; XSD becomes schema components; SQLite is read-only and table-based; supported code gets source text plus local Tree-sitter summaries. | SQLite tables and other tables obey row/cell limits. Code summaries are first-pass/local, not proof of runtime behavior or a complete repository graph. |

Supported extensions also include `.py`, `.sql`, `.js/.jsx/.mjs/.cjs`, `.ts/.tsx`, `.java`, `.scala`, `.sh/.bash`, `.xml`, `.xsd`, `.db` and `.sqlite`. Unknown extensions are treated as text only when their initial bytes decode as UTF-8 without a NUL byte; otherwise they are unsupported.

| Default limit | Value | Effect |
|---|---:|---|
| Maximum file size | 200 MB | Larger files are recorded as skipped, not extracted or tagged. |
| PDF pages | 500 per file | Pages beyond the cap are not indexed; quality/reporting flags should be reviewed. |
| Table rows | 25,000 per table/sheet | Later rows are not searchable as row passages; the table profile may still report total size. |
| Cell values | 400 characters | Longer cell values are truncated. |
| Chunks per file | 30,000 | Additional chunks are not stored; a `chunk_cap` quality flag identifies the condition. |
| Prose chunking | 1,400 target characters, 200 overlap | Provides passage-level search while retaining section hierarchy. |
| Table chunking | 2 rows per chunk | Keeps column names with row values for exact lookup. |
| Tagging sample | 14,000 characters per file | The tagger samples across sections; it does not read every extracted character as model input. |
| Tagging concurrency | 4 workers by default | Affects throughput and model request rate, not the completeness limits above. |

There is no configured total-file-count cap. Inventory walks the whole configured tree, and the initial scan must process eligible content; runtime and resource use depend on file count, size, formats, model calls and local disk. Measure the actual Org library before broad rollout rather than extrapolating from the synthetic fixtures.

## Scan progress, methods and durable logs

The Scan page reports phase progress and ETA, summarizes completion for the 50 most recently active folders in the current or last file-processing phase, and shows a live activity feed beside the counts. Per-file events show the operation/method, result, elapsed stage time, cumulative active processing time, and (after tagging) the metadata tags and actual LLM provider/model/token/cache/cost figures when available. Model cache hits and rules-only/fallback tagging are distinct from new model calls.

Each scan writes `scan_<UTC timestamp>_<run id>.jsonl` under `scan_log_dir` (default `logs/scans/`). The log is append-only JSONL and can be downloaded from the Scan page; the page also lists recent scan logs. It records file-relative paths, methods, outcomes, metadata tags, timing, model/request and token/cost metrics, and errors. It does not intentionally record extracted passages, full source text or prompts. Treat paths, identifiers, tags, request IDs and errors as potentially sensitive; apply access controls and retention to the log folder.

The `scan_started` record states the techniques in use. The current pipeline uses native extractors and Tree-sitter for supported code, a bounded local Graphify AST batch for code lineage, rules plus optional Claude metadata classification, and lexical FTS5 indexing. Graphify does not use a model; vector embeddings and semantic retrieval are not used.

Database, report and log output directories must be outside the configured source root. The scanner rejects a run if an output directory is inside that root, preventing accidental writes to or re-ingestion of generated artifacts. Scanning reads original content and stores tags in the index; it does not rewrite source file bytes. Optional Prepare Documents can write a separate prepared Markdown copy only after explicit human approval. Remote sync may still download or move files in the local mirror to reflect remote changes and may synchronize approved KB metadata; those are separate operations.

After a scan, **Per-file stage timings** shows the latest 100 extraction/tagging records; **Download stage timings CSV** exports those durations. These CSV timings remain stage durations, not end-to-end wall-clock time per file. Tagging is concurrent, so summed stage durations can exceed scan elapsed time. The JSONL audit log additionally includes inventory, identifier and skip/tagging activity, cumulative active processing seconds and token details.

## How metadata is assigned

Each eligible file can receive `KB Relevant` (Y/N/Review), primary and secondary domains, document type, project, origin, topics, regulations, systems, identifiers, summary, confidence and a reason. `config/taxonomy.yaml` governs the allowed domain/document/origin values and curated topics. Identifiers are found separately through configured patterns and learned structured-data columns.

Deterministic rules inspect path, name, extension, taxonomy hints and extracted content. If enabled and a model key is configured, the tagger also sees an outline, identifiers and a breadth-first sample drawn from each section (maximum 14,000 characters). Existing human overrides win over automated values. Exact duplicates are not sent to the tagger; duplicate/superseded rules prevent those records from becoming answer evidence. In the Org profile, relevance policy is `strict`; review flagged files and overrides rather than treating an automated Y as approval.

## LLM use and alternatives

Claude Sonnet 5.5 (`tagger`) is used for model-assisted tags on changed, eligible, non-duplicate files. Inputs include file metadata and sampled extracted content. A content-hash/prompt cache can avoid repeat calls. With no API key or when tagging is disabled, rules still produce labels; errors fall back to rules and are surfaced as quality flags. The model does not update the taxonomy file.

This rules-plus-sampled-model approach is chosen for transparent, incremental, pilot-sized classification. Fine-tuning is not used: it would not keep tags current as source files change, and would not by itself provide source-linked labels. An ontology or knowledge graph could improve term and lineage consistency, but needs a governed concept/relationship model and a labelled evaluation set first.

## Graphify code-lineage stage

Graphify runs after normal source extraction and before identifier detection/tagging. The scanner calls the installed `graphifyy` Python API locally, without invoking its CLI. It keeps Tree-sitter as the baseline, and adds a tagged, source-linked `code_lineage_graph.json` plus compact generated lineage sections in indexed code-file chunks. Original files are not changed, and generated artifacts must remain outside the selected source root.

The integration is bounded to configured supported code extensions, the existing 2 MiB AST size limit and a 5,000-file batch cap; the default worker count is two. A batch that exceeds the cap is reported without writing a partial graph. The artifact records source hashes, tool version, coverage and tokens. Any non-zero model-token report causes the graph to be rejected. The generated deterministic tags describe a `Code Graph` artifact and do not overwrite source-file tags.

The Scan activity feed records per-file batch completion/status plus the batch duration and node/edge/token summary. The Graphify API does not expose a measured runtime per input file, so these events must not be presented as individual file-duration measurements. For the question-specific metadata/file/hierarchy/evidence graph, see [Graphify lineage](./cross-cutting/graphify-lineage.md) and [Plan & Approve](./02-plan-and-approve.md).

Graph relations remain static hypotheses. Review important edges against source locations; do not treat them as a proof of runtime behavior. Graphify status and token counts are observable in scan logs, but this feature has not been validated against an organization's representative repositories.

## MarkItDown as a measured fallback, not a universal conversion

MarkItDown is **not integrated**. Do **not** convert every PDF, workbook or image to Markdown before using the current extractors. Native PDF extraction preserves page locators; the Excel reader preserves worksheet names and table-like rows; CSV, JSON, XML and SQLite have structured extractors. A generic conversion may flatten tables, lose exact row/column and page provenance, expand data, duplicate indexed content or add processing cost. It is not guaranteed to reduce work.

Evaluate MarkItDown only as a **fallback/alternate extractor** for specific files that current extraction flags as `little_text`, `no_text`, `unsupported_type` or demonstrably incomplete. For image-only PDFs and raster images, require an approved OCR/vision backend and verify its output against the source; merely converting a file to Markdown does not establish that its text was correctly recognized. For complex Excel, compare native worksheet extraction with converted output and retain native extraction unless the conversion measurably improves completeness without losing sheet/cell provenance.

Any accepted conversion should be derived data outside the source root, linked to the unchanged original, bounded by the existing size/page/row/chunk policies, and cached by source hash plus converter/backend version. Keep source locators and conversion warnings in the indexed record. A human should review conversions used for high-impact knowledge. Benchmark text coverage, locator fidelity, extraction time, index size and retrieval quality before enabling this path automatically.

## What to verify before trusting the index

- Compare source and saved inventory, then inspect skipped, error, low-confidence, `rules_only`, `rows_truncated`, `chunk_cap`, `little_text` and disagreement flags.
- Confirm authoritative versions are present and duplicate/superseded records are not the only copy.
- Check row counts, worksheet names, header selection and the last expected rows of large tables.
- For variable JSON, confirm keys in the first 200 records describe later records; inspect malformed JSONL separately because bad lines are silently skipped.
- Test business terms, aliases, identifiers, mapping fields and known source/target paths with representative questions.
- Treat folder structure and tags as navigation/filter signals. Search also uses extracted passage text and exact identifiers; it is not metadata-only.

See [SCANNING_AND_TAGGING_INITIATIVE.md](../SCANNING_AND_TAGGING_INITIATIVE.md) for the RAG, embedding, ontology, graph and reconciliation trade-offs.

For prompt-injection, content-eligibility, privacy, harm-prevention and source-protection requirements, see [Content safety](./cross-cutting/content-safety.md). No dedicated moderation/DLP classifier or redaction service is currently integrated; model prompt wording is not a guarantee of safe filtering.
