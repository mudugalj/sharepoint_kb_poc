"""Turn Sections into a stored hierarchy: file -> section nodes (with parent links) -> chunks."""
from __future__ import annotations

import hashlib
import json
import re

from .config import SETTINGS
from .extract import Section

EX = SETTINGS["extract"]


def norm_hash(text: str) -> str:
    t = re.sub(r"\W+", " ", text.lower()).strip()
    return hashlib.sha1(t.encode("utf-8")).hexdigest()


def row_text(header: list[str], row: list[str]) -> str:
    return " | ".join(f"{h}={v}" for h, v in zip(header, row) if v)


def table_fingerprint(sec: Section) -> str:
    h = hashlib.sha1()
    h.update("|".join(x.lower() for x in sec.header or []).encode())
    h.update(str(sec.total_rows).encode())
    for r in sec.rows:
        h.update("|".join(r).lower().encode())
    return h.hexdigest()


def _split_long(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.;:!?])\s+", text):
        if len(cur) + len(sent) + 1 > size and cur:
            parts.append(cur)
            cur = ""
        while len(sent) > size:
            parts.append(sent[:size])
            sent = sent[size:]
        cur = f"{cur} {sent}".strip()
    if cur:
        parts.append(cur)
    return parts


def chunk_section(sec: Section) -> list[tuple[str, str]]:
    """Returns [(locator, text)]."""
    size, overlap = EX["chunk_chars"], EX["chunk_overlap_chars"]
    out: list[tuple[str, str]] = []
    if sec.kind == "table":
        if sec.note:
            out.append((f"{sec.locator} (profile)", "Table profile: " + sec.note))
        n = EX["table_rows_per_chunk"]
        for i in range(0, len(sec.rows), n):
            block = sec.rows[i:i + n]
            text = "\n".join(row_text(sec.header, r)[:1500] for r in block)
            if text.strip():
                out.append((f"{sec.locator} rows {i + 1}-{i + len(block)}", text))
        return out
    if sec.note:
        out.append((f"{sec.locator} (extraction note)", "Extraction note: " + sec.note))
    paras: list[str] = []
    for p in sec.paras:
        paras += _split_long(p, size)
    cur: list[str] = []
    cur_len = 0
    for p in paras:
        if cur and cur_len + len(p) > size:
            out.append((sec.locator, "\n".join(cur)))
            # overlap: carry trailing paragraphs up to `overlap` chars
            keep, kept = [], 0
            for q in reversed(cur):
                if kept + len(q) > overlap:
                    break
                keep.insert(0, q)
                kept += len(q)
            cur, cur_len = keep, kept
        cur.append(p)
        cur_len += len(p)
    if cur:
        out.append((sec.locator, "\n".join(cur)))
    return out


def store_sections(conn, file_id: int, sections: list[Section]) -> dict:
    conn.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id=?)", (file_id,))
    conn.execute("DELETE FROM chunks WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM sections WHERE file_id=?", (file_id,))
    node_ids: dict[tuple, int] = {}
    ordinal = 0
    n_chunks, text_chars = 0, 0
    max_chunks = EX["max_chunks_per_file"]
    outline = []
    for sec in sections:
        trail = tuple(t for t in sec.trail if t) or ("(untitled)",)
        # create heading nodes for every prefix so the tree is complete
        parent = None
        for depth in range(1, len(trail) + 1):
            key = trail[:depth]
            if key in node_ids:
                parent = node_ids[key]
                continue
            is_leaf = depth == len(trail)
            ordinal += 1
            cur = conn.execute(
                "INSERT INTO sections(file_id,parent_id,level,ordinal,title,heading_path,locator,kind,n_rows,fingerprint)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (file_id, parent, depth - 1, ordinal, key[-1], " > ".join(key),
                 sec.locator if is_leaf else "", sec.kind if is_leaf else "heading",
                 sec.total_rows if is_leaf and sec.kind == "table" else None,
                 table_fingerprint(sec) if is_leaf and sec.kind == "table" else None))
            node_ids[key] = cur.lastrowid
            parent = cur.lastrowid
            if len(outline) < 120:
                outline.append({"path": " > ".join(key), "kind": sec.kind if is_leaf else "heading",
                                "rows": sec.total_rows if is_leaf and sec.kind == "table" else None})
        sid = node_ids[trail]
        heading = " > ".join(trail)
        for ci, (loc, text) in enumerate(chunk_section(sec)):
            if n_chunks >= max_chunks:
                break
            text_chars += len(text)
            conn.execute("INSERT INTO chunks(file_id,section_id,ordinal,locator,heading_path,text,text_hash) VALUES (?,?,?,?,?,?,?)",
                         (file_id, sid, ci, loc, heading, text, norm_hash(text)))
            n_chunks += 1
    conn.execute("UPDATE files SET n_sections=?, n_chunks=?, text_chars=?, outline=? WHERE id=?",
                 (len(node_ids), n_chunks, text_chars, json.dumps(outline), file_id))
    return {"sections": len(node_ids), "chunks": n_chunks, "chars": text_chars}
