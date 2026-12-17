# Scanning, Metadata Tagging and Source Reconciliation

> **Current process index:** the six-stage implementation, extraction limits, LLM touchpoints and Usage/cost split are documented in [docs/README.md](./docs/README.md) and the linked stage notes. For a critical end-to-end assessment, see the [project challenger review](./docs/project-review.md). This initiative remains the deeper discussion of metadata, RAG, Graphify/ontology options and reconciliation.

## Why this initiative matters

Metadata is the front door to Knowledge Compass. It helps decide which files are worth searching, which business area a file belongs to, and whether a result is suitable evidence for an answer. If a useful source is missed, misclassified, or out of date, a polished answer can still be wrong.

This note describes what the application does today, the limits of that process, and the practical controls for keeping the source folder and knowledge base aligned. It is an explanation of the current implementation, not a claim that automated tagging is always correct.

## The current scan and tagging flow

| Stage | What happens today | What users should check |
|---|---|---|
| 1. Source scope | The configured local folder is walked. In a DriveX deployment, this is the folder synchronized to the computer; it is not a direct scan of cloud-only files. Hidden folders and configured exclusions are skipped. | Confirm the configured root is the intended library and that DriveX has finished syncing the files you expect. |
| 2. Inventory | The database keeps a row for each source path, with file name, type, size, modified time, status and (when needed) SHA-256 content hash. Missing paths are marked deleted during a normal inventory run. The inventory preflight also writes inventory changes; it is not a read-only comparison. | Check for new, changed, missing, skipped and errored files. A file count alone does not prove that its contents were extracted correctly. |
| 3. Extraction | Supported documents are read into sections and chunks, retaining headings and source locations where available. Tables and structured formats receive format-specific handling. Supported source code also gets local Tree-sitter summaries for symbols, imports and relationships. | Review skipped, truncated, unreadable and weakly structured files. Image-only PDFs need OCR outside this application. |
| 4. Identifier discovery and deduplication | The scanner looks for exact report, rule, ticket and other identifiers. It identifies exact duplicate content and older/superseded copies so duplicate material does not become competing evidence. | Confirm the preferred, authoritative version is present and not marked as a duplicate or superseded. |
| 5. Metadata tagging | Rules inspect the file name, type, path and extracted text. If model-assisted tagging is enabled and configured, the tagger also receives a structured outline, discovered identifiers and sampled text from sections; it does not need the whole file to propose tags. Without model access, the rules still run. A failed model tag normally falls back to rules, with quality flags available for review. | Check `KB Relevant`, domain, document type, project, origin, topics, identifiers, summary, reason and confidence. Treat `Review` as a human decision, not an approval. |
| 6. Quality checks and human corrections | Low-confidence or conflicting results can be marked for review. Reviewers can correct key fields; saved human overrides are preserved across retags. Quality flags identify issues such as weak metadata or extraction concerns. | Prioritize `Review`, low-confidence, missing-core-metadata and extraction-quality items. Confirm a Y file is actually authoritative and useful for the question types it is meant to answer. |
| 7. Search index | Searchable passages and file metadata are indexed in SQLite/FTS5. The current content search uses lexical full-text ranking (BM25), exact identifiers and metadata filters. It is not a vector-embedding index. | Verify that important terms, identifiers, aliases and source passages can be found with representative business questions. |
| 8. Answer evidence | For an answer, Compass retrieves passages from the knowledge base and supplies them as context to the answer model. The answer streams with citations to the selected evidence. A plan is reviewed before answer generation. | Open the citations and confirm they support the answer. A citation proves where a passage came from; it does not by itself prove the passage is correct or current. |

### What the tags mean

- **KB Relevant = Y:** eligible as normal answer evidence after successful indexing.
- **KB Relevant = N:** deliberately excluded from normal answer evidence, for example because the file is a duplicate, superseded, blank, irrelevant or unsuitable.
- **KB Relevant = Review:** the system is uncertain or a quality rule requests a human decision. Do not treat it as confirmed authoritative content.
- **Domain, document type, project and origin:** help people filter and help the planner narrow a search. These are classifications, not proof of ownership or approval.
- **Topics and identifiers:** useful findability signals. Topics are per-file descriptive tags; they do not automatically rewrite the controlled taxonomy.
- **Human overrides:** corrections to supported fields are retained and take precedence over a later automated tag for those fields.

## What is actually searched?

Search is **not entirely through metadata tags and a dictionary**. It combines extracted source text with file metadata and exact identifiers:

- **Passage search:** SQLite FTS5/BM25 searches extracted chunk text, headings, context and expanded terms. The question's words and phrases influence ranking; rare exact identifiers can receive a separate match pass.
- **File search:** a separate full-text index covers file name, path, summary and stored tags.
- **Metadata filters and boosts:** relevance, domain, document type, project, origin, folder, extension, tags and identifiers can narrow or improve candidate selection.
- **Controlled dictionary:** `config/taxonomy.yaml` supplies the allowed domains, document types, origins, project aliases and curated topics used by tagging and browsing. It is not a full business ontology that automatically knows every synonym or relationship.
- **Structured-data dictionary:** `config/structured_data.yaml` describes the approved selected CSV/Excel tables, columns, keys and joins for optional read-only SQL. It is not the dictionary used for every document search.

For example, a question using an exact field name can match that field in indexed text and identifiers, then use metadata such as `Data Mapping` or `Data Lineage` to help focus results. A question using a business synonym absent from the source, aliases and taxonomy may not match reliably. Tags help organize and filter the evidence; they do not replace searching the evidence itself.

## Examples: current capability and boundary

| Example question | What the current solution can do | What it does not prove or guarantee |
|---|---|---|
| “Where is `D2_LOAN_INTEREST_RECEIVABLE` sourced and transformed?” | Search indexed mapping text and code summaries for the exact field and related identifiers; show candidate files and citations. The synthetic lineage test checks the target field, source column and month-end FX wording in its 10,000-row workbook, plus related Spark JSON and Scala examples. | The test is a deliberately small synthetic example, not validation of a real regulatory mapping or every row in an organization’s library. |
| “What does this field mean, and what are its approved aliases?” | Retrieve a glossary or dictionary passage when it is present, indexed and tagged. The taxonomy can constrain broad categories and known project aliases. | It does not infer a complete vocabulary or guarantee all abbreviations and synonyms are known. |
| “Count products by counterparty using the approved mapping files.” | If the user enables structured analysis and selects the eligible CSV/Excel files, generate a bounded read-only SQL query using their configured schema and allowed joins. | It does not query unselected files, live databases or large transaction feeds. A wrong or incomplete schema/lookup remains a source-data problem. |
| “Which function imports and calls this function?” | Tree-sitter summaries and the bounded local Graphify AST graph expose selected source-linked symbols and relationships in supported files. Fixture and Graphify integration tests exercise basic edges. | This is not a complete runtime data-flow proof. Dynamic dispatch, reflection, generated code, framework behavior, external dependencies and unsupported constructs can be missed. |
| “Explain this concept using different words from the source.” | It may work when content terms, identifiers, metadata or curated aliases overlap. | Lexical retrieval can miss a good passage when the wording differs substantially. The current app does not have vector embeddings. |
| “Show every path from a business term to a field, transformation, filter and report cell.” | It can retrieve explicit lineage written in supported mapping files and show related files when current identifier links exist. | It does not currently traverse a governed, multi-hop business ontology across all documents and code. Unrecorded edges cannot be inferred reliably. |

## Retrieval-augmented generation, fine-tuning and knowledge graphs

### Retrieval-augmented generation (RAG): chosen, with a specific retrieval method

Knowledge Compass already follows a retrieval-augmented generation pattern: it finds relevant, indexed evidence first, then gives that evidence to the answer model to produce a cited response. The source documents remain the maintained source of truth; an answer is not meant to rely only on information remembered by a model.

The current retrieval is **lexical and metadata-aware**, using SQLite FTS5/BM25, exact identifier matching, and metadata filters. It does not currently use vector embeddings. That is a deliberate, understandable baseline for a pilot where report codes, field names, product terms and exact source wording matter. It is also easier to inspect and operate locally. The trade-off is that a search can miss a good passage when the question and source use very different wording.

Adding embeddings would still be RAG; it would add semantic-neighbour retrieval beside (or blended with) the current lexical search. For example, it may find a passage about “loan runoff” for a question about “accounts closing” even when those words do not overlap. It may also return a semantically similar but wrong product, period or field. Exact identifiers, metadata filters, citations and a benchmark would still be required; embeddings do not fix missing files or wrong tags.

RAG is not an alternative to metadata quality. Retrieval can only find material that was included, extracted, tagged appropriately and indexed. Poor tagging or stale inventory can still exclude the right evidence.

### Why fine-tuning is not the selected way to load the knowledge base

Fine-tuning changes a model's behavior; it is not a dependable, current document store. It is a poor fit as the primary way to keep this changing project library available because:

- a changed document would not automatically update what the model learned;
- answers would be harder to tie to an exact current file, page, section or row;
- correcting a tag or removing a superseded source would not reliably remove its learned influence;
- training data preparation, evaluation, privacy approval and repeat training add operational work and cost.

Fine-tuning may be useful later for a stable, approved task such as consistent classification style, after a governed example set and measurable evaluation exist. It should not replace retrieval of current business evidence or citations.

### Ontologies and knowledge graphs: useful future complements, not current tagging engines

Compass currently has controlled taxonomy values, identifier relationships, document links, and local code-structure relationships. Those are useful foundations, but the application does **not** currently have a complete business ontology or enterprise knowledge graph that drives every tag and answer.

The application pins `graphifyy==0.9.130` and invokes its local Python AST API during Scan & Index for supported code files. It also builds a question-scoped graph joining planned metadata, candidate files, section hierarchy, retrieved/cited evidence and related selected code edges. Graphify does not replace the tagger or lexical search, and the graph is not a governed business ontology. Target Org availability and corpus quality still require validation.

A governed ontology or knowledge graph could add explicit concepts and relationships such as:

- business term → approved definition and aliases;
- report field → source field → transformation → filter → output;
- product or counterparty → stable identifier and approved classification;
- system → application → data store → owner;
- policy or change record → affected process, report and effective date.

This can improve relationship questions and disambiguate synonyms, but only if owners define, review and maintain the concepts and links. Automatically generated links should be proposals with source evidence and a review path, not assumed truth. A graph is not a substitute for checking source freshness, metadata quality or citations.

**Practical sequence:** strengthen the controlled taxonomy and glossary first; capture important lineage in structured, reviewable source files; measure search and tag quality; then add a small graph for proven relationship questions. Avoid building a large ontology before the business questions and accountable owners are clear.

### Graphify in this pilot: code lineage and question lineage

Graphify is enabled by default for a bounded code-lineage pilot, while Tree-sitter and native extraction remain the baseline. The scanner limits the batch to supported code extensions, 2 MiB per file and 5,000 files, writes tagged graph output/cache outside the source root, records hashes/version/coverage/tokens, and rejects output that reports non-zero model-token use. A generated lineage section is added to indexed code chunks without changing originals.

For business/data lineage, the useful relationships include:

`business term / alias → canonical field → source table.column → filter and transformation → target report.cell`

Start with one small, owner-approved domain and existing lineage files. Require every edge to retain its source file and locator. Compare graph-assisted results with current search using the same reviewed questions and expected paths.

At question time, a local Graphify builder links planned identifiers/domains/document types/projects to candidate files and their tags, then to section hierarchy and actual retrieved/cited evidence. Related code edges are included only for selected code paths. The view helps users inspect provenance; it does not change the underlying FTS5/BM25 retrieval or make graph relationships authoritative. Graph construction adds no LLM call or model tokens.

Do not treat Graphify as a whole-corpus tagging replacement or a complete business ontology. Review important edges against source locations; static graphs can be incomplete when behavior is dynamic, reflective, generated or configuration-driven. The implementation and local tests establish integration, not improved organization-level precision/recall. Broader adoption should depend on representative reviewed questions, edge correctness, path recall, source-location fidelity, coverage and performance.

### Should MarkItDown replace native extraction?

No. Keep the current format-aware extractors as the primary path: PDF extraction retains page locators, and Excel extraction keeps worksheet and table structure. Evaluate MarkItDown as a measured fallback for files flagged as unreadable, unsupported or incomplete. Image-only PDFs and raster images need an approved OCR/vision backend; conversion alone is not proof of correct recognition. For complex Excel, compare conversion with native worksheet extraction before switching, because generic Markdown may flatten cells and lose precise provenance. Derived conversions should remain outside the watched source tree, link to the unchanged original and be reviewed for completeness, locators, cost and retrieval value.

## Coverage, precision and recall: what is measured

### Current source snapshot

The following is a read-only measurement of the configured local **`sample_docs` pilot folder**, not the organization’s SharePoint/DriveX library. Reconciliation ran at **2026-12-17 00:04:27 UTC**:

- **215/215** visible source paths had database records; no new, missing, or size/modified-time-changed paths were detected.
- **175** files were marked `Y` and had `Indexed` status.
- **23** files were still `Inventoried` with no relevance tag; they have not completed extraction/tagging/indexing.
- **17** files were marked `N`; two of those were skipped by scan rules. `N`/skipped may be intentional exclusions, not automatically defects.
- No `Review` or core-metadata-incomplete files were reported by this check.

So the **path/inventory match was 100% for this local snapshot**, while the simple file ratio `175/215 = 81.4%` were currently marked Y and indexed. Neither number is semantic coverage or retrieval recall: there is no owner-approved list of all in-scope knowledge to serve as the denominator, and the 23 inventoried files still need processing.

### What the current quality numbers mean

The app's current `context_precision`, `context_recall` and context-fit values are **heuristics, not standard retrieval precision/recall**:

- `context_precision` is calculated as the number of cited source entries divided by the number of passages supplied to the answer model. It does not label each retrieved passage as relevant or irrelevant.
- `context_recall` checks whether planned identifiers/quoted phrases appear in cited text or the answer; when there are no such keys, it checks question terms in cited text. It does not know every relevant passage in the corpus and can therefore miss omissions.
- The search “coverage” signal measures lexical overlap between question terms and a passage. It does not measure what percentage of all required files or facts were found.
- The optional 1–5 model judge is another opinion-based signal, not independent ground truth.

The tests provide **narrow experimental evidence**, not a global accuracy score. `tests/test_lineage_retrieval.py` creates synthetic workbook, Spark JSON and Scala sources; its assertions pass for the known tail-row sentinel and expected source/target/transformation markers in search results. `tests/test_code_graph.py` checks selected symbols, imports and call edges in fixtures. These tests establish that those specific examples work; they do not measure false positives across a business corpus. No corpus-level tag accuracy, retrieval precision/recall, or end-to-end answer accuracy has been measured, so no such percentage is claimed.

For clarity, a **hypothetical metric example—not a Compass test result**: if a reviewed question has four relevant source passages and the top five results contain three of them, precision@5 is `3/5 = 60%` and recall@5 is `3/4 = 75%`. To publish real values, reviewers must first label the complete relevant set for each question.

### Proposed accuracy experiment

1. Agree on representative business questions across vocabulary, report/data lineage, code lineage and ordinary document search.
2. Have domain reviewers label expected files/passages and important lineage edges; resolve disagreements before scoring.
3. Run the same corpus and questions against current lexical search, lexical-plus-embeddings, and (where appropriate) ontology/graph-assisted retrieval.
4. Report precision@5/10, recall@5/10, missed-source examples, false-positive examples and source/index coverage separately. Score answer citation support separately from retrieval.
5. Keep the benchmark versioned and rerun it after taxonomy, extraction, embedding or graph changes.

Until that experiment is complete, the defensible conclusion is: exact identifiers and explicit synthetic lineage are demonstrated by tests; source path coverage is measurable; broad semantic accuracy and production precision/recall remain unmeasured.

## Quick source-to-index reconciliation

The Scan page now has **Reconcile source vs knowledge base**. It compares the current configured local folder (including a locally synchronized DriveX folder) with active source-file records in the database. It reports:

- paths present in the folder but not yet represented in the database;
- database paths missing from the current folder;
- file-size or modified-time differences from the saved inventory;
- records that still need scanning or indexing;
- metadata marked for human review or missing core fields on indexed Y records;
- known skipped files and folders that could not be inspected.

This check is **read-only**. It does not hash or read file contents, extract text, call a model, update database inventory rows, or contact SharePoint. It uses relative path, size, modified time and saved processing/tag status, and limits the displayed path details while preserving category counts.

### How to use it

1. Make sure the configured local folder is available. For SharePoint/OneDrive, wait for the local sync client to finish hydrating files.
2. Select **Reconcile source vs knowledge base** in **Scan**.
3. Review new, changed, missing, pending and metadata-review groups. An inaccessible-folder warning means missing-file counts may be incomplete.
4. For a cloud library, run **Sync now** first when cloud changes may be pending; reconciliation itself does not query Graph or the cloud.
5. If the report shows new or changed files, run **Rescan new / changed files** and review the estimate. If the content might have changed while preserving both size and modified time, use **Rebuild extraction + index** to force a reread.
6. Resolve metadata-review and extraction-quality items in **Index**, then reconcile again.

The existing **Inventory preflight only** remains useful before a scan estimate, but it is not the same operation: it upserts inventory state and may calculate hashes for files that need verification. Use reconciliation when you want a quick, non-mutating check first.

### Limits and safe interpretation

- A matching size and modified time is a quick consistency signal, not proof that bytes are identical. Same-size content replaced with a preserved timestamp requires a forced reread or hash-based scan to verify.
- The check sees only what is visible under the configured local root. A cloud-only file, incomplete DriveX sync, permission-denied folder, excluded directory or locked file can affect coverage.
- A missing database path may mean an intentional source deletion. Reconciliation reports the discrepancy; it does not restore or delete anything.
- `Skipped`, `N` and `Review` are different states. Some are intentional exclusions; investigate them in context rather than treating every count as an error.
- This is a document and knowledge workflow, not a live synchronization guarantee or transaction-level audit.

## Operating controls for a trustworthy knowledge base

1. Keep a clear source owner and an approved scope for each library.
2. Prefer authoritative, current specifications, decisions, mappings, runbooks and policy documents over duplicate exports and working copies.
3. Make files self-explanatory: meaningful titles, headings, defined acronyms, effective dates, owners and stable identifiers.
4. Keep a concise glossary and controlled taxonomy; agree who is allowed to change them.
5. Treat metadata tagging as a reviewable classification step. Sample representative files from every important domain and document type before broad adoption.
6. Maintain a small benchmark set of realistic questions and expected source files; repeat it after taxonomy, extraction or retrieval changes.
7. Reconcile after significant source changes, review quality flags, then run the appropriate scan. Do not treat a completed job as proof of full coverage.
8. Use citations and source checks for important decisions. Escalate unclear, conflicting or missing evidence instead of asking the model to guess.
