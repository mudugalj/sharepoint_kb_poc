# Cross-cutting: evaluating answers, the judge and whether to add another scorer

## Recommendation in one sentence

**Keep the existing single judge for the Org pilot as a secondary warning signal; do not treat it as approval or truth, and do not add a second production scorer until a labelled business evaluation shows that it catches errors the current judge and human review miss.**

This is a documentation recommendation. The current implementation remains unchanged and is described below as built.

## What the current judge does

After a **complete** answer, the application calls the configured `judge` model (currently Claude Haiku 5.5, enabled in `config/models.yaml`). It receives the approved question, answer, planned content and cited passages (up to 3,000 characters per cited passage in the judge prompt). It returns 1–5 scores for:

- **Completeness:** whether the answer covers the requested points.
- **Relevancy:** whether it stays on the approved question.
- **Groundedness:** whether claims are supported by the supplied cited evidence.
- It gives one concise, evidence-based reason for each score.
- It also returns short lists of missing points and unsupported claims.

The judge is not called for an incomplete answer. Its result is stored with the answer and appears in answer metrics, Q&A history and Usage. The Usage row records the judge's tokens/cost separately when available.

The per-score reasons are generated as part of this same judge request; they do not add another LLM call. Older stored judge results may not contain reasons, and the UI omits the reason line for those records.

## What the judge is not

- It is **not independent ground truth**: the answer model and judge use models from the same provider, and both can share blind spots.
- It does not inspect the whole SharePoint library, prove that the correct source was retrieved, or validate that the source itself is current and authoritative.
- It does not calculate standard retrieval precision/recall. Those require a labelled set of questions and known relevant passages.
- A high score is not a compliance approval; a low score is a useful reason to inspect the answer and citations.

The local metrics (`grounding`, `context_precision`, `context_recall`, answer relevancy and outline completeness) are separate, inexpensive lexical/structural proxies. Their deterministic reasons show unmatched answer segments, cited passage counts, found/missing terms and outline coverage behind each score. They are not another independent scorer and are not calibrated accuracy percentages. All reasons and scores are advisory signals, not measured accuracy or proof of correctness.

## Options considered

| Evaluation method | What it can add | Trade-offs and failure modes | Pilot decision |
|---|---|---|---|
| Current single LLM judge | Fast, structured feedback against the supplied question and citations; highlights missing/unsupported claims. | Correlated model/provider errors; can reward plausible wording, miss bad retrieval, or misread ambiguous evidence. Adds per-answer latency and cost. | Keep, but label as an advisory signal. |
| Second LLM judge from a different model/provider | A second perspective may expose disagreement or provider-specific blind spots. | Still probabilistic, may agree for the wrong reason, and disagreement needs a resolution rule. Adds cost/latency and may send answer/evidence to another provider, requiring separate data approval. | Do not add to every answer yet. Shadow-test on a labelled sample first. |
| Deterministic checks | Strong for exact identifiers, citation presence, allowed SQL shape, row/cell limits, arithmetic reconciliation and required fields. | Cannot reliably assess nuanced meaning, source authority or whether a paraphrased claim is semantically supported. | Use alongside the judge where a rule is objective; not a replacement for semantic evaluation. |
| Human domain reviewer | Can assess policy meaning, source authority, materiality and business correctness; supplies trusted labels. | Takes time and does not scale to every interaction. Reviewer agreement can vary unless the rubric is clear. | Essential for the pilot benchmark and high-impact decisions; sample answers rather than promise full automation. |
| Labelled retrieval/answer benchmark | Measures whether expected passages are retrieved and whether answers meet an agreed rubric on representative questions. | Needs maintained questions, expected evidence, scoring rules and periodic refresh as the KB changes. | Highest-value next step before choosing another model or retrieval technology. |

## Suggested evaluation before adding a second scorer

1. Select representative, approved business questions with owners and expected source files/passages. Cover exact codes, paraphrases, multiple sheets, repeated/variable JSON, ambiguous periods, stale sources, incomplete extraction and no-evidence cases.
2. Have reviewers label retrieval success separately from answer correctness and citation support. Record disagreements and the evidence used to resolve them.
3. Run the current judge and a candidate independent judge in **shadow mode** on the same completed examples. Do not let either scorer change or block live answers.
4. Compare both judges with human labels, including false approvals, useful flags, disagreement rate, cost and added response time. Report sample size and scoring rubric.
5. Add a second scorer only if it improves human agreement or catches material errors the first judge misses enough to justify the extra cost and data-sharing approval. Define what happens when the judges disagree.

For retrieval, report labelled measures such as expected-source recall at K and precision at K. For answers, use a reviewer rubric for correctness, completeness and citation support. Report each measure with its sample size and test date; do not claim a global accuracy figure from the existing heuristic metrics or synthetic tests.

## Org-pilot operating rule

Treat the current judge score as a **review prompt**, not an automated accept/reject decision. Users still inspect the cited source. For regulatory, financial or operational decisions, the designated business owner remains responsible for confirming the source and answer. A second LLM score would be another estimate—not a substitute for that control.
