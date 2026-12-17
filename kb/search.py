"""File search, content search, facets, folder tree and file detail."""
from __future__ import annotations

import json
import re
import time

from .config import SETTINGS
from .indexer import file_tags

R = SETTINGS["retrieval"]
STOP = set("""a an and are as at be by can could do does did for from has have how i in into is it its me my of on or our
please show tell that the their them then there these this those to us was we what when where which who whom why will with
you your give list find about any all also should would may must if than so such per via each""".split())


def terms(q: str) -> list[str]:
    out = []
    for t in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_\-\.=/]*", q):
        t = t.strip(".-=/")
        if not t or t.lower() in STOP or (len(t) < 2 and not t.isdigit()):
            continue
        if t.lower() not in [o.lower() for o in out]:
            out.append(t)
    return out


def phrases(q: str) -> list[str]:
    """Adjacent content-word pairs from the question, e.g. 'debt securities', 'xml element'."""
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", q.replace("_", " "))]
    out, prev = [], None
    for w in words:
        if w in STOP:
            continue  # pairs may span one stop word ("cash and balances" -> "cash balances" is not used; see norm)
        if prev:
            out.append(f"{prev} {w}")
        prev = w
    return list(dict.fromkeys(out))


def norm_text(t: str) -> str:
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", t)
    t = re.sub(r"[^A-Za-z0-9]+", " ", t).lower()
    return " " + re.sub(r"\b(?:and|of|the|in|for|to|with|on)\b", " ", t).replace("  ", " ") + " "


def fts_query(q: str, extra: list[str] | None = None) -> str:
    ts = terms(q) + [e for e in (extra or []) if e]
    quoted = []
    for t in ts:
        t = t.replace('"', "")
        if t:
            quoted.append(f'"{t}"')
    return " OR ".join(dict.fromkeys(quoted))


def _filters(filters: dict | None, alias="f") -> tuple[list[str], list]:
    where, params = [], []
    if not filters:
        return where, params
    for key in ("doc_type", "project", "origin", "ext"):
        v = filters.get(key)
        if v:
            where.append(f"{alias}.{key}=?")
            params.append(v)
    if filters.get("relevance"):
        where.append(f"{alias}.kb_relevant=?")
        params.append(filters["relevance"])
    if filters.get("domain"):
        where.append(f"({alias}.primary_domain=? OR EXISTS(SELECT 1 FROM file_tags t WHERE t.file_id={alias}.id "
                     f"AND t.tag_type='secondary_domain' AND t.value=?))")
        params += [filters["domain"], filters["domain"]]
    if filters.get("folder"):
        where.append(f"({alias}.folder=? OR {alias}.folder LIKE ?)")
        params += [filters["folder"], filters["folder"].rstrip("/") + "/%"]
    if filters.get("tag"):
        ttype, _, val = filters["tag"].partition(":")
        where.append(f"EXISTS(SELECT 1 FROM file_tags t WHERE t.file_id={alias}.id AND t.tag_type=? AND t.value=?)")
        params += [ttype, val]
    if filters.get("identifier"):
        where.append(f"EXISTS(SELECT 1 FROM file_identifiers i WHERE i.file_id={alias}.id AND i.identifier=?)")
        params.append(filters["identifier"])
    if filters.get("modified_older_than_days") is not None:
        days = max(0, int(filters["modified_older_than_days"]))
        where.append(f"{alias}.mtime IS NOT NULL AND {alias}.mtime<=?")
        params.append(time.time() - days * 86400)
    if filters.get("modified_within_days") is not None:
        days = max(0, int(filters["modified_within_days"]))
        where.append(f"{alias}.mtime IS NOT NULL AND {alias}.mtime>=?")
        params.append(time.time() - days * 86400)
    if filters.get("indexed_older_than_days") is not None:
        days = max(0, int(filters["indexed_older_than_days"]))
        where.append(f"{alias}.first_seen IS NOT NULL AND {alias}.first_seen<=?")
        params.append(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400)))
    if filters.get("min_size_bytes") is not None:
        where.append(f"{alias}.size>=?")
        params.append(max(0, int(filters["min_size_bytes"])))
    if filters.get("exclude_file_ids"):
        where.append(f"{alias}.id NOT IN ({','.join(str(int(i)) for i in filters['exclude_file_ids'])})")
    if filters.get("file_ids"):
        ids = [int(i) for i in filters["file_ids"]]
        where.append(f"{alias}.id IN ({','.join(map(str, ids))})")
    return where, params


# ------------------------------------------------------------------ content search

def content_search(conn, q: str, filters: dict | None = None, limit: int = 20, offset: int = 0,
                   relevance=("Y",), identifiers: list[str] | None = None, domains: list[str] | None = None,
                   boost_files: set[int] | None = None, extra_terms: list[str] | None = None) -> list[dict]:
    match = fts_query(q, (identifiers or []) + (extra_terms or []))
    if not match:
        return []
    where, params = _filters(filters)
    where.append(f"f.kb_relevant IN ({','.join('?' * len(relevance))})")
    params += list(relevance)
    sql = (
        "SELECT c.id AS chunk_id, c.file_id, c.locator, c.heading_path, c.text, "
        "bm25(chunks_fts, 1.0, 0.6, 0.35, 0.7) AS bm, snippet(chunks_fts, 0, '[[', ']]', ' … ', 30) AS snip, "
        "f.name, f.path, f.folder, f.primary_domain, f.doc_type, f.project, f.origin, f.kb_relevant "
        "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN files f ON f.id = c.file_id "
        "WHERE chunks_fts MATCH ? AND f.deleted=0 " + "".join(f" AND {w}" for w in where) +
        " ORDER BY bm LIMIT ?")
    pool = max((offset + limit) * 6, R["candidates_per_query"])
    try:
        hits = [dict(r) for r in conn.execute(sql, [match] + params + [pool])]
    except Exception:
        return []
    # identifier specificity: rare codes (BU_0001, B1_2) matter far more than common ones (MAS 610)
    n_files = conn.execute("SELECT COUNT(*) FROM files WHERE kb_relevant='Y' AND deleted=0").fetchone()[0] or 1
    weights = {}
    for i in identifiers or []:
        df = conn.execute("SELECT COUNT(*) FROM file_identifiers fi JOIN files f ON f.id=fi.file_id "
                          "WHERE fi.identifier=? AND f.kb_relevant='Y'", (i,)).fetchone()[0]
        weights[i] = max(0.05, 1 - df / n_files)
    seen = {h["chunk_id"] for h in hits}
    for i, w in weights.items():
        if w < 0.6:
            continue
        try:  # dedicated exact-match pass so a rare code is never crowded out by generic words
            for r in conn.execute(sql, [f'"{i}"'] + params + [60]):
                if r["chunk_id"] not in seen:
                    hits.append(dict(r))
                    seen.add(r["chunk_id"])
        except Exception:
            pass
    qterms = [t.lower() for t in terms(q)]
    qphrases = phrases(q)
    ids = identifiers or []
    id_rx = [(re.compile(r"(?<![A-Za-z0-9])" + re.escape(i) + r"(?![A-Za-z0-9])"), weights.get(i, 0.5)) for i in ids]
    wsum = sum(w for _, w in id_rx) or 1
    for h in hits:
        low = h["text"].lower()
        cov = (sum(1 for t in qterms if t[:6] in low) / len(qterms)) if qterms else 0.5
        nt = re.sub(r" +", " ", norm_text(h["text"]))
        ph = (sum(1 for p in qphrases if f" {p} " in nt) / len(qphrases)) if qphrases else 0
        score = -h["bm"] * (0.4 + cov + 1.2 * ph)
        boost = 0.0
        if id_rx:
            found = sum(w for rx, w in id_rx if rx.search(h["text"]) or rx.search(h["name"]))
            boost += 2.5 * R["boost_identifier"] * found / wsum
        if boost_files and h["file_id"] in boost_files:
            boost += R["boost_candidate_file"]
        if domains and h["primary_domain"] in domains:
            boost += R["boost_domain"]
        if h["origin"] == "external_authoritative":
            boost += R["boost_authoritative"]
        h["score"] = round(score * (1 + boost), 4)
        h["coverage"] = round(cov, 2)
    hits.sort(key=lambda h: h["score"], reverse=True)
    # diversity: near-identical rows from sibling files (same sheet in 57 specs) collapse into one hit
    kept, sigs = [], []
    for h in hits:
        ts = set(re.findall(r"[a-z]{3,}", h["text"].lower()))
        if any(len(ts & s) / max(1, len(ts | s)) >= R["near_dup_jaccard"] for s in sigs):
            continue
        kept.append(h)
        sigs.append(ts)
        if len(kept) >= offset + limit:
            break
    return kept[offset: offset + limit]


# ------------------------------------------------------------------ file search

def identifier_weights(conn, ids: list[str]) -> dict[str, float]:
    """1 - share of KB files containing the identifier: rare codes ~1, ubiquitous ones ~0."""
    n_files = conn.execute("SELECT COUNT(*) FROM files WHERE kb_relevant='Y' AND deleted=0").fetchone()[0] or 1
    out = {}
    for i in ids:
        df = conn.execute("SELECT COUNT(*) FROM file_identifiers fi JOIN files f ON f.id=fi.file_id "
                          "WHERE fi.identifier=? AND f.kb_relevant='Y'", (i,)).fetchone()[0]
        out[i] = max(0.05, 1 - df / n_files)
    return out


def file_search(conn, q: str = "", filters: dict | None = None, limit: int = 50, offset: int = 0) -> dict:
    where, params = _filters(filters)
    base_where = " AND ".join(["f.deleted=0"] + where)
    if q.strip():
        match = fts_query(q)
        sql = (f"SELECT f.*, COALESCE(src.mtime,f.mtime) AS source_mtime, "
               f"COALESCE(src.first_seen,f.first_seen) AS source_first_seen, "
               f"bm25(files_fts, 4.0, 1.5, 2.0, 3.0) AS bm FROM files_fts JOIN files f ON f.id=files_fts.rowid "
               "LEFT JOIN files src ON src.id=f.prepared_from "
               f"WHERE files_fts MATCH ? AND {base_where} ORDER BY bm LIMIT ? OFFSET ?")
        try:
            items = [dict(r) for r in conn.execute(sql, [match] + params + [limit, offset])]
            total = conn.execute(f"SELECT COUNT(*) FROM files_fts JOIN files f ON f.id=files_fts.rowid "
                                 "LEFT JOIN files src ON src.id=f.prepared_from "
                                 f"WHERE files_fts MATCH ? AND {base_where}",
                                 [match] + params).fetchone()[0]
        except Exception:
            items, total = [], 0
    else:
        items = [dict(r) for r in conn.execute(f"SELECT f.*, COALESCE(src.mtime,f.mtime) AS source_mtime, "
                                               "COALESCE(src.first_seen,f.first_seen) AS source_first_seen "
                                               f"FROM files f LEFT JOIN files src ON src.id=f.prepared_from "
                                               f"WHERE {base_where} ORDER BY f.path LIMIT ? OFFSET ?",
                                               params + [limit, offset])]
        total = conn.execute(f"SELECT COUNT(*) FROM files f LEFT JOIN files src ON src.id=f.prepared_from "
                             f"WHERE {base_where}", params).fetchone()[0]
    for it in items:
        it["tags"] = file_tags(conn, it["id"])
        it.pop("outline", None)
    return {"total": total, "items": items}


# ------------------------------------------------------------------ facets / tree / detail

def facets(conn, filters: dict | None = None) -> dict:
    where, params = _filters(filters)
    w = " AND ".join(["f.deleted=0"] + where)
    out = {}
    for col in ("kb_relevant", "primary_domain", "doc_type", "project", "origin", "ext", "status"):
        out[col] = [{"value": r[0] or "", "count": r[1]} for r in
                    conn.execute(f"SELECT f.{col}, COUNT(*) FROM files f WHERE {w} GROUP BY 1 ORDER BY 2 DESC", params)]
    for ttype in ("secondary_domain", "topic", "regulation", "system", "identifier"):
        out[ttype] = [{"value": r[0], "count": r[1]} for r in conn.execute(
            f"SELECT t.value, COUNT(*) FROM file_tags t JOIN files f ON f.id=t.file_id WHERE t.tag_type=? AND {w} "
            f"GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 40", [ttype] + params)]
    return out


def folder_tree(conn) -> dict:
    root = {"name": "", "path": "", "children": {}, "files": 0, "kb": 0}
    for r in conn.execute("SELECT folder, kb_relevant FROM files WHERE deleted=0"):
        node = root
        node["files"] += 1
        node["kb"] += r["kb_relevant"] == "Y"
        parts = [p for p in (r["folder"] or "").split("/") if p]
        for i, p in enumerate(parts):
            node = node["children"].setdefault(p, {"name": p, "path": "/".join(parts[: i + 1]), "children": {}, "files": 0, "kb": 0})
            node["files"] += 1
            node["kb"] += r["kb_relevant"] == "Y"

    def conv(n):
        return {**n, "children": [conv(c) for c in sorted(n["children"].values(), key=lambda c: c["name"].lower())]}
    return conv(root)


def file_detail(conn, file_id: int) -> dict | None:
    f = conn.execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
    if not f:
        return None
    f = dict(f)
    if f.get("prepared_from") is not None:
        source = conn.execute("SELECT id,path FROM files WHERE id=?", (f["prepared_from"],)).fetchone()
        f["original_source"] = dict(source) if source else None
    else:
        prepared = conn.execute(
            "SELECT p.prepared_file_id, f.path FROM prescan_recommendations p "
            "JOIN files f ON f.id=p.prepared_file_id "
            "WHERE p.file_id=? AND p.status='approved' AND p.source_hash=? AND f.deleted=0",
            (file_id, f.get("content_hash")),
        ).fetchone()
        f["prepared_copy"] = dict(prepared) if prepared else None
    f["tags"] = file_tags(conn, file_id)
    f["outline"] = json.loads(f["outline"] or "[]")
    f["human_override"] = json.loads(f["human_override"]) if f["human_override"] else {}
    f["identifiers"] = [dict(r) for r in conn.execute(
        "SELECT identifier, id_type, hits FROM file_identifiers WHERE file_id=? ORDER BY hits DESC LIMIT 60", (file_id,))]
    rels = []
    for r in conn.execute(
            "SELECT r.rel, r.detail, r.src, r.dst, a.path AS src_path, b.path AS dst_path FROM relations r "
            "JOIN files a ON a.id=r.src JOIN files b ON b.id=r.dst WHERE r.src=? OR r.dst=? LIMIT 200", (file_id, file_id)):
        r = dict(r)
        other_is_dst = r["src"] == file_id
        rels.append({"rel": r["rel"], "detail": r["detail"], "direction": "out" if other_is_dst else "in",
                     "file_id": r["dst"] if other_is_dst else r["src"], "path": r["dst_path"] if other_is_dst else r["src_path"]})
    f["relations"] = rels
    secs = [dict(r) for r in conn.execute(
        "SELECT id, parent_id, level, title, locator, kind, n_rows, dup_of_section FROM sections WHERE file_id=? ORDER BY ordinal LIMIT 500", (file_id,))]
    f["sections"] = secs
    f["chunk_stats"] = dict(conn.execute(
        "SELECT COUNT(*) AS total, SUM(indexed) AS indexed, SUM(dup_of IS NOT NULL) AS duplicates FROM chunks WHERE file_id=?", (file_id,)).fetchone())
    return f


def chunk_detail(conn, chunk_id: int) -> dict | None:
    c = conn.execute("SELECT c.*, f.path, f.name FROM chunks c JOIN files f ON f.id=c.file_id WHERE c.id=?", (chunk_id,)).fetchone()
    if not c:
        return None
    c = dict(c)
    near = conn.execute("SELECT id, locator, text FROM chunks WHERE file_id=? AND section_id=? AND ordinal BETWEEN ? AND ? ORDER BY ordinal",
                        (c["file_id"], c["section_id"], c["ordinal"] - 1, c["ordinal"] + 1)).fetchall()
    c["neighbours"] = [dict(n) for n in near]
    return c


def catalog(conn) -> str:
    """Compact KB metadata catalog for the planner prompt."""
    q = lambda sql: ", ".join(f"{r[0]} ({r[1]})" for r in conn.execute(sql) if r[0])
    return (
        "Domains (KB files): " + q("SELECT primary_domain, COUNT(*) FROM files WHERE kb_relevant='Y' AND deleted=0 GROUP BY 1 ORDER BY 2 DESC") + "\n"
        "Projects: " + q("SELECT project, COUNT(*) FROM files WHERE kb_relevant='Y' AND deleted=0 GROUP BY 1 ORDER BY 2 DESC") + "\n"
        "Doc types: " + q("SELECT doc_type, COUNT(*) FROM files WHERE kb_relevant='Y' AND deleted=0 GROUP BY 1 ORDER BY 2 DESC") + "\n"
        "Origins: " + q("SELECT origin, COUNT(*) FROM files WHERE kb_relevant='Y' AND deleted=0 GROUP BY 1 ORDER BY 2 DESC") + "\n"
        "Top topics: " + q("SELECT value, COUNT(*) FROM file_tags t JOIN files f ON f.id=t.file_id WHERE t.tag_type='topic' AND f.kb_relevant='Y' GROUP BY 1 ORDER BY 2 DESC LIMIT 30") + "\n"
        "Known identifier codes (sample): " + ", ".join(r[0] for r in conn.execute("SELECT identifier FROM identifier_lexicon ORDER BY identifier LIMIT 80"))
    )
