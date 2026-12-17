"""Metadata quality checks. Every file gets a list of flags so wrong or weak tagging is visible
(Register 'Checks' column, Scan page summary) instead of silently feeding the KB."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .config import SETTINGS, resolve

FLAG_HELP = {
    "llm_error": "Claude tagging failed; rule tags were used",
    "rules_only": "Tagged by rules only (no Claude call)",
    "low_confidence": "Tagger confidence below the review threshold",
    "disagree_doc_type": "Code rules and Claude chose different doc types",
    "disagree_domain": "Code rules and Claude chose different primary domains",
    "disagree_origin": "Path-based origin and Claude's origin differ",
    "disagree_relevance": "Rules and Claude disagree on KB relevance",
    "no_project": "KB file without a project",
    "no_identifiers": "Dataset/spec with no exact-match identifiers found",
    "missing_name_identifier": "Identifier in the file name not in the tags",
    "rows_truncated": "Rows or values were capped during extraction; some content is not indexed",
    "chunk_cap": "Hit max_chunks_per_file; the end of the file is not indexed",
    "little_text": "Large file with very little extracted text (scanned PDF? needs OCR)",
    "mostly_duplicate": "Most of this file's content duplicates other KB files",
    "extract_error": "Extraction failed",
    "decode_replacement": "Extracted text contains replacement characters; check for encoding or source corruption",
}

FLAG_REMEDIATION = {
    "llm_error": ("Metadata tagging did not complete successfully.", "Review the rule-based tags and source title/heading context; retry tagging after checking service configuration."),
    "low_confidence": ("The extracted text did not support confident metadata tags.", "Clarify the document title, purpose, owner, report/system identifiers, and section headings in the source or a reviewed Markdown copy."),
    "disagree_doc_type": ("Rule-based and model-based document type classifications differ.", "Review the file's purpose and label it with one clear document type."),
    "disagree_domain": ("Rule-based and model-based domain classifications differ.", "Clarify the business subject and separate unrelated topics into distinct sections or files."),
    "disagree_origin": ("The path-based and content-based source classifications differ.", "Identify whether the document is authoritative, internally authored, or generated, and record its source."),
    "disagree_relevance": ("Rules and content analysis disagree about KB relevance.", "Review whether this file is an authoritative source for answers; mark generated outputs and obsolete copies explicitly."),
    "no_project": ("No project or subject grouping was identified.", "Add the owning project, report, system, or business area to the file metadata or opening section."),
    "no_identifiers": ("A data/specification file has no exact-match identifiers.", "Add stable report codes, table names, field names, rule IDs, or system identifiers where they exist in the source."),
    "missing_name_identifier": ("A code in the filename was not found in the extracted tags.", "Check that the code appears clearly in the document body and correct the filename or metadata if needed."),
    "rows_truncated": ("Extraction reached a configured row, value, page, or text limit.", "Split the source into logical files or raise the relevant configured limit; rescan and verify the omitted tail is indexed."),
    "chunk_cap": ("The per-file chunk cap was reached; later content may be absent.", "Split the document by report/topic or adjust max_chunks_per_file; then rescan and verify tail retrieval."),
    "little_text": ("A large PDF yielded very little searchable text.", "Check whether it is scanned, encrypted, or image-only. OCR it, review the OCR output against the original, then save searchable PDF or Markdown."),
    "mostly_duplicate": ("Most extracted content duplicates another file.", "Keep one current canonical source and identify the duplicate or superseded copies."),
    "extract_error": ("The configured extractor could not read this file.", "Check that the file is complete, unencrypted, and matches its extension; export a valid text-based file or reviewed Markdown and rescan."),
    "decode_replacement": ("Some source bytes could not be decoded cleanly.", "Save the source as UTF-8 or export a clean text/Markdown copy; verify identifiers, formulas, and non-English text after conversion."),
}

SKIP_REMEDIATION = {
    "too_large": ("The file exceeds scan.max_file_mb and was not read.", "Split it into smaller logical documents, or deliberately raise scan.max_file_mb after checking available time and disk space."),
    "no_text": ("No searchable text was extracted.", "Check for scanned/image-only pages, encryption, or an empty file. Apply OCR or export a reviewed text/Markdown copy, then verify it against the original."),
    "unsupported_type": ("No extractor is registered for this file type.", "Convert it to a supported text-based format or a clearly structured Markdown copy; preserve source references and tables."),
    "binary_media": ("This is a media/image file, not a document-text input.", "If it contains required knowledge, run reviewed OCR/transcription and store the result with a link to the original."),
    "zero_byte": ("The file is empty.", "Restore or regenerate the source file before rescanning."),
}


def _issue(code: str, message: str, action: str, priority: str = "Review") -> dict:
    return {"code": code, "message": message, "action": action, "priority": priority}


def _code_span(value) -> str:
    return "`" + str(value or "").replace("`", "\\`").replace("\n", " ") + "`"


def cleanup_findings(f: dict, flags: list[str]) -> list[dict]:
    findings = []
    status = f.get("status")
    skip_reason = f.get("skip_reason")
    if status == "Error" or "extract_error" in flags:
        message, action = FLAG_REMEDIATION["extract_error"]
        details = (f.get("error") or "").strip()
        if details:
            message += f" Parser detail: {details[:500]}"
        findings.append(_issue("extract_error", message, action, "Blocked"))
    elif status == "Skipped":
        message, action = SKIP_REMEDIATION.get(
            skip_reason, (f"File skipped during scanning ({skip_reason or 'unspecified reason'}).",
                          "Review the scan reason and provide a supported, valid source file.")
        )
        findings.append(_issue(skip_reason or "skipped", message, action, "Blocked"))

    for flag in flags:
        if flag in ("rules_only", "extract_error") or flag == skip_reason:
            continue
        message, action = FLAG_REMEDIATION.get(
            flag, (f"Unclassified quality flag: {flag}.", "Inspect the source file and its extracted sections, then confirm the metadata and answerability.")
        )
        priority = "Partial" if flag in {"rows_truncated", "chunk_cap", "little_text"} else "Review"
        findings.append(_issue(flag, message, action, priority))

    if f.get("kb_relevant") == "Review" and not findings:
        findings.append(_issue(
            "relevance_review", "The file remains marked for human relevance review.",
            "Confirm whether this source should be used for grounded answers and update its relevance decision.",
        ))

    if (f.get("ext") or "").lower() in {".docx", ".txt", ".log"} \
            and (f.get("text_chars") or 0) > 15_000 and (f.get("n_sections") or 0) <= 1:
        findings.append(_issue(
            "structure_review", "Long prose has little detectable heading structure.",
            "Consider a reviewed Markdown copy with a descriptive title, purpose, owner/version, stable identifiers, and clear topic headings. Preserve source facts and mark uncertainty; do not infer missing rules.",
        ))
    return findings


def write_cleanup_report(conn) -> Path:
    """Create a bounded, deterministic Markdown report for files that need remediation or review."""
    rows = conn.execute(
        "SELECT id, path, name, ext, size, status, skip_reason, extractor, text_chars, n_sections, n_chunks, "
        "quality_flags, error, kb_relevant, confidence, reason, summary "
        "FROM files WHERE deleted=0 ORDER BY path"
    ).fetchall()
    assessed = []
    for row in rows:
        f = dict(row)
        try:
            flags = json.loads(f.get("quality_flags") or "[]")
            if not isinstance(flags, list):
                flags = ["invalid_quality_flags"]
        except json.JSONDecodeError:
            flags = ["invalid_quality_flags"]
        findings = cleanup_findings(f, flags)
        if findings:
            assessed.append((f, flags, findings))

    out_dir = resolve(SETTINGS["reports_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    path = out_dir / f"cleanup_assessment_{stamp}.md"
    blocked = sum(any(item["priority"] == "Blocked" for item in findings) for _, _, findings in assessed)
    partial = sum(any(item["priority"] == "Partial" for item in findings) for _, _, findings in assessed)
    lines = [
        "# Scan cleanup and structure assessment",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
        f"- Files requiring action or review: **{len(assessed)}**",
        f"- Blocked or not extracted: **{blocked}**",
        f"- Partially indexed: **{partial}**",
        "",
        "This report uses deterministic scan status, extraction measurements, and quality flags. It is a review aid, not proof that all content was extracted or that metadata is correct.",
        "It does not rewrite files or invent missing content. Verify any OCR or Markdown copy against the original before indexing it.",
        "",
    ]
    if not assessed:
        lines += ["No files currently match the cleanup and review checks.", ""]
    for f, flags, findings in assessed:
        lines += [
            f"## File: {_code_span(f.get('path') or f.get('name'))}",
            "",
            f"- Status: `{f.get('status') or 'unknown'}` · extractor: `{f.get('extractor') or 'none'}` · size: {f.get('size') or 0:,} bytes",
            f"- Extracted: {f.get('text_chars') or 0:,} characters · {f.get('n_sections') or 0} sections · {f.get('n_chunks') or 0} chunks",
            f"- Relevance: `{f.get('kb_relevant') or 'unset'}` · tag confidence: {f.get('confidence') if f.get('confidence') is not None else 'not available'}",
        ]
        if f.get("skip_reason"):
            lines.append(f"- Skip reason: `{f['skip_reason']}`")
        if flags:
            lines.append(f"- Quality flags: {', '.join(f'`{flag}`' for flag in flags)}")
        if f.get("summary"):
            lines.append(f"- Existing extracted summary: {f['summary'].replace(chr(10), ' ')[:500]}")
        if f.get("reason"):
            lines.append(f"- Tagging note: {f['reason'].replace(chr(10), ' ')[:500]}")
        lines.append("")
        for finding in findings:
            lines += [
                f"### {finding['priority']}: {finding['code']}",
                "",
                f"- Finding: {finding['message']}",
                f"- Suggested action: {finding['action']}",
                "",
            ]
    lines += [
        "## Suggested Markdown structure",
        "",
        "Use only sections that match the source. Keep the original as the authority; copy exact rules and values, cite page/sheet/section locations, and label unresolved details instead of guessing.",
        "",
        "```markdown",
        "# Clear document title",
        "",
        "- Purpose:",
        "- Owner / system:",
        "- Version / effective date:",
        "- Report, table, rule, or other stable identifiers:",
        "",
        "## Scope and definitions",
        "",
        "## Source data and inputs",
        "",
        "| Source system | Source table | Source field |",
        "|---|---|---|",
        "| ... | ... | ... |",
        "",
        "## Rules, transformations, or procedures",
        "",
        "## Output, target, or expected result",
        "",
        "## Validation, exceptions, and references",
        "```",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def file_flags(conn, f: dict, rule: dict | None, ai: dict | None, final: dict, name_ids: list[str]) -> list[str]:
    flags = []
    if ai is None and rule is not None:
        flags.append("llm_error" if (f.get("tagger") or "").startswith("rules (llm") else "rules_only")
    if ai is not None and rule is not None:
        if rule["doc_type"] != "Other" and ai["doc_type"] != rule["doc_type"]:
            flags.append("disagree_doc_type")
        if rule["primary_domain"] not in ("None", "") and ai["primary_domain"] != rule["primary_domain"] \
                and rule["primary_domain"] not in ai.get("secondary_domains", []):
            flags.append("disagree_domain")
        if ai["origin"] != rule["origin"]:
            flags.append("disagree_origin")
        if ai["kb_relevant"] != rule["kb_relevant"]:
            flags.append("disagree_relevance")
    if float(final.get("confidence") or 0) < SETTINGS["tagging"]["review_threshold"]:
        flags.append("low_confidence")
    if final.get("kb_relevant") == "Y":
        if not final.get("project"):
            flags.append("no_project")
        if final.get("doc_type") in ("Dataset", "Functional Spec", "Validation Rules", "Taxonomy", "Data Mapping") and not final.get("identifiers"):
            flags.append("no_identifiers")
        missing = [i for i in name_ids if i not in final.get("identifiers", [])]
        if missing:
            flags.append("missing_name_identifier")
    outline_note = conn.execute(
        "SELECT COUNT(*) FROM chunks WHERE file_id=? AND (text LIKE '%only the first%' OR text LIKE '%are truncated%')",
        (f["id"],)).fetchone()[0]
    if outline_note:
        flags.append("rows_truncated")
    if (f.get("n_chunks") or 0) >= SETTINGS["extract"]["max_chunks_per_file"]:
        flags.append("chunk_cap")
    if (f.get("size") or 0) > 150_000 and f.get("ext") == ".pdf" and (f.get("text_chars") or 0) < 2000:
        flags.append("little_text")
    replacements = conn.execute(
        "SELECT COALESCE(SUM(length(text)-length(replace(text, char(65533), ''))), 0) FROM chunks WHERE file_id=?",
        (f["id"],),
    ).fetchone()[0]
    if replacements:
        flags.append("decode_replacement")
    return flags


def post_index_flags(conn) -> None:
    """Flags that need the index (duplicate share)."""
    for r in conn.execute("SELECT id, quality_flags, n_chunks, n_dup_chunks FROM files WHERE kb_relevant='Y' AND n_chunks>0").fetchall():
        flags = [x for x in json.loads(r["quality_flags"] or "[]") if x != "mostly_duplicate"]
        if r["n_dup_chunks"] and r["n_dup_chunks"] / r["n_chunks"] > 0.8:
            flags.append("mostly_duplicate")
        conn.execute("UPDATE files SET quality_flags=? WHERE id=?", (json.dumps(flags), r["id"]))
    for r in conn.execute("SELECT id FROM files WHERE status='Error'").fetchall():
        conn.execute("UPDATE files SET quality_flags=? WHERE id=?", (json.dumps(["extract_error"]), r["id"]))
    conn.commit()


def summary(conn) -> list[dict]:
    counts: dict[str, int] = {}
    for (q,) in conn.execute("SELECT quality_flags FROM files WHERE deleted=0 AND quality_flags IS NOT NULL"):
        for fl in json.loads(q):
            counts[fl] = counts.get(fl, 0) + 1
    return [{"flag": k, "count": v, "help": FLAG_HELP.get(k, "")} for k, v in sorted(counts.items(), key=lambda x: -x[1])]
