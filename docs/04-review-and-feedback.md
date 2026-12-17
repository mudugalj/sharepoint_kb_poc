# 4. Review & Feedback (formerly RESULT) — inspect signals and give feedback

## What the user receives

Review & Feedback follows answer generation. Users review the answer segments, numbered citations, source records and any additional retrieved passages not cited. For selected structured SQL, the source detail includes the generated query and selected source files. A result can instead be an explicit out-of-scope notice, a passage-only fallback, or a visibly incomplete answer.

The user can open:

- **Trace:** the application's operational steps and evidence-selection summary;
- **Sources & citations:** source path, locator, excerpts and (for structured SQL) generated SQL;
- **Metrics:** answer-quality proxies, optional judge result and delivery measurements;
- **Accept / reject:** durable human feedback, with an optional note on rejection.

Liked complete passage-based answers may be offered for reuse when a later question appears equivalent. Structured-SQL answers are not offered for saved-answer reuse. Selecting structured files skips saved-answer reuse and runs the SQL query against the current files before any exact answer-cache lookup. Disliked answers are not reused. Rewriting after rejection creates a new plan and still requires approval.

## Metrics are signals, not measured accuracy

The local metrics are computed without an additional model call:

| Displayed measure | Current meaning and displayed reason | Limitation |
|---|---|---|
| Grounding | Share of substantial answer characters in segments with citations. The reason lists short snippets of uncited substantial segments and the cited/total character share. | Citation presence is not claim-by-claim verification. |
| Context precision | Cited sources divided by passages provided to the answer model. The reason states the cited and provided passage counts. | A context-use proxy, not standard retrieval precision against a labelled relevant set. |
| Context recall | Identifiers/quoted phrases, or question terms, found in cited text (and, for identifiers/phrases, the answer). The reason lists found and missing terms using the displayed recall basis. | Lexical coverage proxy, not standard recall against all relevant evidence. |
| Answer relevancy | Share of meaningful question terms found in the answer. The reason lists question terms not found by the same lexical match. | Heuristic text matching, not human-judged correctness. |
| Completeness (plan) | Planned outline points covered by term matching. The reason lists covered and uncovered outline points. | Heuristic text matching, not human-judged correctness. |
| Judge scores | Optional Claude Haiku 5.5 ratings for completeness, relevancy and groundedness after a complete answer. Each score includes a one-sentence reason based on the question, outline, answer and supplied passages. | Model assessment, not an independent benchmark or guarantee. |
| Delivery | Time, tokens, cost, cache use, rate-limit and completion details. | Operational measurements, not answer accuracy. |

Reasons explain the inputs and matching signals behind each displayed score; they do not upgrade the score into verified correctness. These remain advisory signals, not measured accuracy. There is no organization-labelled evaluation set establishing overall precision, recall, coverage or answer accuracy. The focused synthetic lineage and parser tests validate selected behaviors only. Do not turn these proxies into a global accuracy percentage.

For the current judge's limits and a comparison with independent LLM, deterministic and human scoring, see [Evaluation and judge](./cross-cutting/evaluation-and-judge.md).

## LLM use

The judge is configured as enabled and uses Claude Haiku 5.5 after a complete answer. It receives the approved question, answer and cited passages, and returns scores, a one-sentence reason per score, plus missing/unsupported-item notes. The local metrics and human feedback do not require an LLM. A judge failure is surfaced as a judge-error signal; it must not be interpreted as a passing score.

In the **Usage** tab, each question row also shows recorded model usage by configured label: `planner` for Plan & Approve, optional `structured_sql`, `answer` for Answer with Citations and `judge` for Review & Feedback. It includes per-stage input/output tokens, cache reads/writes and cost when available, as well as question totals. This is the current implementation, not a proposed feature. Older records may have totals without a reconstructable stage split.

## Recommended pilot experiment

Create a small set of real, approved business questions with owners marking expected source files/passages and acceptable answer facts. Include exact-code, synonym/paraphrase, multi-sheet Excel, repeated JSON, stale/missing source, ambiguous period and no-evidence cases. Track:

1. source coverage and extraction/truncation status;
2. whether the expected source appears among retrieved candidates and cited passages;
3. citation support and answer correctness reviewed by a business owner;
4. false positives, unanswered cases and time/cost.

Report the sample size, labels, test date and scoring rules. Add embeddings or a graph only if this experiment shows a repeatable gap they can plausibly address.
