# 3. Answer with Citations (formerly RENDER) — stream an answer with citations

## What happens after approval

Answer with Citations begins after the user approves a plan. It retrieves evidence using the approved searches and candidate files. The current defaults allow up to 20 answer passages and at most 4 passages per file. If structured SQL was selected, the bounded query result is added alongside retrieved passages.

With model access, Claude Sonnet 5.5 (`answerer`) receives the approved question, answer outline and retrieved evidence, then streams text over server-sent events. The answer instructions require evidence-grounded factual statements, concise prose, citations, and explicit gaps rather than guesses. Provider citations are mapped back to source file, heading and page/sheet/row/code locator. The final response includes numbered citations, cited source excerpts and any retrieved-but-not-cited passages.

The visible text may stream before the final citation/source mapping is assembled. Users should inspect the completed citations, not treat streaming text as a finished answer. Trace entries show application activity—identifier checks, searches, retrieval and answer status—not a complete model-thought transcript.

## LLM use and fallback

The `answerer` uses the configured Claude Sonnet 5.5 model. It receives retrieved passage text, not the entire library. In the optional SQL path, it also receives the query result and SQL explanation/assumptions; the SQL writer itself does not receive source rows.

If there is no model key, the app presents the most relevant passages rather than composing an answer. If answer generation fails, it reports the issue and shows the passages where possible. If the response reaches its token limit, it may continue twice; if still incomplete, it is marked incomplete and copy/feedback controls are disabled.

## Why streaming and citations

Streaming reduces perceived wait time, while numbered citations and source excerpts make the evidence inspectable. A citation establishes provenance to an indexed passage; it does not certify that the source is authoritative, current or correct. Review the source and its metadata before acting.

Embeddings, ontology traversal and Graphify are not required to render the current answer. They would affect evidence discovery, not make unsupported claims safe.
