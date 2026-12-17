# Add-on: Prepare Documents (formerly PRESCAN) — optional document preparation

## Status in this build

Prepare Documents is implemented in `kb/prescan.py` but is **not an automatic first step** and has **no current UI entry point**. Its former UI tab was removed. It should not be confused with Scan & Index or the Scan page's deterministic cleanup report.

Prepare Documents is a dormant, optional human-led add-on, not a numbered lifecycle stage. For the current Org pilot, normal operation starts with source reconciliation/inventory and then Scan & Index.

## What it does when invoked

1. Select an inventoried source file. The estimate endpoint accepts up to 50 files per request; analysis runs per file.
2. Confirm the source still matches its inventory hash, then extract it using the ordinary format extractor.
3. Build a text representation that retains extracted section headings, sheet/page/slide locators and table rows. Analyze extracted text in batches of at most 16,000 characters.
4. Ask the configured `prescanner` model for conservative recommendations about title, folder, summary, headings, structure and answerability. Multiple segment recommendations are summarized.
5. Write a Markdown **prepared copy** under `data/prepared_kb/`. It reformats extracted content; it is not intended to substantively rewrite the source.
6. Require a human decision. Rejection leaves the source in place. Approval adds the prepared copy as an indexed file, copies the source tags and identifiers, records a `prepared_from` relationship, and preserves the original.

## LLM use and content boundary

The current configured model is Claude Sonnet 5.5 (`prescanner`). It receives extracted content, not merely file metadata. A large document can require multiple 16,000-character analysis calls and a synthesis call. The stored coverage statement means complete **for extracted text**, not complete for every byte or every visual element in the source.

If extraction is unsupported or yields no readable text, Pre-scan cannot recommend a useful structure. It does not perform OCR, validate business truth, create approved taxonomy values, or decide that a recommendation is authoritative.

## Decision and alternatives

| Choice | Reason | Alternative that may be better |
|---|---|---|
| Human-reviewed recommendations and a separate prepared copy | Keeps originals authoritative and prevents an LLM from silently changing source content. | A governed bulk-conversion pipeline can help where owners approve a repeatable transformation and can validate every output. |
| Reuse the normal extractor and preserve locators | Keeps preparation aligned with what the index can actually read and cite. | OCR or specialist parsers are needed for scanned PDFs, diagrams or unsupported formats; they are not included here. |
| Keep this operation out of the default scan | Avoids unexpected model cost and changes to indexed content. | Reintroduce a UI only after business owners define eligibility, approval and rollback controls. |

**Pilot recommendation:** do not rely on Prepare Documents for coverage. First validate source scope, extraction limits, tags and representative retrieval. Consider this function only for specific documents whose structure is demonstrably blocking answerability.
