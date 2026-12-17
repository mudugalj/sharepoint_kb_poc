"""Index build: FTS5 over chunks (Y and Review files) with chunk-level and table-level dedupe,
plus a file-level FTS over name, path, summary and tags. Also links related files."""
from __future__ import annotations

import re
from collections import defaultdict

CAMEL = re.compile(r"[A-Za-z0-9]*(?:[a-z][A-Z]|_)[A-Za-z0-9_]*")


def expand_terms(text: str) -> str:
    """Split CamelCase / snake_case codes so 'debt securities' matches DebtSecurities and
    'banks all currencies' matches D2_I_Banks_Amount_AllCurr."""
    out = set()
    for tok in CAMEL.findall(text):
        parts = re.sub(r"([a-z])([A-Z])", r"\1 \2", tok).replace("_", " ")
        if parts.strip() != tok:
            out.add(parts.lower())
        if len(out) > 400:
            break
    return " ".join(sorted(out))

from .chunker import norm_hash
from .config import SETTINGS

ORIGIN_PRIORITY = {"external_authoritative": 0, "internal_authored": 1, "generated_output": 2, "source_code": 3, "superseded": 9}


def file_tags(conn, file_id: int) -> dict[str, list[str]]:
    out = defaultdict(list)
    for r in conn.execute("SELECT tag_type, value FROM file_tags WHERE file_id=? ORDER BY tag_type, value", (file_id,)):
        out[r["tag_type"]].append(r["value"])
    return out


def context_header(f: dict, tags: dict) -> str:
    dom = f.get("primary_domain") or ""
    if tags.get("secondary_domain"):
        dom += " (+ " + ", ".join(tags["secondary_domain"]) + ")"
    return (f"File: {f['name']} | Folder: {f['folder']} | Project: {f.get('project') or ''} | Domain: {dom} | "
            f"Type: {f.get('doc_type') or ''} | Origin: {f.get('origin') or ''} | "
            f"Topics: {', '.join(tags.get('topic', []))} | IDs: {', '.join(tags.get('identifier', []))}")


def build_index(conn, progress=None) -> dict:
    conn.execute("DELETE FROM chunks_fts")
    conn.execute("UPDATE chunks SET indexed=0, dup_of=NULL")
    conn.execute("UPDATE sections SET dup_of_section=NULL")
    conn.execute("DELETE FROM relations WHERE rel IN ('same_content_as')")
    files = [dict(r) for r in conn.execute(
        "SELECT f.* FROM files f WHERE f.deleted=0 AND f.kb_relevant IN ('Y','Review') AND f.n_chunks>0 "
        "AND ((f.prepared_from IS NULL AND NOT EXISTS ("
        "SELECT 1 FROM prescan_recommendations p JOIN files src ON src.id=p.file_id "
        "WHERE p.file_id=f.id AND p.status='approved' AND p.source_hash=f.content_hash AND src.deleted=0)) "
        "OR (f.prepared_from IS NOT NULL AND EXISTS ("
        "SELECT 1 FROM prescan_recommendations p JOIN files src ON src.id=p.file_id "
        "WHERE p.prepared_file_id=f.id AND p.status='approved' AND p.source_hash=src.content_hash AND src.deleted=0)))")]
    files.sort(key=lambda f: (f["kb_relevant"] != "Y", ORIGIN_PRIORITY.get(f["origin"], 5), f["id"]))
    seen_hash: dict[str, int] = {}
    seen_rows: set[str] = set()
    dup_rows = 0
    seen_fp: dict[str, tuple[int, int]] = {}
    indexed = dup_chunks = dup_tables = 0
    for n, f in enumerate(files):
        ctx = context_header(f, file_tags(conn, f["id"]))
        dup_sections = {}
        for s in conn.execute("SELECT id, fingerprint FROM sections WHERE file_id=? AND fingerprint IS NOT NULL", (f["id"],)):
            fp = s["fingerprint"]
            if fp in seen_fp and seen_fp[fp][1] != f["id"]:
                dup_sections[s["id"]] = seen_fp[fp][0]
                conn.execute("UPDATE sections SET dup_of_section=? WHERE id=?", (seen_fp[fp][0], s["id"]))
                conn.execute("INSERT OR IGNORE INTO relations(src,dst,rel,detail) VALUES (?,?,?,?)",
                             (f["id"], seen_fp[fp][1], "same_content_as", "same table in another file"))
                dup_tables += 1
            else:
                seen_fp.setdefault(fp, (s["id"], f["id"]))
        n_dup = 0
        batch = []
        table_secs = {r[0] for r in conn.execute("SELECT id FROM sections WHERE file_id=? AND kind='table'", (f["id"],))}
        for c in conn.execute("SELECT id, section_id, locator, heading_path, text, text_hash FROM chunks WHERE file_id=? ORDER BY id", (f["id"],)).fetchall():
            c = dict(c)
            if c["section_id"] in table_secs and not c["locator"].endswith("(profile)"):
                # row-level dedupe: a table row already indexed anywhere in the KB is not indexed again
                kept = []
                for line in c["text"].split("\n"):
                    h = norm_hash(line)
                    if h in seen_rows:
                        dup_rows += 1
                    else:
                        seen_rows.add(h)
                        kept.append(line)
                if not kept:
                    conn.execute("UPDATE chunks SET dup_of=-2 WHERE id=?", (c["id"],))
                    n_dup += 1
                    continue
                if len(kept) < c["text"].count("\n") + 1:
                    c["text"] = "\n".join(kept)
                    c["text_hash"] = norm_hash(c["text"])
                    conn.execute("UPDATE chunks SET text=?, text_hash=? WHERE id=?", (c["text"], c["text_hash"], c["id"]))
            if c["section_id"] in dup_sections:
                conn.execute("UPDATE chunks SET dup_of=-1 WHERE id=?", (c["id"],))
                n_dup += 1
                continue
            first = seen_hash.get(c["text_hash"])
            if first is not None:
                conn.execute("UPDATE chunks SET dup_of=? WHERE id=?", (first, c["id"]))
                n_dup += 1
                continue
            seen_hash[c["text_hash"]] = c["id"]
            batch.append((c["id"], c["text"], c["heading_path"], ctx, expand_terms(c["text"])))
        conn.executemany("INSERT INTO chunks_fts(rowid, text, heading, context, expand) VALUES (?,?,?,?,?)", batch)
        if batch:
            conn.execute(f"UPDATE chunks SET indexed=1 WHERE id IN ({','.join(str(b[0]) for b in batch)})")
        indexed += len(batch)
        dup_chunks += n_dup
        conn.execute("UPDATE files SET n_dup_chunks=?, status='Indexed' WHERE id=?", (n_dup, f["id"]))
        if progress and n % 10 == 0:
            progress(f"Indexing {n + 1}/{len(files)}: {f['path']}")
    rebuild_file_fts(conn)
    link_related(conn)
    conn.commit()
    return {"files_indexed": len(files), "chunks_indexed": indexed, "duplicate_chunks_removed": dup_chunks,
            "duplicate_tables_removed": dup_tables, "duplicate_rows_removed": dup_rows}


def rebuild_file_fts(conn) -> None:
    conn.execute("DELETE FROM files_fts")
    for f in conn.execute("SELECT id, name, path, summary FROM files WHERE deleted=0").fetchall():
        tags = " ".join(f"{t}:{v}" if t != "identifier" else v for t, vs in file_tags(conn, f["id"]).items() for v in vs)
        conn.execute("INSERT INTO files_fts(rowid,name,path,summary,tags) VALUES (?,?,?,?,?)",
                     (f["id"], f["name"].replace("_", " ") + " " + f["name"], f["path"], f["summary"] or "", tags))


def link_related(conn) -> int:
    """Link KB files that focus on the same report code (e.g. spec <-> populated values <-> lineage)."""
    conn.execute("DELETE FROM relations WHERE rel='about_same_identifier'")
    maxr = SETTINGS["identifiers"]["related_max_reports"]
    focus = defaultdict(set)
    for r in conn.execute(
            "SELECT fi.file_id, fi.identifier, fi.in_name FROM file_identifiers fi JOIN files f ON f.id=fi.file_id "
            "WHERE fi.id_type='report' AND f.kb_relevant='Y' AND f.deleted=0"):
        focus[r["file_id"]].add((r["identifier"], r["in_name"]))
    by_id = defaultdict(set)
    for fid, items in focus.items():
        named = {i for i, n in items if n}                # identifier in the file name
        chosen = named or ({i for i, _ in items} if len(items) <= maxr else set())
        for i in chosen:
            by_id[i].add(fid)
    n = 0
    for ident, fids in by_id.items():
        if len(fids) < 2 or len(fids) > 12:
            continue
        for a in fids:
            for b in fids:
                if a < b:
                    conn.execute("INSERT OR IGNORE INTO relations(src,dst,rel,detail) VALUES (?,?,?,?)", (a, b, "about_same_identifier", ident))
                    n += 1
    return n
