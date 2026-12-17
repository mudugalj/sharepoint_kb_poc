# Project challenger review

**Review date:** 2026-12-17  
**Scope:** End-to-end Knowledge Compass pilot: source scope, scan/extraction, metadata, retrieval, answer generation, evaluation, persistence, operations and Org readiness. This is a process and implementation review, not a line-by-line security audit or tenant certification.

## Executive assessment

Knowledge Compass has a coherent, reviewable pilot design: it preserves source files, extracts into locatable sections, combines deterministic rules with optional sampled model tagging, retrieves evidence before answer generation, requires plan approval, cites source passages, and exposes scan/model usage and quality warnings. For curated material and reviewed questions, this is a sensible baseline.

**It is not yet a production assurance system.** The largest risks are source completeness and permission boundaries, extraction fidelity, file-level label quality, and the lack of a human-labelled retrieval/answer benchmark. Adding a graph or another model can improve discovery, but cannot compensate for missing, stale, inaccessible or incorrectly interpreted source material.

**Pilot decision:** proceed only with a bounded, owner-reviewed Org pilot after tenant permissions and DriveX hydration are validated. Keep high-impact decisions under human review. Do not present current metrics or the judge as measured accuracy.

## What is actually in place

| Area | As implemented | Challenger observation |
|---|---|---|
| Ingestion | Incremental local inventory, native format-specific extraction, identifiers, deduplication, quality flags and FTS indexing. | The pipeline is understandable and has useful caps, but a successful run is not proof every source was available or fully read. |
| Metadata | Rules plus optional Claude classification on a bounded sample; tags and overrides are stored per file. | Tags are useful navigation and retrieval signals, not authorization or truth labels. Review low-confidence, disagreement, skipped and truncated files. |
| Search | SQLite FTS5/BM25, exact identifier handling and metadata-aware ranking. | There is no vector retrieval or general semantic/business graph in the current implementation. Measure lexical misses before changing retrieval. |
| Code | Tree-sitter summaries plus a bounded local Graphify AST graph for supported code files; original source text remains indexed. | Graphify adds source-linked static code relationships and selected code edges in the question graph, but it is not complete cross-repository or runtime data-flow analysis. Org-repository coverage and edge quality still need measurement. |
| Answering | A plan is shown for approval, retrieved passages ground the streamed answer, and source locators are attached. Optional SQL is limited to selected configured files. | Approval controls the plan, not the truth or completeness of the selected sources. Verify citation-to-source fidelity and structured query bounds against Org examples. |
| Evaluation | Local heuristic metrics, an advisory same-provider LLM judge, and user feedback. | None is a human-labelled benchmark. A second judge may share errors and must be shadow-tested against human labels. |
| Operations | Source reconciliation, scan estimates, phase timing, quality flags and Usage reporting. Folder summaries and per-file extraction/tag timings are now visible in the Scan view. | Reconciliation sees the configured local root; it does not prove cloud-only files are hydrated or that every user has permission to every indexed file. |

## Highest-priority risks and recommendations

### 1. Treat source scope and access control as go-live gates

The SharePoint mode reads the configured local DriveX mirror. Incomplete hydration can make the index incomplete. The application does not currently enforce per-user source ACLs before passages are sent to the configured model provider. Therefore, pilot only a source scope that every user of this app is allowed to see, confirm DriveX hydration and tenant permissions, reconcile source/index counts, and have the business owner sign off on the allowed library/folder set.

### 2. Establish labelled quality measures before claiming accuracy

Build a small, representative set of approved questions with expected source files/passages, correct tags and expected answer points. Include exact identifiers, synonyms, multi-sheet Excel, variable JSON, scanned PDFs, stale/duplicate files, ambiguous questions and no-evidence cases. Have a domain reviewer label:

- source and file-scope completeness;
- retrieval precision/recall at a declared K;
- metadata-label correctness and review rate;
- answer correctness, completeness and citation support.

Report sample size, test date, rubric, disagreements and exclusions. Separate extraction failures from retrieval misses and answer-generation errors. Existing heuristic scores and synthetic tests must not be reported as corpus-wide precision, recall or accuracy.

### 3. Preserve native extraction; evaluate conversion only where it fills a measured gap

PDF page extraction and worksheet/table extraction already preserve useful source structure. MarkItDown is not part of the current dependency set. Do not convert every file pre-emptively: generic Markdown can flatten page, sheet, row and cell context, duplicate content, expand the index or add processing cost.

For scanned/image-only files, use an approved OCR/vision backend and compare its output with the original. For complex Excel, benchmark native extraction against any conversion on representative workbooks. Cache derived output by source hash and converter version, keep it outside the watched source root, retain original locators, and route high-impact conversions to human review.

### 4. Validate the integrated Graphify pilot against Org code

The app now runs the installed `graphifyy==0.9.130` Python API locally during Scan & Index for supported code files, preserving Tree-sitter and native extraction as the baseline. It writes a tagged graph artifact outside the source root, records hashes/version/coverage/tokens, and includes a bounded question-lineage view connecting metadata, files, section hierarchy, retrieved/cited evidence and selected code edges.

The implementation limits the Graphify code batch to 5,000 files of at most 2 MiB each, uses at most two workers by default, checks for zero model-token use, and rejects output paths inside the source root. The generated deterministic tags describe graph artifacts; they do not overwrite source-file tags. Before broadening use, run representative local-folder and DriveX/Org repositories through the pilot, inspect partial/skipped coverage and validate each important relationship against source. Compare Graphify with Tree-sitter on reviewed cross-file and symbol-to-data-flow questions; expand only if it improves correct path recall without introducing unsupported edges.

The integration is now declared in `requirements.txt`, but availability, policy approval, runtime and quality in the target Org environment remain unverified. Graphify has not been shown to improve organization-level accuracy; the current tests establish integration behavior only, not a labelled precision/recall result.

### 5. Keep the current judge advisory; test challengers offline first

The app's configured judge is Claude Haiku, from the same provider as the current planner/answer model. Keep it as a warning signal, not an accept/reject gate. A different model may provide a useful challenge, but only run it in shadow mode on the labelled set, with separate approval for evidence sharing. Compare false approvals, useful catches, human agreement, latency and cost before considering live use.

## Can this Copilot model review the project?

**Yes.** This review is a challenger assessment produced in the current Copilot SDK session, grounded in the inspected project documentation, scan/extraction code, search/answer flow, model gateway and tests. I can continue to challenge design decisions and review evidence as the pilot evolves.

**The running Knowledge Compass application cannot currently call this Copilot model.** Its model gateway is implemented with the Anthropic SDK, and `config/models.yaml` configures Claude jobs. There is no Copilot-model provider or runtime authentication path in the app. Do not imply that this review has been run automatically inside every scan or answer.

If a runtime challenger is later required, add a separately approved provider adapter and model configuration, explicit data-sharing controls, bounded inputs, request/usage logging, citations back to the source, and a shadow-mode evaluation first. The model's output should be a review recommendation with reasons and uncertainty—not silently rewrite tags, source files or answers.

## Source basis

- [Project overview](../README.md), [implementation SPEC](../SPEC.md) and [stage/process documents](./README.md).
- [Scan and extraction pipeline](../kb/scan.py), [inventory](../kb/inventory.py), [format-aware extractors](../kb/extract.py) and [Tree-sitter code graph](../kb/code_graph.py).
- [Tagger](../kb/tagger.py), [search](../kb/search.py), [answer flow](../kb/qa.py) and [Anthropic model gateway](../kb/llm.py).
- [Org settings](../config/settings.org.yaml) and [focused tests](../tests).
