"""Content extraction. Every extractor returns a list of Sections that keep the document's own
hierarchy (heading path / page / slide / sheet / element), so nothing is flattened away.

A Section is either prose (paras) or a table (header + rows). Tables are indexed row by row with
column names kept on every row, so exact lookups ("B1 C8", "Bk_Sfp_Assets=LoansAdvances") work.
"""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path

from .config import SETTINGS

EX = SETTINGS["extract"]
MAX_ROWS = EX["max_rows_per_table"]
MAX_CELL = EX["max_cell_chars"]


@dataclass
class Section:
    trail: list[str]                 # heading path, outermost first; last item is this section's title
    locator: str = ""                # where it is: "p. 3", "Sheet: Cells", "Slide 2", "lines 10-40"
    kind: str = "text"               # text | table
    paras: list[str] = field(default_factory=list)
    header: list[str] | None = None
    rows: list[list[str]] = field(default_factory=list)
    total_rows: int = 0
    note: str = ""                   # profile / schema summary

    @property
    def title(self) -> str:
        return self.trail[-1] if self.trail else ""

    def text_len(self) -> int:
        return sum(len(p) for p in self.paras) + sum(sum(len(c) for c in r) for r in self.rows) + len(self.note)


def clean(s) -> str:
    if s is None:
        return ""
    s = str(s).replace("\x00", "")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def cell(v) -> str:
    s = clean(v)
    if s.endswith(".0") and s[:-2].lstrip("-").isdigit():
        s = s[:-2]
    return s[:MAX_CELL]


def profile(header: list[str], rows: list[list[str]], total: int) -> str:
    """Column profile for a table: helps the tagger and gives a file-level answerable summary."""
    lines = [f"{total} rows x {len(header)} columns: {', '.join(header)}"]
    for ci, col in enumerate(header[:40]):
        vals = [r[ci] for r in rows if ci < len(r) and r[ci]]
        if not vals:
            continue
        distinct = sorted(set(vals))
        if len(distinct) <= 25 and len(distinct) < max(2, len(vals)):
            lines.append(f"{col}: {len(distinct)} distinct values - {', '.join(distinct[:25])}")
    return "\n".join(lines)


# ---------------------------------------------------------------- prose formats

def ex_docx(path: Path) -> list[Section]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    title = path.stem
    sections: list[Section] = [Section(trail=[title], locator="Start")]
    stack: list[tuple[int, str]] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = clean(p.text)
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            m = re.match(r"Heading (\d)", style)
            if m or style == "Title":
                level = int(m.group(1)) if m else 0
                if level == 0:
                    title = text
                    sections[0].trail = [title]
                    continue
                stack = [s for s in stack if s[0] < level] + [(level, text)]
                sections.append(Section(trail=[title] + [s[1] for s in stack], locator="§ " + text[:60]))
            else:
                sections[-1].paras.append(text)
        elif tag == "tbl":
            t = Table(child, d)
            grid = [[clean(c.text) for c in r.cells] for r in t.rows]
            grid = [r for r in grid if any(r)]
            if not grid:
                continue
            header = [cell(v) for v in grid[0]]
            data_rows = grid[1:]
            section = sections[-1]
            if any(len(v) > MAX_CELL for row in grid for v in row):
                section.note += "\nSome table cell values exceed max_cell_chars and are truncated."
            for r in data_rows[:MAX_ROWS]:
                r = [cell(v) for v in r]
                pairs = [f"{h}: {v}" for h, v in zip(header, r) if v and h != v]
                section.paras.append(" | ".join(pairs) if pairs else " | ".join(r))
            if len(data_rows) > MAX_ROWS:
                section.note += f"\nOnly the first {MAX_ROWS} table rows are indexed."
            if len(grid) == 1:
                section.paras.append(" | ".join(header))
    return [s for s in sections if s.paras or len(sections) == 1]


def ex_pdf(path: Path) -> list[Section]:
    import pymupdf

    doc = pymupdf.open(str(path))
    try:
        toc = doc.get_toc(simple=True)  # [level, title, page]
        title = clean((doc.metadata or {}).get("title") or "") or path.stem
        out = []
        page_count = doc.page_count
        page_limit = min(page_count, max(1, int(EX.get("max_pdf_pages", page_count))))
        for pno in range(page_limit):
            text = clean(doc.load_page(pno).get_text("text"))
            if not text:
                continue
            trail = [title]
            active: list[tuple[int, str]] = []
            for lvl, t, pg in toc:
                if pg - 1 <= pno:
                    active = [a for a in active if a[0] < lvl] + [(lvl, clean(t))]
            trail += [a[1] for a in active]
            paras = [clean(p) for p in re.split(r"\n(?=[A-Z0-9(•\-–][^\n]{0,3})", text) if clean(p)]
            out.append(Section(trail=trail + [f"Page {pno + 1}"], locator=f"p. {pno + 1}", paras=paras or [text]))
        if page_count > page_limit and out:
            out[-1].note = (out[-1].note + "\n" if out[-1].note else "") + \
                f"Only the first {page_limit} of {page_count} PDF pages are indexed."
        return out
    finally:
        doc.close()


def ex_pptx(path: Path) -> list[Section]:
    from pptx import Presentation

    prs = Presentation(str(path))
    out = []
    for i, slide in enumerate(prs.slides, 1):
        stitle, paras = "", []
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            stitle = clean(slide.shapes.title.text_frame.text)
        for shp in slide.shapes:
            if shp.has_text_frame and shp != slide.shapes.title:
                paras += [clean(p.text) for p in shp.text_frame.paragraphs if clean(p.text)]
            if getattr(shp, "has_table", False) and shp.has_table:
                grid = [[cell(c.text) for c in r.cells] for r in shp.table.rows]
                if grid:
                    for r in grid[1:]:
                        paras.append(" | ".join(f"{h}: {v}" for h, v in zip(grid[0], r) if v))
        if slide.has_notes_slide:
            notes = clean(slide.notes_slide.notes_text_frame.text)
            if notes:
                paras.append("Speaker notes: " + notes)
        out.append(Section(trail=[path.stem, stitle or f"Slide {i}"], locator=f"Slide {i}", paras=paras or [stitle]))
    return out


def ex_markdown(path: Path) -> list[Section]:
    text = path.read_text(encoding="utf-8", errors="replace")
    title = path.stem
    out = [Section(trail=[title], locator="Start")]
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    line_no, start = 0, 1

    def flush():
        if buf:
            out[-1].paras += [clean(p) for p in re.split(r"\n\s*\n", "\n".join(buf)) if clean(p)]
            buf.clear()

    for line_no, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            flush()
            level, head = len(m.group(1)), clean(m.group(2))
            if level == 1 and len(out) == 1 and not out[0].paras:
                title = head
                out[0].trail = [title]
                continue
            stack = [s for s in stack if s[0] < level] + [(level, head)]
            out.append(Section(trail=[title] + [s[1] for s in stack], locator=f"line {line_no}"))
        else:
            buf.append(line)
    flush()
    return [s for s in out if s.paras]


def ex_text(path: Path) -> list[Section]:
    text = path.read_text(encoding="utf-8", errors="replace")
    paras = [clean(p) for p in re.split(r"\n\s*\n", text) if clean(p)]
    if len(paras) <= 1:
        paras = [clean(l) for l in text.splitlines() if clean(l)]
    return [Section(trail=[path.stem], locator="text", paras=paras)] if paras else []


def ex_code(path: Path) -> list[Section]:
    text = path.read_text(encoding="utf-8", errors="replace")
    structure = []
    try:
        from .code_graph import _parse

        parsed = _parse(path, display_path=path.name)
        details = list(parsed["functional_summary"])
        if parsed["imports"]:
            details.append("Imports: " + ", ".join(sorted({item["module"] for item in parsed["imports"]})))
        calls = [
            f"{edge['source'].split(':', 1)[-1].split('@', 1)[0]} calls {edge['label']} (line {edge['line']})"
            for edge in parsed["edges"] if edge["type"] == "call"
        ]
        if calls:
            details.append("Call relationships: " + "; ".join(calls[:200]))
        if parsed["errors"]:
            details.append(f"Parser errors or missing syntax nodes: {len(parsed['errors'])}.")
        structure.append(Section(
            trail=[path.name, "Code structure and behavior"], locator="Tree-sitter AST",
            paras=details,
        ))
    except ValueError as error:
        structure.append(Section(
            trail=[path.name, "Code structure and behavior"], locator="Tree-sitter AST",
            paras=[f"Structural analysis unavailable: {error}"],
        ))
    if path.suffix == ".py":
        import ast
        try:
            tree = ast.parse(text)
            lines = text.splitlines()
            out = []
            doc = ast.get_docstring(tree)
            if doc:
                out.append(Section(trail=[path.name, "module docstring"], locator="line 1", paras=[clean(doc)]))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    seg = "\n".join(lines[node.lineno - 1: node.end_lineno])
                    out.append(Section(trail=[path.name, node.name], locator=f"lines {node.lineno}-{node.end_lineno}", paras=[seg]))
            if out:
                return structure + out
        except SyntaxError:
            pass
    return structure + [Section(trail=[path.name], locator="source", paras=[text])]


# ---------------------------------------------------------------- tabular formats

def _table_section(trail, locator, header, row_iter) -> Section:
    raw_header = [clean(h) for h in header]
    cell_truncated = any(len(h) > MAX_CELL for h in raw_header)
    header = [cell(h) or f"col{i + 1}" for i, h in enumerate(raw_header)]
    rows, total = [], 0
    for r in row_iter:
        raw_row = [clean(v) for v in r]
        cell_truncated = cell_truncated or any(len(v) > MAX_CELL for v in raw_row)
        r = [cell(v) for v in raw_row]
        if not any(r):
            continue
        total += 1
        if len(rows) < MAX_ROWS:
            rows.append(r[: len(header)] + [""] * (len(header) - len(r)))
    sec = Section(trail=trail, locator=locator, kind="table", header=header, rows=rows, total_rows=total)
    sec.note = profile(header, rows, total)
    if total > len(rows):
        sec.note += f"\nOnly the first {len(rows)} rows are indexed."
    if cell_truncated:
        sec.note += "\nSome cell values exceed max_cell_chars and are truncated."
    return sec


def ex_csv(path: Path) -> list[Section]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    csv.field_size_limit(10_000_000)
    reader = csv.reader(io.StringIO(text), dialect)
    header = next(reader, None)
    if not header:
        return []
    return [_table_section([path.stem], "rows", header, reader)]


def ex_xlsx(path: Path) -> list[Section]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        it = ws.iter_rows(values_only=True)
        head_rows = []
        for r in it:
            head_rows.append(list(r))
            if len(head_rows) >= 15:
                break
        if not any(any(v is not None for v in r) for r in head_rows):
            continue
        # header = the row with the most filled cells among the first 15 rows
        filled = [sum(1 for v in r if v not in (None, "")) for r in head_rows]
        hi = max(range(len(head_rows)), key=lambda i: (filled[i], -i))
        if filled[hi] <= 1:  # free-text sheet
            paras = [cell(v) for r in head_rows for v in r if v not in (None, "")]
            max_values = 2000
            truncated = False
            for row in it:
                for value in row:
                    if value in (None, ""):
                        continue
                    if len(paras) >= max_values:
                        truncated = True
                        break
                    paras.append(cell(value))
                if truncated:
                    break
            note = f"Only the first {max_values} cell values are indexed." if truncated else ""
            out.append(Section(trail=[path.stem, ws.title], locator=f"Sheet: {ws.title}", paras=paras, note=note))
            continue
        preamble = [cell(v) for r in head_rows[:hi] for v in r if v not in (None, "")]

        def rest():
            yield from head_rows[hi + 1:]
            yield from it

        sec = _table_section([path.stem, ws.title], f"Sheet: {ws.title}", head_rows[hi], rest())
        if preamble:
            sec.note = " ".join(preamble)[:800] + "\n" + sec.note
        out.append(sec)
    wb.close()
    return out


def ex_json(path: Path) -> list[Section]:
    if path.suffix == ".jsonl":
        records = _iter_jsonl(path)
        preview = []
        for _ in range(200):
            try:
                preview.append(next(records))
            except StopIteration:
                break
        if not preview:
            return []
        if all(isinstance(record, dict) for record in preview[:50]):
            keys: list[str] = []
            for record in preview:
                keys.extend(key for key in record if key not in keys)

            def rows():
                for record in chain(preview, records):
                    if isinstance(record, dict):
                        yield [_flat(record.get(key, "")) for key in keys]

            return [_table_section([path.stem], "records", keys, rows())]
        data = preview
        for _ in range(5000 - len(data) + 1):
            try:
                data.append(next(records))
            except StopIteration:
                break
        sections = _json_sections(path.stem, data[:5000])
        if len(data) > 5000:
            sections[0].note += "\nOnly the first 5000 JSONL records are indexed."
        return sections

    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return ex_text(path)
    return _json_sections(path.stem, data)


def _iter_jsonl(path: Path):
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _flat(v) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def _json_sections(title, data) -> list[Section]:
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data[:50]):
        keys: list[str] = []
        for rec in data[:200]:
            keys += [k for k in rec if k not in keys]
        return [_table_section([title], "records", keys,
                               ([_flat(rec.get(k, "")) for k in keys] for rec in data if isinstance(rec, dict)))]
    if isinstance(data, dict):
        out = []
        for k, v in data.items():
            if isinstance(v, list) and v and all(isinstance(x, dict) for x in v[:50]):
                out += _json_sections(f"{title}", v)
                out[-1].trail = [title, str(k)]
                out[-1].locator = f"key: {k}"
            else:
                s = _flat(v)
                max_chars = 400_000
                parts = [s[i:i + 1200] for i in range(0, min(len(s), max_chars), 1200)]
                note = f"Only the first {max_chars} characters are indexed." if len(s) > max_chars else ""
                out.append(Section(trail=[title, str(k)], locator=f"key: {k}", paras=parts or [""], note=note))
        return out
    if isinstance(data, list):
        limit = 5000
        note = f"Only the first {limit} list items are indexed." if len(data) > limit else ""
        return [Section(trail=[title], locator="list", paras=[_flat(x) for x in data[:limit]], note=note)]
    return [Section(trail=[title], locator="value", paras=[_flat(data)])]


# ---------------------------------------------------------------- xml / xsd / sqlite

XS = "{http://www.w3.org/2001/XMLSchema}"


def ex_xsd(path: Path) -> list[Section]:
    from lxml import etree

    tree = etree.parse(str(path))
    root = tree.getroot()
    header = ["kind", "name", "type", "parent", "documentation", "allowed values"]
    rows = []
    for el in root.iter(XS + "element", XS + "complexType", XS + "simpleType", XS + "attribute"):
        name = el.get("name") or el.get("ref")
        if not name:
            continue
        parent = el.getparent()
        while parent is not None and not parent.get("name"):
            parent = parent.getparent()
        doc = " ".join(clean(d.text) for d in el.iter(XS + "documentation") if d.text)[:MAX_CELL]
        enums = [e.get("value") for e in el.iter(XS + "enumeration")]
        rows.append([el.tag.replace(XS, ""), name, el.get("type") or "", parent.get("name") if parent is not None else "",
                     doc, "; ".join(enums[:40]) + (f" (+{len(enums) - 40} more)" if len(enums) > 40 else "")])
    return [_table_section([path.stem, "schema components"], "schema", header, rows)]


def ex_xml(path: Path) -> list[Section]:
    from lxml import etree

    header = ["xml_path", "value", "attributes"]

    def rows():
        for _, el in etree.iterparse(str(path), events=("end",), recover=True, huge_tree=True):
            if isinstance(el.tag, str) and len(el) == 0:
                names, parent = [], el
                while parent is not None:
                    names.append(etree.QName(parent).localname if isinstance(parent.tag, str) else "")
                    parent = parent.getparent()
                yield ["/".join(reversed(names)), clean(el.text), " ".join(f"{k}={v}" for k, v in el.attrib.items())]
            parent = el.getparent()
            el.clear()
            if parent is not None:
                while el.getprevious() is not None:
                    del parent[0]

    return [_table_section([path.stem, "xml content"], "xml", header, rows())]


def ex_sqlite(path: Path) -> list[Section]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    out = []
    try:
        for name, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            safe_name = name.replace('"', '""')
            cur = conn.execute(f'SELECT * FROM "{safe_name}" LIMIT ?', (MAX_ROWS,))
            header = [d[0] for d in cur.description]
            n = conn.execute(f'SELECT COUNT(*) FROM "{safe_name}"').fetchone()[0]
            sec = _table_section([path.stem, f"table {name}"], f"table: {name}", header, cur)
            cell_note = "\nSome cell values exceed max_cell_chars and are truncated." if "are truncated" in sec.note else ""
            sec.note = f"Schema: {clean(sql)}\n" + profile(header, sec.rows, n)
            if n > len(sec.rows):
                sec.note += f"\nOnly the first {len(sec.rows)} rows are indexed."
            sec.note += cell_note
            sec.total_rows = n
            out.append(sec)
    finally:
        conn.close()
    return out


EXTRACTORS = {
    ".docx": ("docx", ex_docx), ".pdf": ("pdf", ex_pdf), ".pptx": ("pptx", ex_pptx),
    ".md": ("markdown", ex_markdown), ".markdown": ("markdown", ex_markdown),
    ".txt": ("text", ex_text), ".log": ("text", ex_text), ".rst": ("text", ex_text),
    ".csv": ("csv", ex_csv), ".tsv": ("csv", ex_csv),
    ".xlsx": ("xlsx", ex_xlsx), ".xlsm": ("xlsx", ex_xlsx),
    ".json": ("json", ex_json), ".jsonl": ("json", ex_json),
    ".xsd": ("xsd", ex_xsd), ".xml": ("xml", ex_xml),
    ".db": ("sqlite", ex_sqlite), ".sqlite": ("sqlite", ex_sqlite),
    ".py": ("code", ex_code), ".sql": ("code", ex_code), ".js": ("code", ex_code),
    ".jsx": ("code", ex_code), ".mjs": ("code", ex_code), ".cjs": ("code", ex_code),
    ".ts": ("code", ex_code), ".tsx": ("code", ex_code),
    ".java": ("code", ex_code), ".scala": ("code", ex_code), ".sh": ("code", ex_code),
    ".bash": ("code", ex_code),
    ".yaml": ("text", ex_text), ".yml": ("text", ex_text),
}


def extract(path: Path) -> tuple[str, list[Section]]:
    ext = path.suffix.lower()
    if ext in EXTRACTORS:
        name, fn = EXTRACTORS[ext]
        return name, fn(path)
    # unknown extension: treat as text if it decodes cleanly
    head = path.read_bytes()[:4096]
    try:
        head.decode("utf-8")
        if b"\x00" not in head:
            return "text", ex_text(path)
    except UnicodeDecodeError:
        pass
    return "unsupported", []
