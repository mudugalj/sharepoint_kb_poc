# Foundation: Store & Audit (formerly STORE) — persist the knowledge and its history

## What is stored

Store & Audit is a foundation used throughout Scan & Index and every question-answering cycle. The local SQLite database (`data/kb.sqlite`, or the separate `data/kb_org.sqlite` in the Org profile) stores the knowledge register and operational state, including:

- source-relative paths, file size/modified time, content hashes, scan status and extraction warnings;
- extracted section hierarchy, locators, chunks and text hashes;
- file metadata/tags, discovered identifiers, taxonomy links and deduplication/relationship records;
- SQLite FTS5 passage and file indexes;
- model request states, usage, costs, caches and structured-query logs;
- completed answer history: question, plan, answer, citations, metrics, usage, cache/reuse source and feedback.

The database is an index and audit record, not a replacement for the source documents. Originals stay in the configured local folder/DriveX. Approved Prepare Documents copies, if that dormant feature is explicitly used, are stored separately and linked to the original.

## One-time scan cost versus per-question cost

The initial full scan builds the metadata and search index for the selected corpus. Local inventory, extraction, identifier matching, deduplication and index writes do not call an LLM. When model-assisted tagging is enabled, each eligible changed file may incur a tagging call; this is the one-time initial tagging cost for that corpus, subject to caching and model configuration.

Future incremental Scan & Index runs normally tag only new or changed files. A forced re-tag or a changed tagging prompt/taxonomy can cause additional model calls; the tag cache can reduce repeated cost. Scan-time tagging is reported in Usage's overall/stage/model totals, not attributed to an Ask question. Each question separately reports its planning, optional SQL-generation, answer and judge usage where available.

## What is not persisted as a durable job

Completed/reused answers and their details are persisted. An in-progress plan or answer is not a durable queue item and is not restored after a page reload or server restart. Do not treat request status as proof that an interrupted answer completed.

The model request ledger does not store each prompt, but the application also maintains response caches and question/answer history in SQLite. Protect the database, backups and logs according to organizational policy. Confirm access, backup and retention requirements before the Org pilot; the application is not a records-retention system.

## Remote metadata synchronization

In SharePoint mode, the application reads files from the locally synced DriveX folder. Microsoft Graph is used for change detection and configured `KB_*` metadata columns; SharePoint metadata edits can become reviewer overrides and app metadata can be pushed back. This is not a direct scan of cloud-only file content. Confirm DriveX hydration and tenant permissions before relying on completeness.

The separate reconciliation view compares the current local tree with saved database inventory and tag status without reading contents, hashing files, changing the database or calling Graph. A full inventory/scan is different: it updates SQLite inventory and may read file bytes/content.

## LLM and storage boundary

Store & Audit itself makes no model calls. It records usage and operational outcomes for LLM calls made in other functions, and caches can retain model responses locally. The current configuration sends selected tag samples, question-planning metadata/snippets, approved answer passages, optional SQL schema to the SQL writer, and bounded SQL results to the answer model. Review the [LLM map](../README.md#where-llms-are-used) and obtain the required data-handling approval.

## Operational decision

Local SQLite keeps the pilot self-contained and avoids a new database service. For a multi-user or production deployment, assess concurrent access, backup/restore, retention, access control, database growth and high-volume indexing against organizational requirements before expanding usage.
