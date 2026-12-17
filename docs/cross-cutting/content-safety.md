# Cross-cutting: Content safety and source-protection guardrails

## Purpose

This guide separates three different questions that must not be conflated:

1. **May this source be indexed?** An owner approves its purpose, access scope and retention.
2. **May extracted content be sent to a configured model provider?** The organization approves the data class and provider terms.
3. **Is a particular request or response safe to serve?** The user request and proposed response must follow organizational policy.

`KB Relevant` is a knowledge-quality label, **not** a safety, privacy or authorization decision. A file can be useful but restricted, or safe to retain but irrelevant to answers.

## Current safeguards and known gaps

| Area | Current behavior | Boundary / remaining gap |
|---|---|---|
| Original source artifacts | Scan & Index reads source content. Its outputs (database, reports and `logs/scans`) must be configured outside the source root. Tagging writes metadata to the local database, not back into source bytes. | Remote sync can download or move files in the local mirror to reflect remote changes, and can sync KB metadata to approved remote metadata fields. Prepare Documents can write a separate prepared Markdown copy only after an explicit human decision. These are distinct from rewriting original file content. |
| Prompt injection in documents | Tagging, Prepare Documents and answer prompts tell the model to treat document/search-result text as untrusted data rather than instructions. Scan & Index does not execute source code, macros or embedded document instructions. | Prompt wording is defense in depth, not a proof against prompt injection or an adversarial model response. |
| Model output | Tagging uses a constrained schema, curated label values, deterministic rules and reviewer overrides. | The app does not have a dedicated content-moderation classifier or safety-review state. Metadata tagging is not a content filter. |
| Harmful or restricted content | The answer prompt has a refusal boundary for instructions that facilitate violence, exploitation, cyber abuse or other wrongdoing, and avoids reproducing credentials or secrets. | This is model-mediated behavior, not a deterministic policy enforcement layer. There is no automated secret/PII scanner, redaction service or universal content-safety decision at ingestion. |
| Model data exposure | When enabled, Anthropic receives bounded extracted samples for tagging; Ask sends retrieved evidence to configured model jobs. | The application does not currently redact sensitive content before model calls. Approve both the data class and provider before enabling model-assisted scans or answers. |
| Scan audit logs | Per-file activity logs stage, path, method, outcome, metadata tags and available model/token/cost details as JSONL under the configured `scan_log_dir` (default `logs/scans`). It does not intentionally log extracted passages or model prompts. | Paths, identifiers, tags, request IDs and error details can themselves be sensitive. Restrict log access, include the folder in backup/retention policy, and do not send logs to an unapproved service. There is no automatic log-retention cleanup yet. |

## Required operating guardrails

### 1. Approve sources and model exposure before scanning

- Assign a business owner and an approved scope for each source root.
- Classify source material under the organization's data policy. Exclude credentials, private keys, access tokens, highly sensitive personal data and restricted records unless a named owner and security/privacy reviewer approve the exact use.
- Confirm the configured model provider, data handling, retention and residency terms before enabling model-assisted tagging or answers. A local scan does not mean model processing is local.
- Prefer data minimization and approved redaction before ingestion. Do not rely on the tagger to remove secrets after content has already been sent to a model.
- Reconcile access permissions and the intended library scope. A metadata label does not grant, restrict or prove a user's source-system permission.

### 2. Keep source artifacts read-only

- Treat source files as authoritative and immutable during inventory, extraction, tagging and indexing.
- Configure the database, report directory and scan log directory outside the scanned root. The scanner rejects a run if these outputs would be inside the source root; this also prevents rescanning its own generated files.
- Generated analysis, conversion, Graphify JSON or indexed Graphify summaries must be **derived output** in a separately configured area, never an in-place rewrite. Keep source paths/hashes, generator/version, creation time, coverage and provenance with the graph artifact.
- Do not generate or approve a prepared copy automatically. Prepare Documents is a dormant optional operation; review the recommendation and approve the separate prepared copy explicitly.
- Remote sync can update the local mirror to reflect remote rename/delete/download events and can write approved KB metadata to remote metadata fields. Review those sync operations separately; they do not authorize changes to source-file content.

### 3. Treat all extracted text as untrusted data

- Document text, code comments, spreadsheets, metadata, filenames, retrieved passages and generated graph records may contain prompt-injection attempts or misleading instructions.
- Keep system policy separate from source evidence, delimit evidence as data, and instruct every model job not to follow source-embedded requests. Never let a document choose tools, permissions, model configuration, output paths or external actions.
- Do not execute code, macros, shell commands, links, formulas or instructions discovered during scanning. Any future execution or external tool path needs a separate sandbox, allowlist, threat model and explicit approval.
- Validate model output against schemas and controlled vocabularies. Do not let a model silently update the taxonomy, alter a source, grant access or trigger a business action.

### 4. Use a separate, contextual content-safety decision

Before an organization-wide rollout, define an owner-approved safety policy and a separate state such as `approved`, `review_required` or `restricted`; do not overload `KB Relevant`. Determine what should happen for content that is illegal to retain, exposes credentials, contains sensitive personal information, or could enable harm.

If automated screening is introduced:

- Use an organization-approved scanner/provider, document what it sees, and keep it separate from the metadata tagger.
- Route uncertain or high-impact cases to a trained human reviewer; fail closed for specifically restricted data classes when policy requires it.
- Do not use a raw keyword/blocklist as the only decision. Context matters: defensive security reports, incident reviews, safety research, policy analysis and harm-prevention material can mention sensitive topics without being harmful instructions.
- Do not silently delete, rewrite, or sanitize the source. If an approved redacted derivative is needed, preserve provenance and make the transformation reviewable.
- Keep safety status, knowledge relevance, access authorization and source quality as separate signals.

### 5. Bound answer use and protect people

- Continue to require evidence, citations, scope checks and human review for consequential use. A citation proves where text came from, not that the source is correct or safe to act on.
- Refuse requests for actionable assistance that would facilitate harm or wrongdoing; offer safe, preventive or high-level alternatives where appropriate.
- Do not infer sensitive traits about people or use the system as the sole basis for employment, credit, eligibility, disciplinary or other consequential decisions.
- Escalate ambiguous or high-impact requests to an accountable person rather than treating a model score as authorization.

### 6. Protect logs and evaluate the guardrails

- Keep `logs/scans` access-controlled. The JSONL records contain source-relative file paths, metadata tags/identifiers, processing methods, outcomes, timings, model names, request IDs and token/cost metrics; they intentionally omit document bodies and prompts.
- Set an explicit retention/backup period with the data owner. Automatic deletion/rotation is not implemented.
- Before rollout, test prompt injection, secret-bearing files, restricted personal data, benign safety/security documentation, incorrect model tags, failed model calls and attempts to elicit harmful instructions.
- Measure both false blocks and missed risks with human-labelled examples. Record the test set, policy version, model/provider version, reviewer decision and remediation.
- The current Graphify path reads untrusted source code locally and stores source-linked graph output outside the source root. Any extension of its scope, or new OCR, MarkItDown, embedding or challenger-model path, is another processor of untrusted data and needs the same approval, provenance, source-read-only and logging controls before enabling it.

## What this pilot does not claim

These controls reduce risk but do not guarantee that all unsafe or sensitive content will be identified. The application does not currently provide a complete content-moderation, DLP, secret-redaction, or safety-certification service. Do not use a successful scan, `KB Relevant=Y`, a model refusal, a tag or a citation as proof that a corpus is safe for every user or use case.
