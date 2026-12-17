"""Local Graphify extraction and question-to-evidence lineage graphs."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import defaultdict
from importlib.metadata import version
from pathlib import Path

from .chunker import chunk_section, norm_hash
from .code_graph import LANGUAGES, MAX_SOURCE_BYTES
from .config import SETTINGS, resolve
from .db import now, text_hash
from .extract import Section

MAX_GRAPHIFY_SOURCES = 5000
MAX_GRAPHIFY_FACTS_PER_FILE = 200
MAX_LINEAGE_NODES = 800
MAX_LINEAGE_EDGES = 2000
GRAPHIFY_TAGS = {
    "artifact_type": "code_lineage_graph",
    "primary_domain": "Technology",
    "doc_type": "Code Graph",
    "origin": "generated_output",
    "topics": ["code_lineage"],
    "systems": ["Graphify"],
}


def graphify_output_dir() -> Path:
    return resolve((SETTINGS.get("graphify") or {}).get("output_dir", "data/graphify"))


def _relative_source(value: str, root: Path) -> str | None:
    path = Path(value)
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(root)
        except ValueError:
            return None
    if ".." in path.parts:
        return None
    return path.as_posix()


def _safe_graph(result: dict, root: Path, source_paths: set[str]) -> tuple[list[dict], list[dict]]:
    raw_nodes = result.get("nodes")
    raw_edges = result.get("edges")
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise ValueError("Graphify returned an invalid nodes/edges payload.")

    nodes_by_id: dict[str, dict] = {}
    source_files: dict[str, str | None] = {}
    for raw in raw_nodes:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        node_id = str(raw["id"])
        source = _relative_source(str(raw.get("source_file") or ""), root) if raw.get("source_file") else None
        source_files[node_id] = source
        if source not in source_paths:
            continue
        node = {key: raw[key] for key in (
            "id", "label", "file_type", "source_location", "_origin",
        ) if key in raw}
        node["id"] = node_id
        node["source_file"] = source
        node["node_kind"] = "code_file" if Path(source).name == str(raw.get("label") or "") else "code_symbol"
        nodes_by_id[node_id] = node

    edges = []
    for raw in raw_edges:
        if not isinstance(raw, dict) or not raw.get("source") or not raw.get("target"):
            continue
        source_path = _relative_source(str(raw.get("source_file") or ""), root) if raw.get("source_file") else None
        if source_path not in source_paths:
            continue
        src, dst = str(raw["source"]), str(raw["target"])
        edge = {key: raw[key] for key in (
            "source", "target", "relation", "context", "confidence",
            "source_location", "weight", "_origin",
        ) if key in raw}
        edge.update(source=src, target=dst, source_file=source_path)
        edges.append(edge)
        for node_id in (src, dst):
            if node_id not in nodes_by_id:
                nodes_by_id[node_id] = {
                    "id": node_id, "label": node_id, "file_type": "concept",
                    "source_file": "__graphify__/external", "node_kind": "external_reference",
                }

    nodes = sorted(nodes_by_id.values(), key=lambda item: (item.get("source_file", ""), item["id"]))
    edges.sort(key=lambda item: (
        item.get("source_file", ""), item.get("source_location", ""),
        item.get("source", ""), item.get("target", ""), item.get("relation", ""),
    ))
    return nodes, edges


def _summary_by_file(nodes: list[dict], edges: list[dict], source_paths: list[str]) -> dict[str, str]:
    node_map = {str(node["id"]): node for node in nodes}
    out: dict[str, str] = {}
    for path in source_paths:
        lines = [
            "Graphify static AST lineage; generated relationships are hypotheses and must be checked against the cited source."
        ]
        file_edges = [edge for edge in edges if edge.get("source_file") == path]
        for edge in file_edges[:MAX_GRAPHIFY_FACTS_PER_FILE]:
            src = node_map.get(str(edge["source"]), {})
            dst = node_map.get(str(edge["target"]), {})
            src_label = str(src.get("label") or edge["source"])
            dst_label = str(dst.get("label") or edge["target"])
            dst_path = str(dst.get("source_file") or "")
            dst_loc = str(dst.get("source_location") or "")
            target = f"{dst_path}:{dst_loc} {dst_label}".strip(": ") if dst_path != path else dst_label
            locator = str(edge.get("source_location") or "line unavailable")
            relation = str(edge.get("relation") or "related_to")
            confidence = str(edge.get("confidence") or "unspecified")
            lines.append(f"{locator}: {src_label} --{relation} ({confidence})--> {target}")
        if not file_edges:
            symbols = [
                node for node in nodes
                if node.get("source_file") == path and node.get("node_kind") == "code_symbol"
            ]
            for node in symbols[:MAX_GRAPHIFY_FACTS_PER_FILE]:
                lines.append(f"{node.get('source_location', 'line unavailable')}: symbol {node.get('label', node['id'])}")
            if not symbols:
                lines.append("No source-linked Graphify symbols or relationships were emitted for this file.")
        out[path] = "\n".join(lines)
    return out


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
    ) as stream:
        temp_path = Path(stream.name)
        json.dump(payload, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        stream.write("\n")
    try:
        temp_path.replace(path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def extract_code_lineage(root: Path, files: list[dict], output_dir: Path | None = None) -> dict:
    """Run Graphify's local AST extractor for the app's supported code files."""
    root = root.resolve()
    output_dir = Path(output_dir or graphify_output_dir()).expanduser().resolve()
    if output_dir.is_relative_to(root):
        raise ValueError("Graphify output and cache must be outside the scanned source root.")
    max_workers = max(1, int((SETTINGS.get("graphify") or {}).get("max_workers", 2)))
    eligible: list[dict] = []
    skipped: list[dict] = []
    for row in files:
        path = str(row.get("path") or "")
        source = root / path
        try:
            resolved_source = source.resolve(strict=True)
            rel = resolved_source.relative_to(root).as_posix()
        except (OSError, ValueError):
            skipped.append({"path": path, "reason": "missing_or_outside_source_root"})
            continue
        if Path(rel).suffix.lower() not in LANGUAGES:
            continue
        if resolved_source.stat().st_size > MAX_SOURCE_BYTES:
            skipped.append({"path": path, "reason": "over_tree_sitter_size_limit"})
            continue
        eligible.append({**row, "path": rel, "absolute_path": resolved_source})

    if len(eligible) > MAX_GRAPHIFY_SOURCES:
        output_dir.mkdir(parents=True, exist_ok=True)
        graph_path = output_dir / "code_lineage_graph.json"
        payload = {
            "tool": "graphifyy", "tool_version": version("graphifyy"), "generated_at": now(),
            "metadata_tags": dict(GRAPHIFY_TAGS),
            "coverage": {
                "status": "limit_exceeded", "source_count": len(eligible),
                "error": f"Graphify source limit is {MAX_GRAPHIFY_SOURCES}; no partial graph was built.",
                "skipped": skipped,
            },
            "source_hashes": {}, "input_tokens": 0, "output_tokens": 0,
            "nodes": [], "edges": [],
        }
        payload["fingerprint"] = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        _write_json_atomic(graph_path, payload)
        return {
            "status": "limit_exceeded", "error": f"Graphify source limit is {MAX_GRAPHIFY_SOURCES}; no partial graph was built.",
            "source_count": len(eligible), "node_count": 0, "edge_count": 0,
            "input_tokens": 0, "output_tokens": 0, "skipped": skipped,
            "artifact_path": str(graph_path), "metadata_tags": dict(GRAPHIFY_TAGS),
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    graph_path = output_dir / "code_lineage_graph.json"
    if not eligible:
        payload = {
            "tool": "graphifyy", "tool_version": version("graphifyy"), "generated_at": now(),
            "metadata_tags": dict(GRAPHIFY_TAGS),
            "coverage": {"status": "no_code_files", "source_count": 0, "skipped": skipped},
            "input_tokens": 0, "output_tokens": 0, "nodes": [], "edges": [],
        }
        payload["fingerprint"] = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        _write_json_atomic(graph_path, payload)
        return {
            "status": "no_code_files", "source_count": 0, "node_count": 0, "edge_count": 0,
            "input_tokens": 0, "output_tokens": 0, "skipped": skipped,
            "artifact_path": str(graph_path), "metadata_tags": dict(GRAPHIFY_TAGS),
            "fingerprint": payload["fingerprint"], "summaries_changed": False,
        }

    from graphify.extract import extract as graphify_extract

    source_paths = sorted({row["path"] for row in eligible})
    result = graphify_extract(
        [row["absolute_path"] for row in eligible],
        root=root,
        cache_root=output_dir,
        parallel=True,
        max_workers=max_workers,
    )
    if not isinstance(result, dict):
        raise ValueError("Graphify returned an invalid extraction result.")
    input_tokens = int(result.get("input_tokens", 0) or 0)
    output_tokens = int(result.get("output_tokens", 0) or 0)
    if input_tokens or output_tokens:
        raise RuntimeError("Graphify code extraction unexpectedly reported model tokens; result was not saved.")

    nodes, edges = _safe_graph(result, root, set(source_paths))
    failures = result.get("failed_sources") or []
    skipped_sources = result.get("skipped_sources") or []
    source_hashes = {row["path"]: row.get("content_hash") for row in eligible}
    graph_fingerprint = hashlib.sha256(json.dumps({
        "version": version("graphifyy"), "source_hashes": source_hashes,
        "nodes": nodes, "edges": edges,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    prior = None
    if graph_path.is_file():
        try:
            prior = json.loads(graph_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prior = None
    unchanged = bool(prior and prior.get("fingerprint") == graph_fingerprint)
    generated_at = prior.get("generated_at") if unchanged else now()
    coverage_status = "partial" if skipped or failures or skipped_sources else "complete"
    payload = {
        "tool": "graphifyy", "tool_version": version("graphifyy"),
        "generated_at": generated_at, "fingerprint": graph_fingerprint,
        "metadata_tags": dict(GRAPHIFY_TAGS),
        "coverage": {
            "status": coverage_status,
            "source_count": len(source_paths),
            "parsed_source_count": len(result.get("extracted_sources") or []),
            "skipped": skipped,
            "failed_sources": failures[:500],
            "skipped_sources": skipped_sources[:500],
        },
        "source_hashes": source_hashes,
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "nodes": nodes, "edges": edges,
    }
    if not unchanged:
        _write_json_atomic(graph_path, payload)
    summaries = _summary_by_file(nodes, edges, source_paths)
    return {
        "status": coverage_status, "source_count": len(source_paths),
        "node_count": len(nodes), "edge_count": len(edges),
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "skipped": skipped, "failed_sources": failures[:500],
        "skipped_sources": skipped_sources[:500],
        "artifact_path": str(graph_path), "metadata_tags": dict(GRAPHIFY_TAGS),
        "fingerprint": graph_fingerprint, "summaries": summaries,
        "summaries_changed": not unchanged,
    }


def replace_graphify_section(conn, file_id: int, file_name: str, summary: str) -> bool:
    """Replace the generated lineage section without rewriting the source passages."""
    marker = "Graphify code lineage"
    old = conn.execute(
        "SELECT id FROM sections WHERE file_id=? AND title=?", (file_id, marker)
    ).fetchall()
    old_ids = [int(row["id"]) for row in old]
    old_text = []
    if old_ids:
        marks = ",".join("?" for _ in old_ids)
        old_text = [row[0] for row in conn.execute(
            f"SELECT text FROM chunks WHERE file_id=? AND section_id IN ({marks}) ORDER BY id",
            [file_id, *old_ids],
        )]
        conn.execute(
            f"DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id=? AND section_id IN ({marks}))",
            [file_id, *old_ids],
        )
        conn.execute(f"DELETE FROM chunks WHERE file_id=? AND section_id IN ({marks})", [file_id, *old_ids])
        conn.execute(f"DELETE FROM sections WHERE file_id=? AND id IN ({marks})", [file_id, *old_ids])

    section = Section(
        trail=[file_name, marker],
        locator="Graphify AST lineage",
        paras=[summary],
    )
    parent = conn.execute(
        "SELECT id, heading_path FROM sections WHERE file_id=? AND parent_id IS NULL ORDER BY ordinal LIMIT 1",
        (file_id,),
    ).fetchone()
    ordinal = int(conn.execute("SELECT COALESCE(MAX(ordinal),0) FROM sections WHERE file_id=?", (file_id,)).fetchone()[0])
    if parent:
        heading_path = f"{parent['heading_path']} > {marker}"
        cursor = conn.execute(
            "INSERT INTO sections(file_id,parent_id,level,ordinal,title,heading_path,locator,kind,n_rows,fingerprint) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (file_id, parent["id"], 1, ordinal + 1, marker, heading_path, section.locator, "text", None, None),
        )
        section_id = cursor.lastrowid
    else:
        return False

    chunk_ordinal = int(conn.execute(
        "SELECT COALESCE(MAX(ordinal),-1)+1 FROM chunks WHERE file_id=?", (file_id,)
    ).fetchone()[0])
    new_text = []
    for loc, text in chunk_section(section):
        new_text.append(text)
        conn.execute(
            "INSERT INTO chunks(file_id,section_id,ordinal,locator,heading_path,text,text_hash) VALUES (?,?,?,?,?,?,?)",
            (file_id, section_id, chunk_ordinal, loc, heading_path, text, norm_hash(text)),
        )
        chunk_ordinal += 1
    outline_row = conn.execute("SELECT outline FROM files WHERE id=?", (file_id,)).fetchone()
    outline = json.loads(outline_row["outline"] or "[]") if outline_row else []
    outline = [item for item in outline if item.get("path") != heading_path]
    outline.append({"path": heading_path, "kind": "text", "rows": None})
    section_count = conn.execute("SELECT COUNT(*) FROM sections WHERE file_id=?", (file_id,)).fetchone()[0]
    chunk_count, text_chars = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(length(text)),0) FROM chunks WHERE file_id=?", (file_id,)
    ).fetchone()
    conn.execute(
        "UPDATE files SET n_sections=?, n_chunks=?, text_chars=?, outline=?, text_hash=? WHERE id=?",
        (section_count, chunk_count, text_chars, json.dumps(outline[:120]), text_hash(conn, file_id), file_id),
    )
    return old_text != new_text


def remove_graphify_section(conn, file_id: int) -> bool:
    rows = conn.execute(
        "SELECT id,heading_path FROM sections WHERE file_id=? AND title='Graphify code lineage'",
        (file_id,),
    ).fetchall()
    if not rows:
        return False
    section_ids = [int(row["id"]) for row in rows]
    marks = ",".join("?" for _ in section_ids)
    conn.execute(
        f"DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id=? AND section_id IN ({marks}))",
        [file_id, *section_ids],
    )
    conn.execute(
        f"DELETE FROM chunks WHERE file_id=? AND section_id IN ({marks})",
        [file_id, *section_ids],
    )
    conn.execute(
        f"DELETE FROM sections WHERE file_id=? AND id IN ({marks})",
        [file_id, *section_ids],
    )
    outline_row = conn.execute("SELECT outline FROM files WHERE id=?", (file_id,)).fetchone()
    removed_paths = {row["heading_path"] for row in rows}
    outline = json.loads(outline_row["outline"] or "[]") if outline_row else []
    outline = [item for item in outline if item.get("path") not in removed_paths]
    section_count = conn.execute(
        "SELECT COUNT(*) FROM sections WHERE file_id=?", (file_id,)
    ).fetchone()[0]
    chunk_count, text_chars = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(length(text)),0) FROM chunks WHERE file_id=?",
        (file_id,),
    ).fetchone()
    conn.execute(
        "UPDATE files SET n_sections=?, n_chunks=?, text_chars=?, outline=?, text_hash=? WHERE id=?",
        (section_count, chunk_count, text_chars, json.dumps(outline[:120]), text_hash(conn, file_id), file_id),
    )
    return True


def build_question_lineage(conn, question: str, plan: dict, evidence: list[dict] | None = None) -> dict:
    """Build a question-specific Graphify subgraph from metadata, hierarchy, and evidence IDs."""
    if not (SETTINGS.get("graphify") or {}).get("enabled", True):
        return {
            "tool": "graphifyy", "status": "disabled",
            "metadata": {"artifact_type": "question_lineage_graph"},
            "nodes": [], "edges": [], "code_lineage": {"status": "disabled", "edges": []},
            "counts": {"nodes": 0, "edges": 0},
        }
    from graphify.build import build_from_json

    evidence = evidence or []
    candidates = plan.get("candidate_files") or []
    file_ids = list(dict.fromkeys(
        [int(item["file_id"]) for item in candidates if item.get("file_id") is not None]
        + [
            int(file_id)
            for item in evidence
            for file_id in (item.get("source_file_ids") or [item.get("file_id")])
            if file_id is not None
        ]
    ))
    files = {}
    if file_ids:
        rows = conn.execute(
            f"SELECT id,path,name,primary_domain,doc_type,project,origin,kb_relevant,content_hash "
            f"FROM files WHERE id IN ({','.join('?' for _ in file_ids)}) AND deleted=0",
            file_ids,
        )
        files = {int(row["id"]): dict(row) for row in rows}

    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    question_id = "question:" + hashlib.sha1(question.encode("utf-8")).hexdigest()[:16]
    nodes[question_id] = {
        "id": question_id, "label": question[:240], "file_type": "concept",
        "node_kind": "question", "source_file": "__graphify__/question-lineage",
    }

    def add_tag(tag_type: str, value: str, source_file: str) -> str:
        normalized = f"{tag_type}:{value}".casefold()
        tag_id = "metadata:" + hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:20]
        nodes.setdefault(tag_id, {
            "id": tag_id, "label": value, "file_type": "concept",
            "node_kind": "metadata_tag", "tag_type": tag_type,
            "source_file": "__graphify__/metadata",
        })
        return tag_id

    def add_edge(source: str, target: str, relation: str, **attrs) -> None:
        if len(edges) >= MAX_LINEAGE_EDGES:
            return
        edges.append({
            "source": source, "target": target, "relation": relation,
            "confidence": "EXTRACTED", "source_file": attrs.get("source_file", "__graphify__/question-lineage"),
            **({"source_location": attrs["source_location"]} if attrs.get("source_location") else {}),
        })

    requested_tags = []
    for tag_type, values in (
        ("identifier", plan.get("identifiers") or []),
        ("domain", plan.get("domains") or []),
        ("doc_type", plan.get("doc_types") or []),
        ("project", plan.get("projects") or []),
    ):
        for value in values:
            if isinstance(value, str) and value.strip():
                tag_id = add_tag(tag_type, value.strip(), "__graphify__/metadata")
                requested_tags.append(tag_id)
                add_edge(question_id, tag_id, "requests_metadata")

    tag_rows = []
    if file_ids:
        tag_rows = conn.execute(
            f"SELECT file_id,tag_type,value FROM file_tags WHERE file_id IN ({','.join('?' for _ in file_ids)}) "
            "ORDER BY file_id,tag_type,value",
            file_ids,
        ).fetchall()
    tags_by_file: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for row in tag_rows:
        tags_by_file[int(row["file_id"])].append((row["tag_type"], row["value"]))
    for file_id in file_ids:
        file_row = files.get(file_id)
        if not file_row:
            continue
        path = file_row["path"]
        file_node = f"file:{file_id}"
        nodes[file_node] = {
            "id": file_node, "label": file_row["name"], "file_type": "document",
            "node_kind": "file", "source_file": path, "metadata": {
                key: file_row[key] for key in ("primary_domain", "doc_type", "project", "origin", "kb_relevant")
            },
        }
        if any(int(item.get("file_id", -1)) == file_id for item in candidates):
            add_edge(question_id, file_node, "candidate_file")
        for tag_type, value in (
            ("domain", file_row.get("primary_domain")),
            ("doc_type", file_row.get("doc_type")),
            ("project", file_row.get("project")),
            ("origin", file_row.get("origin")),
            *tags_by_file.get(file_id, []),
        ):
            if not value:
                continue
            tag_id = add_tag(tag_type, str(value), "__graphify__/metadata")
            add_edge(file_node, tag_id, "tagged_as", source_file=path)

    for item in evidence:
        heading = str(item.get("heading") or "")
        parts = [part.strip() for part in heading.split(" > ") if part.strip()]
        item_file_ids = item.get("source_file_ids") if item.get("source_kind") == "structured_sql" else None
        item_file_ids = item_file_ids or [item.get("file_id")]
        parents = []
        for raw_file_id in item_file_ids:
            if raw_file_id is None:
                continue
            file_id = int(raw_file_id)
            file_row = files.get(file_id)
            if not file_row:
                continue
            path = str(file_row["path"])
            parent = f"file:{file_id}"
            for depth, part in enumerate(parts):
                section_id = f"section:{file_id}:{hashlib.sha1((str(depth) + part).encode()).hexdigest()[:14]}"
                nodes.setdefault(section_id, {
                    "id": section_id, "label": part, "file_type": "document",
                    "node_kind": "heading", "source_file": path,
                    "source_location": item.get("locator") if depth == len(parts) - 1 else "",
                })
                add_edge(parent, section_id, "contains_section", source_file=path)
                parent = section_id
            parents.append((parent, path))
        chunk_id = item.get("chunk_id")
        if chunk_id is None:
            continue
        evidence_id = f"evidence:{int(chunk_id)}"
        nodes[evidence_id] = {
            "id": evidence_id, "label": f"Passage [{item.get('n', '?')}]",
            "file_type": "document", "node_kind": "evidence",
            "source_file": str(item.get("path") or "__graphify__/question-lineage"),
            "source_location": str(item.get("locator") or ""),
        }
        for parent, path in parents:
            add_edge(parent, evidence_id, "contributes_to_query_result" if item.get("source_kind") == "structured_sql"
                     else "contains_passage", source_file=path,
                     source_location=str(item.get("locator") or ""))
        add_edge(question_id, evidence_id, "cites" if item.get("cited") else "retrieved_evidence",
                 source_file=parents[0][1] if parents else "__graphify__/question-lineage",
                 source_location=str(item.get("locator") or ""))

    code_lineage = {"status": "not_applicable", "node_count": 0, "edge_count": 0, "edges": []}
    code_paths = {
        str(file_row["path"])
        for file_row in files.values()
        if Path(str(file_row["path"])).suffix.lower() in LANGUAGES
    }
    if code_paths:
        graph_path = graphify_output_dir() / "code_lineage_graph.json"
        if not graph_path.is_file():
            code_lineage["status"] = "not_scanned"
        else:
            try:
                code_artifact = json.loads(graph_path.read_text(encoding="utf-8"))
                code_nodes = {
                    str(node["id"]): node for node in code_artifact.get("nodes", [])
                    if isinstance(node, dict) and node.get("id")
                }
                source_hashes = code_artifact.get("source_hashes") or {}
                current_code_paths = {
                    path for path in code_paths
                    if source_hashes.get(path) == next(
                        (row["content_hash"] for row in files.values() if row["path"] == path), None
                    )
                }
                selected_edges = [
                    edge for edge in code_artifact.get("edges", [])
                    if isinstance(edge, dict) and edge.get("source_file") in current_code_paths
                ][:150]
                selected_ids = {
                    str(endpoint)
                    for edge in selected_edges
                    for endpoint in (edge.get("source"), edge.get("target"))
                }
                for node_id in selected_ids:
                    node = code_nodes.get(node_id)
                    if node:
                        nodes[node_id] = {**node, "node_kind": node.get("node_kind") or "code_symbol"}
                for edge in selected_edges:
                    if len(edges) >= MAX_LINEAGE_EDGES:
                        break
                    edges.append({
                        "source": str(edge.get("source")), "target": str(edge.get("target")),
                        "relation": edge.get("relation") or "code_relation",
                        "confidence": edge.get("confidence") or "unspecified",
                        "source_file": edge.get("source_file"),
                        "source_location": edge.get("source_location") or "",
                        "code_lineage": True,
                    })
                code_lineage = {
                    "status": (
                        "stale" if not current_code_paths
                        else "partial" if len(current_code_paths) < len(code_paths)
                        else code_artifact.get("coverage", {}).get("status", "available")
                    ),
                    "node_count": len(selected_ids), "edge_count": len(selected_edges),
                    "edges": selected_edges[:150],
                }
            except (OSError, json.JSONDecodeError, TypeError, AttributeError) as error:
                code_lineage = {
                    "status": "error", "error": f"{type(error).__name__}: {error}",
                    "node_count": 0, "edge_count": 0, "edges": [],
                }
    metadata = {
        "id": question_id,
        "label": "question_lineage",
        "file_type": "concept",
        "source_file": "__graphify__/question-lineage",
        "metadata_tags": {
            "artifact_type": "question_lineage_graph",
            "primary_domain": "Knowledge Management",
            "topics": ["metadata_lineage", "content_hierarchy", "question_evidence"],
            "generator": "graphifyy",
            "code_lineage": {key: value for key, value in code_lineage.items() if key != "edges"},
        },
    }
    graph_input = {"nodes": list(nodes.values()), "edges": edges, "metadata": metadata}
    graph = build_from_json(graph_input, directed=True, root=resolve(SETTINGS["source"]["root"]))
    graph_nodes = [
        {"id": node_id, **attrs}
        for node_id, attrs in sorted(graph.nodes(data=True), key=lambda item: str(item[0]))
    ][:MAX_LINEAGE_NODES]
    graph_edges = [
        {"source": source, "target": target, **attrs}
        for source, target, attrs in graph.edges(data=True)
    ][:MAX_LINEAGE_EDGES]
    return {
        "tool": "graphifyy", "status": "available", "tool_version": version("graphifyy"),
        "metadata": metadata, "nodes": graph_nodes, "edges": graph_edges,
        "code_lineage": code_lineage,
        "counts": {"nodes": len(graph_nodes), "edges": len(graph_edges)},
        "truncated": len(nodes) > MAX_LINEAGE_NODES or len(edges) > MAX_LINEAGE_EDGES,
    }
