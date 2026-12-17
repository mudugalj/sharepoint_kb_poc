# Knowledge Compass operations and setup

Knowledge Compass turns a folder of project files into a searchable knowledge base while preserving the original files. It helps users navigate project knowledge through metadata, source-to-target lineage, and cited answers. The current default is a local folder. An optional org profile can read a SharePoint library that the OneDrive sync client keeps on the machine (DriveX).

> **Deployment status:** local mode is the default and is suitable for the current pilot. The SharePoint/DriveX path is an optional integration that still needs your organization's tenant, permissions, sync location and first-run validation. DriveX is the locally synced folder; the app does not replace or control the OneDrive sync client.
>
> **POC freeze baseline:** this operations guide and SPEC §0 describe the shipped behavior. Future changes should be explicit scope changes or fixes, with both references kept in sync.

For step-by-step operation and troubleshooting, see the [Knowledge Compass User Guide](../kb/static/user_guide.md) or open **Guide** in the app.
For the shareable, plain-language design flow, see [How Knowledge Compass was designed](../THINKING_MIND_MAP.md).
For the as-built scanning, metadata-tagging, retrieval and reconciliation process, see [Scanning, Metadata Tagging and Source Reconciliation](../SCANNING_AND_TAGGING_INITIATIVE.md).

It does three things:

1. **Scans supported files.** It reads content into a heading hierarchy, finds report/rule/ticket codes and avoids indexing duplicate content. It then tags each file with metadata: KB relevant Y/N, domain, doc type, project, origin, topics and identifiers.
2. **Answers questions** from the files tagged Y. The app presents a metadata-based plan for approval, then streams a cited answer.
3. **Can keep metadata in sync** with SharePoint or OneDrive in an org profile. Corrections made in the remote library can flow back into the KB.

The database is `data/*.sqlite`, and the web UI is at `http://127.0.0.1:<port>`. In local mode, Microsoft Graph is not used; if configured, the Claude API is used for tagging, planning and answers. In SharePoint mode, Microsoft Graph is also used for change detection and metadata sync.

---

## 1. How it works

**Phase A — Build the knowledge:** **Scan & Index** (inventory, extraction, identifiers, tagging and index), run once and then incrementally for new or changed files. **Phase B — Answer a question:** **Plan & Approve** (find candidate evidence and approve the plan) → **Answer with Citations** (stream from approved evidence) → **Review & Feedback** (inspect, accept or reject). **Store & Audit** supports both phases throughout.

**Prepare Documents** is an optional dormant capability with no UI entry point. The two-phase approach, LLM use and implementation rationale are summarized in [SPEC §0.1.2](../SPEC.md#012-two-phase-approach-and-llm-use) and [docs/README.md](./README.md).

### Design choices at a glance

| Decision | Why it matters |
|---|---|
| Read-only reconciliation before scanning | Quickly compares the local source folder with saved database state without changing the inventory; cloud changes still require remote sync. |
| Keep originals where they are | No destructive reorganization; local folders and DriveX remain the source of truth. |
| Store structure, locators and metadata | Search can find report codes and table rows while citations point back to a sheet, row range, page or source passage. |
| Require a reviewable plan and evidence | Users can inspect the interpreted question, files and graph before an answer; no passage evidence means no answer. |
| Incremental work with explicit quality flags | Changed files are reprocessed; unchanged files are skipped, and limits or extraction failures are visible for review. |
| Keep taxonomy human-governed | Scans learn per-file tags and identifiers; new topic suggestions do not silently rewrite the controlled taxonomy. |

**Scan.** The app inventories the configured local root on each scan. It uses file size/modified time as a fast check and SHA-256 when a file needs verification. Only new or changed files are extracted and tagged. A rescan with nothing changed takes about a second.
- Files are re-tagged only when their **text** changes. A file whose bytes change but whose text doesn't (re-saved, or properties written by SharePoint) is not re-tagged.
- Claude's tags are cached, so a re-tag with unchanged content costs nothing.
- Duplicate content is removed at three levels:
  - **Files:** exact copies and older versions are tagged N.
  - **Tables:** the same table in two files is indexed once.
  - **Rows and chunks:** repeated rows and passages are dropped.
- The Scan tab and the CLI show a progress bar with elapsed time and time left. The app also summarizes up to 50 recently active folders and shows a live per-file activity feed with method, tags, timings and actual model/token/cost details when available. Each run writes a downloadable JSONL audit log under `scan_log_dir` (default `logs/scans/`); the log omits source text/prompts but includes paths and metadata, so protect access and retention. After a scan, the latest 100 extraction/tagging timings appear in **Per-file stage timings**; the CSV link exports all records. These are per-stage durations, not total wall-clock time per file, and concurrent tag calls can overlap. Inventory shows live recent durations but is not included in the exported timing history.
- Scan database, report and log directories must be outside the source root. The scanner rejects output paths inside the source root. It reads originals and does not rewrite their bytes; optional Prepare Documents creates a separate Markdown copy only after explicit approval. Remote sync is a distinct operation that can update local mirror files or remote KB metadata.
- Review [Content safety](./cross-cutting/content-safety.md) before the Org pilot. Document prompts treat source text as untrusted and answer generation has safety instructions, but there is no dedicated content-moderation, DLP or secret-redaction service. Do not treat metadata tags or a successful scan as safety approval.
- In the app, each processing option first checks the local inventory, then presents files to process, total source size, a tentative duration and possible tagging cost. The scan starts only after **Accept and start scan**. Estimates use recent timings and size-weighted work units; actual duration may vary by file type, model availability, and remote changes.
- **Inventory preflight only** checks files (including SHA-256 reads when needed) and updates database inventory rows, but does not extract document text, tag, build the search index or poll the remote source. It is not a completed scan or a read-only report.
- **Reconcile source vs knowledge base** is a separate read-only check of paths, sizes, modified times and saved statuses. It does not hash or read file contents, alter the database, or query SharePoint; same-size/same-time replacements require a scan to detect.
- **Code understanding is part of Scan & Index.** Tree-sitter adds locally generated summaries and Graphify builds a bounded local AST graph for supported code files; the original source text is indexed alongside them. The question graph can link metadata, files, section hierarchy, retrieved/cited passages and related code edges. These static relationships are not a full repository or runtime proof; validate consequential edges against source. See [Graphify lineage](./cross-cutting/graphify-lineage.md) for limits and configuration.
- **Native extractors remain primary.** MarkItDown is not installed. Consider a measured fallback for specific weak or unsupported files only; keep page/sheet/cell provenance and compare converted output with the original. Scanned PDFs and raster images need an approved OCR/vision backend.

**Sync (SharePoint mode).** The sync runs when the app starts, on every rescan, and every `poll_minutes` while the app is running. Each run:
1. **Asks SharePoint what changed** since the last run, using the Graph delta query.
2. **Rescans the changed files.** The OneDrive client keeps DriveX up to date, so the KB reads the files there. Files listed in SharePoint but not on this device yet are reported, then scanned once they arrive.
3. **Pulls edits.** If someone changed the `KB_*` columns in SharePoint (for example, switched **KB Relevant** from N to Y), the change becomes a reviewer override in the KB. Values not in the taxonomy are ignored and logged.
4. **Pushes metadata.** Files whose KB metadata changed get their `KB_*` columns updated, in batches.

The app recognises its own writes, so they never trigger another scan.

**Ask.**
1. **You type a question.**
2. **Question help.** After you start typing, suggestions show matching prior questions and FAQ passages; the app does not show a recent/popular-question list. Selecting a past question fills the input but does not skip plan review or force answer reuse.
3. **Plan.** The scanner detects codes and searches metadata/content. Review the interpretation, candidate files, search terms, lexical KB context-fit and compact proposed graph before approval.
4. **Clarify when needed.** If the population, counting unit, reporting profile or period is materially unclear, the plan asks one focused follow-up and keeps answer approval disabled. Reply to rebuild the plan; no answer is generated until the updated plan is approved.
5. **Approve.** Click **Approve plan & answer**, or edit the question and create a new plan. For long graphs, use the expandable file and citation lists rather than crowding every node into the overview.
6. **Answer.** After approval, the answer streams with numbered citations to file › heading › page or sheet + rows. Count questions use a compact group-by table, identify the counting unit and calculation basis, and report a total only when the evidence supports a complete population. The answer uses the full width; compact Trace, Sources & citations and Metrics links below it open details on demand.
7. **Metrics.** The answer details show:
   - quality: grounding, context precision and recall, relevancy, completeness;
   - a judge score from 1 to 5;
   - delivery: time to first token, tokens, cost and rate-limit headroom.

**Model reliability.** Model calls share a configurable concurrency limit (`max_concurrent_requests`, default 2); the SDK retries transient rate-limit/server errors up to four times with a 600-second request timeout. Each logical call is recorded in SQLite as queued, running, complete, truncated, failed, or cached, without storing its prompt in the request log. The Usage tab shows recent completion states and errors. Exact planner results are cached against the full prompt and model settings; completed answer results are cached against the request, model settings and retrieved evidence. Only complete results are cacheable. Answers that reach the output limit are continued up to two times; if still incomplete, they are marked in the answer and Usage, and copy/feedback are disabled. The answer cache and request ledger live in the configured local SQLite database.

Completed, incomplete and reused answers are recorded in question history. An in-progress plan or answer is not a durable queue item and will not be restored after a page reload or server restart; request states are diagnostic only. Copy any question you need to keep.
7. **Feedback.** 👍 complete passage-based answers may be offered for reuse when the same question comes again. "Same" means the same report/rule codes and close wording; if the wording differs more, Claude decides. Structured-SQL answers are not offered for saved-answer reuse. When structured files are selected, saved-answer reuse is skipped and the SQL query runs against those current files before any exact answer-cache lookup; a matching cache result may be served only after that query. A reused answer costs no tokens. 👎 answers are never reused and are listed for review. Rejecting records the rating and opens a note; **Rewrite answer** uses the note in a new plan that must be approved, while **Finish** leaves the answer rejected.

**Structured analysis in Ask.** Place only approved lineage CSV/Excel files intended for querying under `source.root/structured_data/` (configurable with `structured_data.folder` in `config/settings.yaml`), then scan them. They remain available to ordinary passage search too. For a question that needs calculation, check **Need to count or trace structured data?**, then select only the relevant eligible files before creating the plan. If the box is unchecked or no files are selected, Ask continues normal passage/code retrieval without an error or SQL call. After plan approval, the app verifies that each selected file's current content hash matches its last Scan & Index fingerprint; changed files or missing fingerprints require a rescan, and no SQL answer is produced. It then generates a read-only SQL query using the selected schemas and `config/structured_data.yaml` lookup rules, executes it locally, then gives the bounded result to the answer model alongside retrieved KB passages. The SQL generator receives the question and schema, not source rows; the answer model receives the query result and retrieved evidence. Nothing is moved or rewritten automatically. Review the generated SQL in **Sources & citations** and verify calculations against the source. A query that needs clarification or exceeds its safety limits does not produce an answer.

Limits for this first version: at most 12 selected files, 250,000 input rows, 200 columns per table, 10,000 characters per cell, 200 displayed result rows and a 3-second SQL execution limit. Oversized or incomplete inputs fail explicitly rather than returning a partial answer. Excel formulas are read using their saved values; formulas are not recalculated. SQL citations identify the selected source files and query, but aggregated results do not yet provide per-result-cell citation locators.

The **☾ Dark / ☀ Light** control switches themes. The selection is saved in this browser; first visit follows the operating-system preference.

---

## 2. Key features

| Area | What you get |
|---|---|
| Scanner | Office/PDF, text, CSV/XLSX, JSON/JSONL, XML/XSD, SQLite and source code (Python, JavaScript/TypeScript, Java, Scala, SQL and shell). Heading/table structure, Tree-sitter code summaries, learned identifiers, deduplication and scan progress |
| Metadata | Relevance Y / N / Review, primary and secondary domains, doc type, project, origin, topics, identifiers, summary, confidence, quality flags. Reviewer overrides survive rescans |
| Relevance policy | `balanced`, or `strict` ("less is better": Y only for primary sources; flip KB Relevant later and rescan) |
| Search / Browse | Search is for passages; Browse is the file library, with folder, metadata, size, source-modification age and time-in-KB filters |
| Ask | Query-matched prior-question and FAQ suggestions (no recent list); user-approved plan and graph; optional SQL only for selected indexed CSV/Excel files in the configured structured-data folder; code AST summaries remain normal passage evidence |
| Appearance | Dark/light theme toggle; remembers the browser choice and follows system preference on first visit |
| Index tab | Overview, files and metadata (sortable, export to xlsx), quality checks, identifiers → files, links (duplicates, versions, same tables), taxonomy, Q&A memory |
| Usage tab | Persisted token/cost totals per question, completion states for model calls, stage/model/day breakdowns and cache/reuse totals; shows an explicit restart notice if an older running server lacks the question-history API |
| Sync | SharePoint `KB_*` columns or OneDrive Description; delta polling; pulls edits; pushes metadata |
| CLI | Everything the UI does: `status, scan, sync, login, logout, files, search, ask, feedback, quality, serve` |

---

## 3. Quick start (local folder, no sign-in)

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip install -r requirements.txt
cp .env.example .env                                # then set ANTHROPIC_API_KEY in .env
.venv/bin/python -m kb.cli scan --inventory-only    # counts files; estimates time and Claude cost
.venv/bin/python -m kb.cli scan                     # full first scan (incremental afterwards)
.venv/bin/python -m kb.cli serve --port 8010        # open http://127.0.0.1:8010
```

The folder to scan is `source.root` in `config/settings.yaml` (default `sample_docs/`). With no API key the app still works: tagging uses rules only, and you get the most relevant passages instead of written answers.

The sample corpus also includes clearly labelled **synthetic** MAS 610-style examples under `sample_docs/jsons/finance/`: a 10,000-row loan/deposit Excel mapping, Spark metadata JSON and Scala transformation code. JSON is parsed directly during normal scanning and remains in its source folder. The 10,000-row workbook is a retrieval/scale fixture, not an SQL source unless intentionally placed in the configured structured-data folder.

Three small synthetic CSVs under `sample_docs/structured_data/` demonstrate optional Ask-time SQL: `mas610_report_catalog.csv` (report cells, frequency and illustrative GL ranges), `product_counterparty_dimensions.csv`, and `mas610_lineage_etl.csv` (source-to-target and ordered ETL steps). `config/structured_data.yaml` defines their schemas, grain, keys, synthetic-data warning and allowed joins. These examples are fabricated for testing and are not official MAS 610 definitions, instructions, mappings, or regulatory guidance. Scan the files before they appear in the Ask selector.

---

## 4. Org setup: SharePoint library synced to DriveX

### 4.1 Before you start (with IT)
- **Approval to send document text to the Claude API.** Files tagged for the KB are sampled to Claude for tagging, and retrieved passages are sent when answering. Check this against your data-handling policy. Excluded folders can be listed in `scan.skip_dirs`.
- **Network access** to `api.anthropic.com` and `graph.microsoft.com`. Proxies are picked up from `HTTPS_PROXY`.
- **Python 3.12** on the machine.
- **The SharePoint library synced** with the OneDrive client ("Sync" or "Add shortcut to My files"). Note its local path (DriveX), for example:
  - Windows: `X:/RegReporting - Documents/KB`, or `C:/Users/<you>/<Org>/RegReporting - Documents/KB`
  - macOS: `~/Library/CloudStorage/OneDrive-SharedLibraries-<Org>/RegReporting - Documents/KB`
- **Files On-Demand.** The scanner must read each file, which downloads cloud-only files. For a large library, set the KB folder to **Always keep on this device**, or expect the first scan to download it.

### 4.2 App registration (once, Microsoft Entra admin centre)
1. **App registrations → New registration.**
   - Name: `Knowledge Compass`.
   - Supported account types: **this organizational directory only**.
   - No redirect URI.
2. **Authentication** → *Allow public client flows* = **Yes**. Sign-in uses a device code; there is no client secret.
3. **API permissions** → Microsoft Graph → **Delegated**:
   - `Sites.ReadWrite.All` and `User.Read`;
   - `Sites.Manage.All`, only if the app should create the KB columns itself.

   Ask an admin to **grant admin consent** if your tenant requires it.
4. Copy the **Application (client) ID** and the **Directory (tenant) ID**.

### 4.3 SharePoint columns
The app writes these columns on the library. Either let it create them (`sharepoint.create_columns: true` plus `Sites.Manage.All`), or ask the site owner to create them under **Library settings → Create column**:

| Internal name | Display name | Type |
|---|---|---|
| KB_Relevant | KB Relevant | Choice: Y, N, Review (this is the **KB flag** people edit) |
| KB_Domain | KB Domain | Choice: the domains in `config/taxonomy.yaml` |
| KB_DocType | KB Doc Type | Choice: the doc types in `config/taxonomy.yaml` |
| KB_Project | KB Project | Single line of text |
| KB_Origin | KB Origin | Choice: the origins in `config/taxonomy.yaml` |
| KB_AlsoIn | KB Also In | Single line of text |
| KB_Topics | KB Topics | Single line of text |
| KB_Identifiers | KB Identifiers | Single line of text |
| KB_Summary | KB Summary | Multiple lines of text (plain) |
| KB_TaggedBy | KB Tagged By | Single line of text |

Create each column with the **internal name first** (no spaces), then rename it to the display name. Writing column values updates the file's *Modified* date and *Modified by* (it shows as the person who signed in). It adds a version only if the library versions metadata changes. The file content is never changed.

People edit the KB with the first five columns. A value that isn't in the taxonomy is ignored and logged, then replaced with the KB value on the next push.

### 4.4 Configure
1. **`.env`** (never commit it):
   ```
   ANTHROPIC_API_KEY=...
   MS_CLIENT_ID=<application (client) id>
   ```
2. **`config/settings.org.yaml`:** fill in the four `YOUR…` values:
   - `source.root` = the DriveX path;
   - `sharepoint.site_url`, `library` and `folder`;
   - `sharepoint.tenant` = the tenant id or domain.

   This profile already sets `remote.mode: sharepoint`, a separate database (`data/kb_org.sqlite`) and `relevance_policy: strict`.
3. **Use the profile** in every terminal:
   ```bash
   export KB_PROFILE=org          # Windows PowerShell:  $env:KB_PROFILE="org"
   ```

### 4.5 First run
```bash
export KB_PROFILE=org                   # Windows PowerShell: $env:KB_PROFILE="org"
python -m kb.cli status                 # confirm org profile, DriveX source.root and remote = sharepoint
python -m kb.cli scan --inventory-only  # preflight local files and estimate time/cost; does not extract or index
python -m kb.cli login                  # sign in with your work account
python -m kb.cli sync --full            # establish a full Graph baseline, scan local files, sync KB_* metadata
python -m kb.cli status                 # verify the initial scan and sync before serving answers
python -m kb.cli serve --port 8010      # review Scan, Index and Usage in the browser
```

The sign-in token is stored at `~/.kb/msal_cache.json`, readable only by you and outside the project. `python -m kb.cli logout` removes it.

**Initial scan/index is a go-live gate. Do not treat the KB as complete until these checks pass:**
- Confirm the OneDrive sync client has finished syncing the exact SharePoint library/folder configured by `source.root` and `sharepoint.folder`. For a large library, mark the folder **Always keep on this device** and wait for hydration.
- Check the sync result for `missing_local=0`. With `download_missing: false`, cloud-only files are reported but are not extracted or indexed. Wait for DriveX to download them, then run `python -m kb.cli sync` again. Alternatively, set `sharepoint.download_missing: true` if IT approves Graph downloads, then run sync again.
- Confirm the inventory and Index counts are plausible for the selected folder. Inspect Scan logs and Index › Quality checks for `Error`, `Skipped`, `little_text`, `rows_truncated` and `chunk_cap`. Unsupported, encrypted, scanned/image-only or over-limit files may need a separate extraction/OCR workflow; they are not made searchable by a successful scan status alone.
- After a scan, use **Create cleanup report (.md)** on the Scan tab. It lists files that were skipped, failed extraction, hit a limit, produced very little text, or received uncertain/conflicting tags, with recommended next steps. It includes a Markdown structure template; it does not fabricate or rewrite source content.
- Long documents are extracted and indexed in bounded sections; structured formats report row, cell, page, or chunk truncation explicitly. Current defaults are 200 MB per file, 500 pages per PDF, 25,000 rows per table, 400 characters per cell, and 30,000 chunks per file (`config/settings.yaml`). Review any truncation flags before relying on answers from large files.
- Only files tagged **Y** are in the answer index. Review the relevance policy and metadata quality before sharing the app. A successful first sync is not the same as a fully reviewed or production-approved knowledge base.

**Review before trusting answers:**
- **Index › Quality checks:** files where the rules and Claude disagree, low confidence, missing identifiers, mostly duplicate.
- **Index › Files & metadata:** sort by relevance and doc type, and export to xlsx for a quick review with the team.
- **Fixing a file:** use the reviewer override in the file panel, or change **KB Relevant** in SharePoint. The next sync applies the SharePoint change.

### 4.6 Incremental updates (every day)
- Keep the OneDrive sync client connected and the DriveX folder available. The app polls SharePoint for Graph delta changes every `poll_minutes` while `serve` is running; you can also use **Sync now** or `python -m kb.cli sync`.
- For each delta, the app checks local files and incrementally extracts, re-tags and re-indexes new or changed content. Unchanged content is skipped. Metadata edits in SharePoint are pulled as reviewer overrides; updated KB metadata is pushed back to the `KB_*` columns.
- A SharePoint file that is not yet local remains out of the index. Wait for DriveX hydration (or enable `download_missing`) and sync again. After deletions, let the sync client remove the local copy, then sync so inventory removes it from the KB.
- **Adding a file to the KB later:** wait until it is present locally, set **KB Relevant** to Y if appropriate, then use **Sync now** (or wait for the next poll). Verify the file appears in Index and its expected chunks are searchable before relying on an answer.

---

## 5. Using the web UI

| Tab | Use it to |
|---|---|
| **Ask** | Type a question → review the interpretation, rationale and KB context fit → optionally select eligible structured files for read-only SQL → approve or rewrite → full-width streamed answer combining query results with cited passages. Code questions use ordinary indexed source/AST evidence. Use Trace, Sources & citations and Metrics below the answer. |
| **Search** | Content search (passages) and file search, filtered by domain / doc type / project / origin / relevance |
| **Browse** | Search names, paths, summaries, metadata tags and identifiers; combine the text filter with folder, metadata, file-size, source-age and time-in-KB filters. Click a file for its metadata, hierarchy, links, SharePoint/OneDrive state and reviewer override |
| **Index** | Review how files and metadata are set up: overview, files, quality checks, identifiers, links, taxonomy, Q&A memory (re-rate answers) |
| **Usage** | Per-question totals and recorded planner, optional structured-SQL, answer and judge stage usage (tokens, cache and cost); overall spend also includes scan-time tagging, with stage/model/day breakdowns and recent request states |
| **Scan** | Source and sync status (connect, *Sync now*, recent changes), scan controls with explanations, progress bar with time left, phase times, log, and a downloadable Markdown cleanup report with per-file findings and suggested remediation |

Scan buttons:
- **Inventory preflight:** checks local files and estimates scan time/tagging cost; it does not extract, tag, index, or poll the remote source.
- **Rescan new / changed files:** polls the connected remote source when enabled, then processes added or changed files.
- **Re-tag all files:** keeps extracted content and refreshes metadata tags and the index.
- **Rebuild extraction + index:** re-reads files, rebuilds sections/chunks, re-tags, and rebuilds the index; use after changing extraction settings.
- **Create cleanup report:** reviews the latest scan register and produces Markdown findings; it does not start a scan.

**Usage dashboard:** each question row shows overall input/output tokens, cache reads/writes and cost, plus the recorded usage line: `planner` (Plan & Approve), optional `structured_sql`, `answer` (Answer with Citations) and `judge` (Review & Feedback). These configured usage labels remain unchanged. Answer-quality measures remain with each answer under its Metrics link. The question history is paged. Overall spend includes scan-time tagging, which is not attributed to an Ask question; a first full Scan & Index is a one-time corpus setup cost, while later incremental runs may incur tagging cost for new/changed files or an explicit retag.

### Regression testing and operating safeguards

Tests use temporary databases and fixture folders; do not run test scans against `data/kb.sqlite` or your production corpus. The unit/integration suites run without Claude or a real Microsoft tenant:

```bash
PYTHONPATH=. .venv/bin/python tests/test_qa_scope.py
PYTHONPATH=. .venv/bin/python tests/test_browse_filter.py
PYTHONPATH=. .venv/bin/python tests/test_prescan.py
PYTHONPATH=. .venv/bin/python tests/test_text2sql.py
PYTHONPATH=. .venv/bin/python tests/test_code_graph.py
PYTHONPATH=. .venv/bin/python tests/test_question_usage.py
PYTHONPATH=. .venv/bin/python tests/test_extraction_limits.py
PYTHONPATH=. .venv/bin/python tests/test_scan_assessment.py
PYTHONPATH=. .venv/bin/python tests/test_lineage_retrieval.py
PYTHONPATH=. .venv/bin/python tests/test_usage_dashboard.py
PYTHONPATH=. .venv/bin/python tests/test_remote_sync.py
node --check kb/static/app.js
python3 -m compileall -q kb tests
```

The tests cover evidence-gated scope, clarification gating, query-matched question suggestions, Browse age/metadata filtering, schema-only SQL generation and its read-only table-scoped runner, structured-folder eligibility, Tree-sitter code summaries, per-question usage, truncation notices, cleanup reports, extraction limits, lineage retrieval and fake-Graph incremental sync. Pre-scan implementation/API code is retained for possible reconsideration but has no UI entry point and is not part of the current workflow. Run the focused test for a changed subsystem, then run all suites before release. A passing test suite does **not** prove first-scan completeness, real-tenant permissions, OCR coverage, or regulatory correctness; reconcile source counts, review quality flags, test representative questions against approved sources, and obtain business-owner sign-off.

## 6. Using the CLI

```bash
python -m kb.cli status
python -m kb.cli scan [--inventory-only] [--retag] [--reextract]
python -m kb.cli login | logout | sync [--full]
python -m kb.cli files "validation rules" --relevance Y
python -m kb.cli search "BU_0002"
python -m kb.cli ask "What does MAS 610 validation rule BU_0002 check?" [--yes] [--fresh]
python -m kb.cli feedback 12 like            # or dislike --note "wrong form"
python -m kb.cli quality
python -m kb.cli serve --port 8010
```

---

## 7. Speed and cost (measured on the pilot, Sonnet 5.5)

The first full scan is the one-time metadata/index build for the current corpus. Local extraction and indexing do not incur LLM charges; model-assisted tagging can. Incremental scans may have further tagging cost for new or changed files. The per-question breakdown is separate from scan-time cost.

| Step | Time | Cost |
|---|---|---|
| Rescan, nothing changed | < 1 s | $0 |
| Tagging a new or changed file | ~1 s per file (4 in parallel) | ~$0.017 per file |
| Plan (metadata search and review) | 6–9 s | ~$0.02 |
| Answer | first words in 1–1.6 s, complete in 4–10 s | ~$0.03–0.05 |
| Judge (Haiku 5.5) | after the answer | < $0.001 |
| Reused liked answer | instant (or ~6 s if Claude has to confirm it's the same question) | $0 (≤ $0.02) |

To reduce cost or time, change `config/models.yaml` (model and effort per job) and `answers.reuse_instant_score` in the settings.

## 8. Configuration reference
- `config/settings.yaml`: source root, `remote` (mode, polling), `onedrive`, `sharepoint`, scan skip rules, chunking, identifiers, tagging (`relevance_policy`, `prompt_version`), answers (reuse thresholds), retrieval.
- `config/settings.org.yaml`: org profile overrides (`KB_PROFILE=org`).
- `config/taxonomy.yaml`: the curated domains, doc types, origins, projects (with synonyms) and topic vocabulary. Scanning writes per-file tags to the KB database; it does not edit this YAML. New topic suggestions appear in Index › Taxonomy for review and can be added here deliberately. Changing the taxonomy and bumping `tagging.prompt_version` re-tags on the next scan.
- `config/models.yaml`: the model IDs, effort and max tokens per job (tagger, planner, answerer, judge), and pricing for the cost log. Edit this file to change models, then restart the app; model selection is not configured in `.env`.

## 9. Security and data
- **Secrets:** only in `.env` (git-ignored). The sign-in token is in `~/.kb/` with owner-only permissions. Neither is ever logged.
- **SharePoint:** the only writes are the `KB_*` column values. **OneDrive:** the only write is the Description. Nothing is uploaded, moved, renamed or deleted. In OneDrive mode, local copies of files deleted remotely are moved to `data/removed/`, never deleted.
- **Prompt injection:** document text is treated as data in every prompt, so instructions inside files are not followed.
- **Logs:** contain paths and counts, never document text.
- **Answers:** come only from files tagged Y. (The per-user access check against SharePoint permissions is on the roadmap, SPEC §0.12. Until then, scan only folders every KB user may read.)

## 10. Troubleshooting
| Symptom | Fix |
|---|---|
| `credit balance is too low` | Top up in the Claude Console (Plans & Billing). The app falls back to rule-based plans and passages |
| `These columns are missing on the library` | Create the KB_* columns (§4.3), or set `create_columns: true` with `Sites.Manage.All` |
| `AADSTS65001` / consent required | An admin must grant consent for the app's permissions |
| `AADSTS50020` | You signed in with an account from another tenant; use your work account in that tenant |
| Files reported "not on this device yet" | Wait for the OneDrive client, or set the folder to *Always keep on this device* |
| Answer view stuck | Hard-refresh the page (Cmd/Ctrl+Shift+R) after an update |
| Usage shows only overall totals or no question history | Restart the server after updating the app, then hard-refresh. The UI shows an older-API notice and keeps overall totals visible; question history is read from the same SQLite database and is not deleted by the restart |
| Scan says "a scan or sync is already running" | Wait for it; the Scan tab shows progress and time left |

## 11. Tests
```bash
PYTHONPATH=. .venv/bin/python tests/test_remote_sync.py     # OneDrive + SharePoint sync against a fake Graph (no network)
PYTHONPATH=. .venv/bin/python tests/test_browse_filter.py
PYTHONPATH=. .venv/bin/python tests/test_question_usage.py
PYTHONPATH=. .venv/bin/python tests/test_usage_dashboard.py # persisted question usage and pagination
PYTHONPATH=. .venv/bin/python scripts/eval_retrieval.py     # 20 retrieval questions, no Claude calls
```

The fake-Graph suite validates sync logic, not tenant-specific access or DriveX hydration. Complete the initial-scan go-live checks in §4.5 against your own SharePoint library before relying on answers.
