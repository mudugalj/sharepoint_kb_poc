# Knowledge Compass | User Guide

This guide helps business users prepare the knowledge base, ask grounded questions, and check the evidence before relying on an answer. For the as-built scan, tagging and reconciliation explanation, open **Scanning initiative (Markdown)** in the Scan tab; the project copy is `SCANNING_AND_TAGGING_INITIATIVE.md`. For the two-phase approach and LLM usage, see `docs/README.md`; for the plain-language flow, see `THINKING_MIND_MAP.md`. For installation, configuration, and SharePoint setup, see `docs/operations.md`. For the design and implementation baseline, see the SPEC.

## Quick path: Scan, Ask, Verify

1. **Prepare:** Ask your KB owner to add approved files, then use **Scan** to process new or changed content. Check that important files appear in **Index → Files & metadata** and are marked answerable.
2. **Ask:** Write one clear question and review the plan before selecting **Approve plan & answer**. Confirm that it reflects the right report, field, period, and source files.
3. **Verify:** Read the answer and open its citations or **Sources & citations**. Check that the cited passages or selected data support the result; verify important figures against the approved source.

### How scanning and tagging work

Compass first inventories the configured local folder, then extracts supported content, finds identifiers, handles duplicate/superseded files, applies metadata rules (and model-assisted tagging when configured), checks quality, and indexes eligible passages. The original source files stay where they are. `Y` files are eligible for normal answer evidence; `N` files are excluded; `Review` means a person should decide.

During a scan, the **Live scan activity** panel beside Counts shows the file, processing method, metadata tags, stage/cumulative active time and actual model/token/cost usage when a model call occurs. Download the run's JSONL audit log from the same panel. It is saved under `scan_log_dir` (default `logs/scans/`); it contains paths and metadata, not intentionally the document body or prompts. Protect the log folder because paths, identifiers and tags can be sensitive. The scan output directories must be outside the source root, and the scanner rejects configurations that place them inside it.

Scan & Index reads original artifacts and writes metadata to the KB database, not back into source file content. Optional Prepare Documents can produce a separate prepared Markdown copy only after a person approves it. Remote sync is separate and can reflect remote file renames/downloads or synchronize approved metadata. For content eligibility, prompt-injection, privacy and safe-response boundaries, use the [Content safety and source-protection guide](/docs/07-content-safety-guardrails.md). The canonical guide is at `docs/cross-cutting/content-safety.md`; the URL remains the existing application route. There is no dedicated content-moderation or secret-redaction service in this pilot; model prompts are a safeguard, not a guarantee.

Tagging is a useful filter, not an authority stamp. Check the `KB Relevant` value, domain, document type, project, origin, tags, reason, confidence and quality flags for important files. Open **Index → Files & metadata** to correct metadata; human overrides are retained across retags.

**Search is not only metadata tags and a dictionary.** Compass searches extracted passage text and headings with SQLite FTS5/BM25, and also searches file names, paths, summaries and tags. Exact identifiers and metadata filters/boosts help narrow results. `config/taxonomy.yaml` controls broad tag vocabulary; it is not a full synonym or relationship graph. `config/structured_data.yaml` describes joins only for selected CSV/Excel SQL questions. The app retrieves evidence before generating cited answers; it does not currently use vector embeddings or a business ontology to validate tags.

**Example:** an exact field ID such as `D2_LOAN_INTEREST_RECEIVABLE` can match indexed mapping or code passages and display their citations. A question phrased with an unrelated synonym absent from the source and curated aliases may be missed by lexical search. The separate scanning initiative gives examples of current limits and what embeddings or a governed graph could add.

**Graphify in this pilot:** during scanning it adds a bounded, local, source-linked static code graph beside the existing Tree-sitter baseline. The plan graph also shows metadata tags, candidate files, section hierarchy, and—after retrieval—the actual evidence passages, plus related code edges where available. It does not replace lexical search, create a complete business ontology, or prove runtime behavior. Check important code relationships against their cited source. Graphify is configurable and adds no LLM tokens; embeddings, MarkItDown and OCR are not integrated.

## Choose the right way to ask

| Your question is about… | Use… |
|---|---|
| A policy, report definition, business rule, or document explanation | Normal **Ask**. |
| What a code function does or where a value is transformed in code | Normal **Ask**. Code summaries are included during scanning. |
| Counting records, grouping values, or tracing a column across approved CSV/Excel mapping files | The optional structured-data selector in **Ask**. Turn it on and select only the relevant files. |
| JSON or JSONL content | Normal **Ask**. These files remain searchable and do not need to be flattened or selected for SQL. |

**Important:** bundled MAS 610-style examples are fabricated demonstrations, not official regulatory mappings or guidance. Use approved business sources for real decisions.

## Data preparation: Do and Don't

The **Guide** tab in the app displays this same user guide, so this checklist is available both in the workspace and in the app.

### Do

- **Organize for people, not for the scanner.** Keep the source folder structure that works for your team. Use clear, stable folders for business areas, systems, reports, or source types. Folder names help people browse, but the file content and metadata must explain what the information means.
- **Start with a small, understandable structure.** This is a flexible example; use only the areas your team needs:

  ```text
  source.root/
    business/                 # processes, requirements, policies, glossary
    architecture/             # solution, application, and integration views
    applications/
      <system-or-product>/
        overview/
        functional-design/
        code-or-repository-reference/
    technology/               # platforms, standards, approved technology choices
    data/
      dictionaries/
      schemas/
      mappings/
      lineage/
    infrastructure/           # environments, deployment, network, access
    operations/                # runbooks, monitoring, support, incidents
    governance/                # ownership, controls, privacy, retention
    change-management/         # decisions, releases, selected JIRA records
    structured_data/           # curated CSV/Excel for optional Ask-time analysis
  ```

  Keep the structure shallow enough to browse. If your source library is already organized well, keep it; do not move a live library just to match this example. Keep one authoritative copy rather than scattering duplicates across folders.
- **Put the right material in each area.** Architecture diagrams and decision records belong with architecture; business processes and rules with business documents; application behavior and code references with the application; schemas, dictionaries, mappings, and lineage with data; deployment details with infrastructure; runbooks and incident reviews with operations; ownership and controls with governance; and approved change decisions, releases, and relevant JIRA records with change management.
- **Curate change records.** Keep useful context such as the issue ID, decision, affected system/report, status, owner, and release date. Prefer approved change summaries and relevant tickets over bulk activity histories, comments, event logs, or an entire transactional ticket export.
- **Make documents easy to understand on their own.** Use a descriptive title, meaningful headings, one main subject per document, and consistent terms. Define acronyms, abbreviations, business synonyms, units, reporting periods, owners, and effective dates.
- **Manage business meaning deliberately.** Keep a small glossary of preferred terms, aliases, abbreviations, and definitions. Ask the KB owner to maintain the approved tags and structured-data lookup; a scan cannot decide which business meaning is authoritative.
- **Make lineage explicit.** For each mapping, state what one row represents, the source table and column, the target table/field/report cell, filters, transformation, join keys, and applicable period. Use stable report codes and exact `table.column` names.
- **Keep query-ready data curated.** Put only approved, relatively small mapping, reference, or lineage CSV/Excel files in `source.root/structured_data/`. Use one clear header row, consistent column names, one documented row grain, and stable keys. Keep the table meaning and allowed joins up to date in `config/structured_data.yaml`.
- **Ask focused questions.** Include the report/cell or field, period, filters, and whether you want a row count or a distinct count. Select only the structured files needed for that question.
- **Check before relying on answers.** Review scan quality flags, the plan, and cited source passages. Correct unclear or outdated source material and rescan it.
- **Check data approval first.** Only place information approved for indexing and, when configured, processing by the model service in the source folder.

### Don't

- **Don't use structured analysis as a transaction engine.** It is for bounded analysis of curated reference and lineage files—not live operational data, real-time reporting, large transaction tables, or replacing a database/warehouse/BI tool. It only runs read-only queries. Current limits are 12 selected files, 250,000 input rows total, 200 columns per table, 10,000 characters per cell, a 3-second query limit, and 200 displayed result rows. Filter or aggregate large data in an approved upstream system first.
- **Don't mix unrelated tables or add presentation clutter to query files.** Avoid merged headers, repeated header rows, subtotal rows, inconsistent column names, and undocumented meanings. Keep each table's row grain and keys clear.
- **Don't expect Compass to infer your business vocabulary or joins.** Define internal abbreviations and synonyms in the source material. Maintain the approved table relationships in the schema lookup; matching column names alone do not establish a safe join.
- **Don't assume SQL runs automatically.** It is optional and question-specific. If you leave it off or select no files, Ask continues with ordinary document and code search. JSON and JSONL are searchable as files; they do not need to be flattened into CSV.
- **Don't reorganize or rewrite originals just to fit the tool.** Scanning uses the existing source structure and does not create a new knowledge-base folder tree.
- **Don't treat a score or demo as proof.** Metrics are quality signals, not guarantees. The bundled MAS 610-style values are synthetic, not official. Check important results against approved business sources.
- **Don't expect Excel formulas to recalculate.** The app reads saved cell values, so verify workbook results and filters against the original.

## 1. Open Knowledge Compass

Open the Knowledge Compass link provided by your knowledge-base owner. If you cannot access it, or the source shown in **Scan** is not the one your team approved, contact the owner or support team. Application hosting, source connections, model-provider settings and credentials are managed by the administrator; business users do not need terminal commands or Python setup.

Only content approved by your organization should be added to the knowledge base or processed by a configured model provider.

## 2. First-time setup and scan

1. Open **Scan** and check the displayed source folder and remote connection status.
2. Select **Reconcile source vs knowledge base** for a quick, read-only comparison of the current local folder/DriveX mirror with saved paths, sizes, modified times, scan status and metadata-review flags. It does not read content, hash files, change database rows or query the cloud. Then use **Inventory preflight only** when you want a scan estimate; that operation updates inventory rows and may hash files that need verification, but it does not extract text or poll OneDrive/SharePoint.
3. Select **Review estimate** on **Rescan new / changed files** for the first full scan. Review affected file counts, total size, tentative duration, and potential tagging cost. Choose **Accept and start scan** to proceed or **Cancel** to stop before extraction/tagging.
4. Review the counts and quality flags. Open **Index → Files & metadata** to inspect file status and relevance; use **Index → Quality checks** for extraction and metadata warnings.
5. If files were skipped, failed, truncated, weakly structured, or uncertain, select **Create cleanup report (.md)**. Fix the source file or its structure, then rescan.

While scanning, the progress area shows phase counts and ETA, folder completion for up to 50 recently active folders, and recent per-file activity. After a scan, open **Per-file stage timings** for the latest 100 extraction/tagging records or download the full CSV. These are separate stage durations, not total wall-clock time per file; inventory durations are not included in the CSV.

A completed scan is not proof that every source was read correctly. Check the report for the files important to your work. Scanned/image-only PDFs and raster images need a separate OCR/vision process; OCR is not built into this app. MarkItDown is not installed or used by the current scanner.

Keep native format-aware extraction as the first choice: PDF pages and Excel sheets/rows retain useful source structure. If considering MarkItDown, test it as a fallback for specific weak or unsupported files, preserve links and locators to the original, and compare the converted output with the source. Do not assume conversion improves OCR, table fidelity, speed or answer accuracy.

If reconciliation shows files that are new or changed, run **Rescan new / changed files** and review the estimate. A match on size and modified time is a quick signal only; if content may have been replaced while preserving both, use **Rebuild extraction + index**. For SharePoint/OneDrive, sync first: reconciliation checks the local folder or DriveX mirror only and does not check cloud-only files.

## 3. Add, change, rename, or remove files

### Add a file

1. Place it under the configured source root (or in the synced library for your deployment).
2. For SharePoint/OneDrive, use **Sync now** if needed; then select **Rescan new / changed files**.
3. Check **Index → Files & metadata** for the new path, extraction status, and `KB Relevant` value.

Files marked `Y` are searchable and answerable. `N`, `Review`, skipped, or failed files will not provide normal answer evidence until resolved or explicitly reviewed.

### Change a file

1. Save the updated file to the same source location.
2. Run **Rescan new / changed files**.
3. Confirm its status, extracted text/chunk counts, and quality flags in Index.

The incremental scan uses path, size, and modified time to quickly skip unchanged files, then checks content hashes for files it needs to process. If content was replaced while preserving both size and modified time, the incremental scan may not notice it; use **Rebuild extraction + index** to force a reread. **Re-tag all files** refreshes metadata from already-extracted text and does not reread missed content changes.

If the file bytes changed but the extracted text did not, metadata tagging is normally not repeated. This avoids unnecessary model calls. If the extraction itself looks wrong, rebuild extraction and inspect the cleanup report.

### Rename or remove a file

- In a local folder, a rename is treated as a new path plus a removed old path. Run an incremental scan; the old path is marked deleted in the index and the new path is processed.
- Removing a local file and rescanning marks it deleted from the KB; it is no longer searchable. The app does not delete source files.
- In a synced OneDrive/SharePoint setup, use **Sync now** or let the configured polling run. Remote renames, deletions, and files not yet present on the device appear in the Scan sync status/log. OneDrive downloads that are deleted remotely are moved to the configured `data/removed` archive rather than erased.
- If SharePoint says a file is not on this device yet, wait for the OneDrive sync client or make the folder available offline, then sync/rescan again.

### Choose the scan action

| Action | Use it when | What it does |
|---|---|---|
| **Inventory preflight only** | Before a large scan | Counts and estimates; does not extract, tag, index, or poll remote changes |
| **Rescan new / changed files** | Normal maintenance | Reviews a local estimate first; after acceptance, polls the remote source when enabled and processes added or changed files |
| **Re-tag all files** | Metadata rules/tags need refreshing | Reviews an estimate first; after acceptance, reuses extracted text and reruns classification |
| **Rebuild extraction + index** | Extraction settings changed, content may have been missed, or the index is suspect | Reviews an estimate first; after acceptance, rereads files, recreates sections/chunks, retags, and rebuilds the index; slowest option |
| **Create cleanup report (.md)** | You need a remediation list | Reports scan findings; does not start a scan |

## 4. Ask a question

1. Open **Ask** and enter one clear question. For mapping or lineage, include the report code/cell and exact `table.column` names when known. After you type, suggestions may show matching past questions or FAQ passages; the app does not show a recent-question list. Selecting a suggestion fills the box but does not skip plan review.
2. Review **I understood your question as**, the identifiers, context-fit signal, candidate files, search queries, and answer outline. The context-fit signal measures lexical overlap; it is a search hint, not proof that the answer is correct.
3. Open **Show plan graph** to inspect how the question, metadata, candidate files, and evidence are linked. The compact graph is an overview; expand its lists for additional files or citations.
4. If the plan asks a clarification, answer it and select **Update plan**. Approval stays disabled until the updated plan is clear. If the context fit is weak or partial, inspect the candidate evidence before continuing.
5. Select the files and search terms that should guide retrieval, then choose **Approve plan & answer**.

### Ask-time structured CSV / Excel analysis

- Use this only when the question needs a count, grouping, or trace through structured mapping/lineage tables. For a document explanation or a code question, leave it off: Ask will use its usual cited passages, including the code summaries created during scanning.
- Only scanned CSV/TSV/Excel files inside the configured structured-data folder appear in the picker. The default is `source.root/structured_data/`. Put approved query files there before scanning; the app does not move files. The shipped examples are `mas610_report_catalog.csv`, `product_counterparty_dimensions.csv`, and `mas610_lineage_etl.csv`.
- To opt in for a question, expand **Need to count or trace structured data? (optional)**, check **Use selected data files for this question**, then choose the relevant file(s). This is optional. If the box is off or no files are selected, the question proceeds normally with no SQL and no selection error.
- The lookup setup in `config/structured_data.yaml` tells Compass what each table represents, what one row means, which columns form its keys, and which joins are allowed. Compass uses these definitions to write a read-only query; it does not guess a join merely because two column names look alike. If a needed relationship is missing, have the KB owner update that lookup file.
- After you review and approve the plan, Compass verifies that each selected file still matches its last Scan & Index content fingerprint, then runs the query locally on only the selected tables. If a file changed or has no fingerprint, rescan before querying. The SQL-writing model receives the question and schema/lookup definitions, not the table rows. The answer model receives the bounded query result plus retrieved KB passages so it can explain the result with context. A request that needs clarification or exceeds its limits reports that instead of silently using partial data.
- Open **Sources & citations** to inspect the generated SQL and source files. SQL citations point to the source files, not necessarily each contributing row; check important totals against the underlying data.
- Safety limits are 12 selected files, 250,000 non-empty input rows, 200 columns per table, 10,000 characters per cell, 200 displayed result rows, and a 3-second query limit. If a limit is exceeded or the query is invalid, the app reports the failure and does not silently answer from partial data.
- Excel uses saved cell values; formulas are not recalculated. Filtered sheets and saved formula values may affect results, so verify them against the workbook.
- JSON and JSONL remain supported by ordinary scanning and indexing. They are not flattened into a combined CSV, moved, or archived.

#### Useful questions for mapping and lineage files

Include the report code/cell and exact `table.column` names when you know them. Say whether you want a distinct count or a row count, and name the reporting period if it matters.

- "For MAS610_B1 cell B1-C08, which source table and column feed the report value? Show the path from source to output."
- "What filters are applied to `loan_accounting.gl_account` before it reaches this report cell?"
- "Walk me through the ETL steps for this column, in order. Include the joins and keys used."
- "Which product and counterparty dimensions are linked to MAS610_B1 B1-C08, and what are the join keys?"
- "How many distinct product categories are used by each reporting frequency in the selected reports?"
- "What is the synthetic example GL range for this report cell?"

The three included CSVs are deliberately small synthetic demonstrations. Their report labels, frequencies, GL ranges, product categories, and lineage rules are **not official MAS 610 guidance**. Use real approved mapping files for business answers.

### Selecting more files

Candidate files are checked by default. Expand **other candidates** to see additional retrieved files, then check files whose passages should be included. Selected files are given extra retrieval attention and their best matching passages are added. This is not a strict whitelist: other strong matches elsewhere in the indexed KB may still be retrieved. If the list is wrong, edit the search terms or question and create a new plan.

### Rewrite the question or plan

- Select **Edit question** to change the wording.
- **Update plan** searches again using the edited question; use this when the requested scope, identifiers, or meaning changed.
- **Use wording and answer** keeps the current retrieval plan. Use it only when the wording changes but the files and search scope are still appropriate. This option is unavailable while clarification is required or evidence is out of scope.
- If a liked saved answer is offered, choose **Answer fresh instead** when the current request differs in report code, period, entity, or meaning.

For count questions, name the population and unit if known (for example, distinct report types versus submission events), and specify any required reporting profile or period. The planner should ask one focused follow-up when an unresolved choice would change the result.

## 5. Read the answer and its details

- Answers stream after plan approval. Numbered citations are clickable and open the corresponding source passage and locator.
- **Copy answer** appears only for complete output. If the response reaches its token limit, the app continues it up to two times; if it is still incomplete, the answer is marked, cannot be copied or rated, and is not reused. Narrow or split the question and try again.
- The links below the answer open:
  - **Trace** — the app's activity record: identifier checks, candidate search, selected evidence, retrieval counts, and answer completion. It is not private model reasoning.
  - **Sources & citations** — cited passages and any retrieved passages not cited. Check the exact file, page/sheet/row locator, and quoted text when verifying a claim.
  - **Metrics** — quality proxies, optional judge review, and delivery data.
  - **Structured query** — when selected, the trace and Sources details include the SQL stage, generated query, and selected CSV/Excel sources. The SQL result is treated as additional evidence, not as proof that the original file was complete or correct.

Metrics are aids, not guarantees:

| Metric | What it means |
|---|---|
| Grounding | Share of substantial answer text linked to citations |
| Context precision (proxy) | Cited source entries divided by passages supplied to the answer model; it does not judge whether every passage is relevant |
| Context recall (proxy) | Checks selected identifiers/phrases in cited text or the answer; without those keys, checks question terms in cited text. It does not measure all relevant evidence in the library |
| Answer relevancy | Lexical overlap between the answer and question |
| Completeness (plan) | Planned outline points covered by term matching |
| Judge | Optional separate 1–5 review of completeness, relevancy, and groundedness; it may be unavailable or still running |
| Delivery | Retrieval/stream timing, tokens, cost, rate-limit headroom, and whether output was truncated |

These are heuristic or lexical proxies, not corpus-level precision/recall or proof of correctness. A normal precision@5/recall@5 test needs a reviewer-labelled set of relevant sources for each question. No broad retrieval precision/recall or end-to-end answer-accuracy percentage is currently claimed. See the **Scanning initiative (Markdown)** from the Scan tab for the current sample-folder coverage snapshot and a proposed fair benchmark.

## 6. Accept, reject, and rewrite an answer

- **👍 Accept** records a liked answer. A closely matching future passage-based question may offer it for reuse; structured-SQL answers are not reusable. Selecting structured files skips saved-answer reuse and runs the SQL query against the current files before any exact answer-cache lookup. Choose **Answer fresh instead** if the request has changed.
- **👎 Reject** records a dislike and opens the feedback panel. Add an optional correction note, then select **Rewrite answer** to create a new plan. Review and approve that plan before another answer is generated.
- **Finish** closes the rejection panel and leaves the answer rejected. Rejected answers are not reused. Rejecting a reused answer also flags its original for review.

Completed and incomplete answer attempts are saved in question history; only complete passage-based answers can be reused. Exact planner outputs and completed answers may be served from the local SQLite cache when the prompt, model settings and evidence match. Model calls are concurrency-limited (default 2), and the SDK retries transient rate-limit/server errors up to four times. The request ledger records queued/running/complete/truncated/failed/cache-hit states, timestamps, tokens and errors without storing prompts. An in-progress plan or answer is not a durable queue and is not restored after a reload or restart; request states are diagnostic only. Copy questions you need to keep.

## 7. Search, Browse, and Index

- **Search** finds passages or files. Use exact report codes, rule IDs, table/field names, or source wording when possible.
- **Browse** filters file names, paths, summaries, metadata tags, identifiers, folder, file size, source modification age, and time in the KB. Use age filters to identify stale sources; a recent scan does not mean the source itself is recent.
- **Index → Files & metadata** shows relevance, extraction status, tags, identifiers, and quality flags. Use **Quality checks** for flagged files, **Identifiers** to follow a code to files, **Links & duplicates** to inspect relationships, **Taxonomy** to review tags, and **Q&A memory** to review feedback.
- If a metadata value is wrong, use the file detail/reviewer override rather than editing the source document unless the source itself is wrong. Overrides are retained across scans. In a connected remote setup, supported edits to SharePoint columns or OneDrive Description can be pulled into the KB.
- Supported code files are extracted during ordinary scans with source text and Tree-sitter summaries. A bounded local Graphify AST batch supplements those summaries with source-linked code relationships; the question graph can connect selected code files to planned metadata, section hierarchy and retrieved/cited evidence. Code questions use indexed passages by default; SQL is not used for code. This is not a complete semantic or runtime data-flow graph. Validate important dependency claims against the cited source.

## 8. Usage

The **Usage** tab shows each query's input/output tokens, cache reads/writes and cost, with a stage line for recorded LLM calls: **planner** (Plan & Approve), optional **structured_sql**, **answer** (Answer with Citations) and **judge** (Review & Feedback). These configured usage labels remain unchanged. Reused or cached work can have zero new cost. Older question rows may have totals but no recoverable stage split.

The initial full scan builds the metadata and search index for the selected corpus. Local inventory, extraction and indexing are not LLM charges; model-assisted tagging can incur a one-time initial cost, shown in overall and stage/model totals rather than on a question row. Later incremental scans usually process only new or changed files, though forced re-tagging can incur further cost. The tag cache may avoid repeat calls. Overall Usage includes scan-time tagging as well as Ask queries.

The answer judge is an advisory model score, not a second source of truth or a replacement for checking citations. See `docs/cross-cutting/evaluation-and-judge.md` for the current judge, alternatives and the recommended pilot evaluation. See `docs/project-review.md` for the challenger review of the overall process and prioritized risks.

If Usage shows only overall totals with an older-API notice, restart the server after an application update and hard-refresh the browser. The SQLite Q&A history is separate from pending browser requests.

## 9. Troubleshooting and edge cases

| Symptom | What to check / do |
|---|---|
| A new file does not appear | Confirm it is under `source.root`, is not hidden/locked/zero-byte, skipped by extension, or over the configured size cap. Run the incremental scan and check **Index → Files & metadata**. |
| A changed file still shows old content | Run the incremental scan and inspect its status. If the file preserved both size and modified time, use **Rebuild extraction + index**. Re-tagging alone does not reread content. |
| A PDF or workbook is incomplete | Check the cleanup report and quality flags. PDFs are capped at 500 pages by default; tables are capped at 25,000 indexed rows and cells at 400 characters. Increase a limit only after testing resource impact; scanned PDFs need separate OCR. |
| A file is present but not answerable | Check that it is indexed as `Y`, not `N`/`Review`, skipped, deleted, or failed. Review extraction text and quality flags, correct the source or metadata, then rescan/re-tag. |
| A duplicate or old version appears | Inspect **Links & duplicates** and the `duplicate`/`superseded` status. The canonical file is used; the others are excluded from normal answers. |
| The plan found the wrong files | Check the interpreted question and identifiers. Add exact codes, field names, synonyms, or source terminology to the editable search queries; open **other candidates** or rewrite and replan. |
| The answer is too broad or too long | Rephrase the question to specify the result, population, profile, and desired compact format. For a count, request a grouped table and inspect its counting method and citations. Reject with a correction note and rewrite if needed. |
| A count or frequency is ambiguous | Do not approve a guessed interpretation. Answer the planner's clarification, especially for distinct report types vs submissions, reporting profiles, and periods. If no clarification appears but the sources conflict, edit the question to state the intended scope. |
| Structured SQL asks for clarification or fails | Clarify the population, unit, period, and grouping in the question, then create and approve an updated plan. Check that the selected files are indexed and within the documented row/column/cell/query limits. The app does not return a success-shaped answer for a failed or incomplete SQL query. |
| A structured result looks incomplete or unexpected | Check selected files, workbook saved values/formulas, headers, and SQL under **Sources & citations**. Results are capped at 200 displayed rows; oversized inputs fail rather than being silently truncated. Verify critical calculations in the original file. |
| A citation does not support a claim | Open **Sources & citations**, inspect the quoted passage and locator, then reject with a note or revise the question/plan. Do not rely on a metric score as proof. |
| The answer has no supporting passages | Review the context-fit signal and candidate files. Search Browse/Index for the exact identifier or missing file, then correct the index or narrow the question. The app blocks answers when it has no substantive passage evidence. |
| SharePoint/OneDrive file is not local | Check sync status and recent changes. Wait for the OneDrive client or mark the folder available offline; then sync and rescan. A remote listing alone does not mean the file was indexed. |
| Question suggestions are not shown | Suggestions appear only for matching saved questions or FAQ passages. No match is a normal empty state; ask the question directly. |
| Planning or answer generation fails | Check the visible notice, API key, service credit/network availability, and server logs. Without a model service, Ask can show rule-based plans/passages but cannot produce the normal generated answer. |
| Model request is slow or rate-limited | Check Usage → Recent activity → Model request completion for queued/running/failed states and the request error. Concurrent calls are bounded; the service retries transient failures. Retry after the indicated wait, or ask your administrator to review the tenant's model-call limits. |
| Answer stops mid-sentence or hits its token limit | The app attempts up to two continuations. If still incomplete, it records the attempt as incomplete and disables copy/feedback/cache reuse. Narrow the question or split the requested output into smaller parts. |
| Usage appears blank after an update | Refresh the page first. If it reports an older Usage service, contact your administrator to update the application. Do not clear application data; completed Q&A and usage are stored there. |
| Ask shows `OperationalError: no such table: llm_requests` | The application needs an administrator update. Ask them to restart the current service; its startup creates the missing request table without clearing Q&A history. Then refresh the page and retry. |
| A question disappears after reload | Only completed/reused answers are persisted; unfinished requests are not queued or recoverable. Keep a copy of the question before refreshing or restarting. |
| Scan says another scan is running | Wait for the current run to finish; watch the progress bar and log. Do not start a rebuild concurrently. |

## 10. Good operating habits

- Review the question interpretation, candidate files, and citations before trusting an answer.
- Use exact identifiers and ask for one measurable result at a time.
- For regulatory counts, verify the population, profile, frequency definition, total, and source rows with the responsible business owner.
- Keep synthetic examples separate from official regulatory sources.
- Use **Create cleanup report** after a scan with errors or quality flags, and resolve the important findings before relying on the KB.
