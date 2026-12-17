"""Local Tree-sitter structure, symbol, import, and call-relationship extraction."""
from __future__ import annotations

import re
from pathlib import Path

import tree_sitter
from tree_sitter_language_pack import get_language

from .config import source_root
from .db import connect

LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".java": "java",
    ".scala": "scala",
    ".sql": "sql",
    ".sh": "bash",
    ".bash": "bash",
}
SYMBOL_TYPES = {
    "python": {"function_definition": "function", "class_definition": "class"},
    "javascript": {"function_declaration": "function", "class_declaration": "class", "method_definition": "method"},
    "typescript": {"function_declaration": "function", "class_declaration": "class", "method_definition": "method"},
    "tsx": {"function_declaration": "function", "class_declaration": "class", "method_definition": "method"},
    "java": {"class_declaration": "class", "interface_declaration": "interface",
             "method_declaration": "method", "constructor_declaration": "constructor"},
    "scala": {"class_definition": "class", "object_definition": "object",
              "trait_definition": "trait", "function_definition": "function"},
    "sql": {"create_table": "table", "create_view": "view", "create_function": "function",
            "create_procedure": "procedure", "create_trigger": "trigger"},
    "bash": {"function_definition": "function"},
}
CALL_TYPES = {
    "call", "call_expression", "method_invocation", "command",
}
IMPORT_TYPES = {
    "import_statement", "import_from_statement", "import_declaration",
}
STRUCTURAL_TYPES = {
    "if_statement", "for_statement", "while_statement", "try_statement",
    "switch_statement", "match_statement", "select", "create_table",
    "create_view", "return_statement", "raise_statement", "throw_statement",
}
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_TREE_NODES = 800


def _text(node, source: bytes) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _first_name(node, source: bytes) -> str:
    named = node.child_by_field_name("name")
    if named:
        return _text(named, source).strip()
    stack = list(reversed(node.named_children))
    while stack:
        child = stack.pop()
        if child.type in {"identifier", "word", "type_identifier", "object_reference", "property_identifier"}:
            return _text(child, source).strip()
        stack.extend(reversed(child.named_children))
    return _text(node, source).splitlines()[0][:100].strip()


def _callee(node, language: str, source: bytes) -> str:
    if language == "bash" and node.type == "command":
        name = next((child for child in node.named_children if child.type == "command_name"), None)
        return _text(name, source).strip() if name else ""
    field = node.child_by_field_name("function") or node.child_by_field_name("name")
    value = _text(field, source) if field else _text(node, source).split("(", 1)[0]
    matches = re.findall(r"[A-Za-z_$][A-Za-z0-9_$]*", value)
    return matches[-1] if matches else value.strip()


def _imports(node, language: str, source: bytes) -> list[str]:
    value = _text(node, source).strip()
    if language == "python":
        match = re.match(r"(?:from\s+([.\w]+)\s+import|import\s+([.\w]+))", value)
        return [next((g for g in match.groups() if g), "")] if match else []
    if language in {"javascript", "typescript", "tsx"}:
        match = re.search(r"""(?:from\s+|require\s*\()\s*['"]([^'"]+)['"]""", value)
        return [match.group(1)] if match else []
    if language == "java":
        match = re.search(r"\bimport\s+(?:static\s+)?([\w.*]+)", value)
        return [match.group(1)] if match else []
    if language == "scala":
        match = re.search(r"\bimport\s+([\w.*{} ,]+)", value)
        return [match.group(1).strip()] if match else []
    if language == "bash":
        match = re.match(r"(?:source|\.)\s+(['\"]?)([^'\"\s;]+)", value)
        return [match.group(2)] if match else []
    return []


def _parse(path: Path, known_paths: list[str] | None = None, display_path: str | None = None) -> dict:
    language = LANGUAGES.get(path.suffix.lower())
    if not language:
        raise ValueError(f"Unsupported code extension: {path.suffix or '(none)'}")
    source = path.read_bytes()
    file_node_id = display_path or path.name
    if len(source) > MAX_SOURCE_BYTES:
        raise ValueError(f"Code file is larger than the {MAX_SOURCE_BYTES // (1024 * 1024)} MB AST limit.")
    parser = tree_sitter.Parser()
    parser.language = get_language(language)
    tree = parser.parse(source)
    type_map = SYMBOL_TYPES[language]
    symbols: list[dict] = []
    imports: list[dict] = []
    calls: list[dict] = []
    ast_nodes: list[dict] = []
    node_count = 0

    def visit(node, parent_symbol: str | None = None):
        nonlocal node_count
        if node_count >= MAX_TREE_NODES:
            return
        node_count += 1
        current = parent_symbol
        kind = type_map.get(node.type)
        if kind:
            name = _first_name(node, source)
            current = f"{kind}:{name}@{node.start_point.row + 1}"
            symbols.append({
                "id": current, "name": name, "kind": kind,
                "start_line": node.start_point.row + 1, "end_line": node.end_point.row + 1,
                "parent_id": parent_symbol,
            })
            ast_nodes.append({"id": current, "parent_id": parent_symbol, "kind": kind,
                              "label": name, "line": node.start_point.row + 1})
        elif node.type in STRUCTURAL_TYPES:
            ast_nodes.append({
                "id": f"ast:{node.type}@{node.start_point.row + 1}:{node_count}",
                "parent_id": current, "kind": node.type,
                "label": node.type.replace("_", " "), "line": node.start_point.row + 1,
            })
        if node.type in IMPORT_TYPES or (language == "bash" and node.type == "command"
                                         and _text(node, source).lstrip().startswith(("source ", ". "))):
            for module in _imports(node, language, source):
                imports.append({"module": module, "line": node.start_point.row + 1})
        if node.type in CALL_TYPES:
            callee = _callee(node, language, source)
            if callee:
                calls.append({"source_id": current, "callee": callee,
                              "line": node.start_point.row + 1})
        for child in node.named_children:
            visit(child, current)

    visit(tree.root_node)
    names: dict[str, list[dict]] = {}
    for symbol in symbols:
        names.setdefault(symbol["name"].split(".")[-1], []).append(symbol)
    edges = []
    external_nodes = {}
    for call in calls:
        targets = names.get(call["callee"], [])
        target = min(targets, key=lambda s: abs(s["start_line"] - call["line"])) if targets else None
        if target:
            edges.append({"source": call["source_id"], "target": target["id"], "type": "call",
                          "label": call["callee"], "line": call["line"]})
        elif call["source_id"]:
            external_id = f"external:{call['callee']}"
            external_nodes[external_id] = {"id": external_id, "name": call["callee"], "kind": "external"}
            edges.append({"source": call["source_id"], "target": external_id, "type": "call",
                          "label": call["callee"], "line": call["line"]})
    module_nodes = {file_node_id: {"id": file_node_id, "name": Path(file_node_id).name, "kind": "file"}}
    for edge in edges:
        if edge["type"] == "imports":
            module_nodes[edge["target"]] = {
                "id": edge["target"], "name": Path(edge["target"]).name, "kind": "file",
            }
    file_stems = {Path(p).stem.lower(): p for p in (known_paths or [])}
    for item in imports:
        module = item["module"].strip(".").split(".")[0].lower()
        target_path = file_stems.get(module)
        if target_path:
            module_nodes[target_path] = {
                "id": target_path, "name": Path(target_path).name, "kind": "file",
            }
            edges.append({"source": file_node_id, "target": target_path, "type": "imports",
                          "label": item["module"], "line": item["line"]})
    nodes = list(module_nodes.values()) + symbols + list(external_nodes.values())
    errors = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            errors.append({"line": node.start_point.row + 1, "type": node.type, "text": _text(node, source)[:120]})
        stack.extend(reversed(node.named_children))
    called = {}
    for edge in edges:
        if edge["type"] == "call":
            called.setdefault(edge["source"], []).append(edge["label"])
    summary = [f"{path.name} parses as {language} and defines {len(symbols)} symbol(s)."]
    for symbol in symbols[:30]:
        targets = called.get(symbol["id"], [])
        summary.append(
            f"{symbol['kind'].capitalize()} {symbol['name']} (line {symbol['start_line']})"
            + (f" calls {', '.join(dict.fromkeys(targets))}." if targets else " has no resolved local calls.")
        )
    if imports:
        summary.append("Imports/references: " + ", ".join(sorted({item["module"] for item in imports})))
    if errors:
        summary.append(f"Parser reported {len(errors)} syntax-error or missing-node location(s).")
    if node_count >= MAX_TREE_NODES:
        summary.append(f"AST display was capped at {MAX_TREE_NODES} nodes.")
    return {
        "language": language, "symbols": symbols, "nodes": nodes, "edges": edges,
        "imports": imports, "ast_nodes": ast_nodes, "errors": errors,
        "functional_summary": summary, "truncated": node_count >= MAX_TREE_NODES,
    }


def code_files(conn) -> list[dict]:
    extensions = tuple(LANGUAGES)
    marks = ",".join("?" for _ in extensions)
    return [dict(row) for row in conn.execute(
        f"SELECT id,path,name,ext,size,status,kb_relevant FROM files "
        f"WHERE deleted=0 AND prepared_from IS NULL AND ext IN ({marks}) ORDER BY path",
        extensions,
    )]


def structure(file_id: int) -> dict:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT id,path,name,ext,size FROM files WHERE id=? AND deleted=0 AND prepared_from IS NULL",
            (file_id,),
        ).fetchone()
        known_paths = [r["path"] for r in code_files(conn)]
    finally:
        conn.close()
    if not row:
        raise ValueError("Code file is not in the current inventory.")
    root = source_root().resolve()
    path = (root / row["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Code file is no longer available under the configured source root.")
    result = _parse(path, known_paths, row["path"])
    result.update({"file_id": file_id, "path": row["path"], "name": row["name"]})
    return result
