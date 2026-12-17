# 2. Plan & Approve (formerly THINK) — question planning and evidence selection

## What this stage means

Plan & Approve is Phase B's first step: interpret a user's question, find supporting passages and metadata, identify material ambiguity, and present a reviewable plan. The user approves the plan before an answer is generated. It is not a promise that the model has a complete or infallible understanding of the knowledge base.

The user can inspect the restated question, identifiers, candidate files and their tags, search terms, answer outline, context-fit signal and proposed metadata graph. They can remove candidate files, edit search terms, reword the question or answer a clarification. An unresolved material clarification or no substantive passage evidence blocks approval.

## How evidence is found

1. Local code detects exact identifiers in the question.
2. The app searches extracted passages with SQLite FTS5/BM25, term coverage and phrase matching; rare identifiers can receive a separate exact-match pass.
3. File metadata—relevance, domain, document type, project, origin, tags and identifiers—filters or boosts candidate selection.
4. Near-duplicate passages are collapsed and result count per file is bounded.
5. The planner uses the supplied candidate metadata and matching snippets to form a plan. The user approves before the answer is generated.

This is **RAG**: retrieve current indexed evidence first, then use it to answer. Search is not solely metadata/dictionary based, and the current search does not use vector embeddings. Graphify builds a local question-lineage view that links planned metadata to candidate files, section hierarchy, retrieved/cited passages and related code edges. It helps show why a path is present; it does not replace lexical retrieval or act as a general business ontology.

Question-lineage construction is local and adds no LLM call or model tokens. The plan graph is available before approval; after retrieval, the answer graph reflects the passages actually retrieved/cited. Graphify status and any construction error are exposed rather than silently treated as success. See [Graphify lineage](./cross-cutting/graphify-lineage.md) for graph sources, bounds and limitations.

## LLM use

When configured, Claude Sonnet 5.5 (`planner`) receives the question, the KB catalog, candidate file paths and metadata, matching passage snippets, discovered identifiers and relevant prior-question summaries. It proposes a plan; it does not receive the full corpus. If a selected structured-data file is included, the planner receives its identity, not its data rows.

Without a model key, a deterministic rule-based plan is used. That fallback does not write a natural-language answer; the app can show matched passages instead. Question suggestions and exact identifier discovery are local and do not require an LLM.

## Optional structured-data branch

For a calculation/lineage question, the user may explicitly select eligible indexed CSV/Excel files from the configured structured-data folder. Only after plan approval does Claude Sonnet 5.5 (`sqlwriter`) receive the question and selected schema/data-dictionary/join definitions to generate a query. Raw table rows are not sent to the SQL generator. The generated query runs locally as bounded, read-only SQL; its bounded result can then be included in the answer evidence.

This is intended for curated mappings and reference datasets, not large transaction files, live operational databases, unrestricted SQL or real-time reporting. Schema and join accuracy remain business-owned.

## Why not embeddings, fine-tuning or a broad graph now?

| Alternative | Possible benefit | Why it is not the current default |
|---|---|---|
| Vector embeddings | Retrieve semantically similar passages when wording differs. | Exact codes and source wording matter; semantic similarity can confuse periods, products or fields. A labelled benchmark and hybrid-search pilot should show benefit before adding it. |
| Fine-tuning | Could standardize a stable classification or response style. | Not a current, cited store of changing documents; updating/removing knowledge and tracing exact source locations are harder. |
| Ontology / knowledge graph | Governed business concepts and multi-hop lineage can make relationships explicit. | The pilot now uses Graphify for static code lineage and a question-to-metadata/file/evidence view, but this is not a governed vocabulary or complete enterprise/runtime graph. Broader business ontology needs approved concepts, stable identifiers, relationship ownership and benchmark questions. |

**Pilot decision:** Graphify is enabled as a bounded local-only code and question-lineage feature. Verify its coverage and every consequential code edge against source, then measure whether the right business sources are present, extracted, tagged and retrievable. Consider broader vocabulary/data-lineage graphs or lexical-plus-vector search only for evidenced misses, and compare with labelled questions.
