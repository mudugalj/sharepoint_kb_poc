"""Where the KB metadata lives remotely, and how changes are listed.

Both backends give the sync the same interface:
  root_id()                 id of the synced folder
  delta_start(root_id)      first delta URL (later runs reuse the stored deltaLink)
  page(url)                 one page of the delta query
  downloads                 True: files are downloaded into source.root (personal OneDrive)
                            False: source.root is the library synced by the OneDrive client (DriveX)
  download(item_id, dest)
  read_raw(item_id)         current remote metadata as a string (Description text / JSON of KB_* columns)
  raw_from_delta(item)      same, if the delta item carries it (else None)
  parse(raw)                -> (editable fields or None if no KB metadata, hash of the KB part or None)
  render(file_row, tags, raw) -> (payload to write, hash)
  write({item_id: payload}) -> {item_id: {"ok", "status", "etag", "raw"}}
  prepare()                 one-time checks (SharePoint: the KB_* columns exist)
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import quote, urlparse

from .config import DOMAINS, DOC_TYPES, ORIGINS, SETTINGS

EDITABLE_FIELDS = ("kb_relevant", "primary_domain", "doc_type", "project", "origin")


def _h(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def _one_line(s) -> str:
    return " ".join(str(s or "").split())


def tagged_by(f) -> str:
    who = "reviewer" if f["relevance_source"] == "human" else (f["tagger"] or "")
    return f"{who} · confidence {f['confidence'] or 0:.2f} · {(f['tagged_at'] or '')[:10]}"


# ------------------------------------------------------------------ personal OneDrive: the file's Description

class OneDriveBackend:
    kind = "onedrive"
    label = "Description"
    downloads = True
    START, END = "[KB metadata]", "[/KB]"
    LINES = {"KB relevant": "kb_relevant", "Domain": "primary_domain", "Doc type": "doc_type", "Project": "project", "Origin": "origin"}

    def __init__(self, graph):
        self.g = graph
        self.cfg = SETTINGS.get("onedrive", {}) or {}

    def prepare(self):
        pass

    def root_id(self) -> str:
        return self.g.get_json(f"/me/drive/root:/{quote(self.cfg.get('root_folder', 'KB Pilot').strip('/'))}")["id"]

    def delta_start(self, root_id):
        return f"/me/drive/items/{root_id}/delta"     # personal OneDrive supports delta on any folder

    def page(self, url):
        return self.g.get_json(url)

    def download(self, iid, dest):
        self.g.download(f"/me/drive/items/{iid}/content", dest)

    def read_raw(self, iid):
        return self.g.get_json(f"/me/drive/items/{iid}", {"$select": "id,description"}).get("description")

    def raw_from_delta(self, it):
        return it.get("description")

    @staticmethod
    def _norm(t):
        return "\n".join(l.rstrip() for l in (t or "").replace("\r\n", "\n").replace("\r", "\n").strip().split("\n"))

    def split(self, raw):
        d = self._norm(raw)
        s = d.find(self.START)
        if s < 0:
            return d, None
        e = d.find(self.END, s)
        e = len(d) if e < 0 else e + len(self.END)
        return self._norm(d[:s] + "\n" + d[e:]), d[s:e]

    def parse(self, raw):
        _, block = self.split(raw)
        if block is None:
            return None, None
        out = {}
        for line in block.split("\n"):
            m = re.match(r"\s*([A-Za-z ]+?)\s*:\s*(.*)$", line)
            if m and m.group(1) in self.LINES:
                out[self.LINES[m.group(1)]] = m.group(2).strip()
        return out, _h(self._norm(block))

    def render(self, f, tags, raw):
        max_chars = int(self.cfg.get("description_max_chars", 1000))
        lines = [f"{self.START} edit the first 5 lines to correct the KB; synced by the KB app",
                 f"KB relevant: {f['kb_relevant'] or ''}", f"Domain: {f['primary_domain'] or ''}", f"Doc type: {f['doc_type'] or ''}",
                 f"Project: {f['project'] or ''}", f"Origin: {f['origin'] or ''}"]
        if tags.get("secondary_domain"):
            lines.append("Also in: " + ", ".join(tags["secondary_domain"]))
        if tags.get("topic"):
            lines.append("Topics: " + ", ".join(tags["topic"][:8]))
        if tags.get("identifier_top"):
            lines.append("Identifiers: " + ", ".join(tags["identifier_top"][:12]))
        lines.append("Tagged by: " + tagged_by(f))
        summary = _one_line(f["summary"])
        room = max_chars - len("\n".join(lines + [self.END])) - len("Summary: \n") - 1
        if summary and room > 40:
            lines.append("Summary: " + (summary if len(summary) <= room else summary[:room - 1].rstrip() + "…"))
        block = "\n".join(lines + [self.END])
        user_text, _ = self.split(raw)
        return (f"{user_text}\n\n{block}" if user_text else block), _h(self._norm(block))

    def write(self, updates):
        res = self.g.batch_patch({iid: (f"/me/drive/items/{iid}", {"description": desc}) for iid, desc in updates.items()})
        out = {}
        for iid, desc in updates.items():
            r = res.get(iid) or {}
            ok = bool(r.get("status")) and 200 <= r["status"] < 300
            out[iid] = {"ok": ok, "status": r.get("status"), "etag": (r.get("body") or {}).get("eTag"), "raw": desc}
        return out


# ------------------------------------------------------------------ SharePoint: KB_* columns on the document library

KB_COLUMNS = [  # (internal name, display name, kind, file field)
    ("KB_Relevant", "KB Relevant", "choice:relevance", "kb_relevant"),
    ("KB_Domain", "KB Domain", "choice:domain", "primary_domain"),
    ("KB_DocType", "KB Doc Type", "choice:doc_type", "doc_type"),
    ("KB_Project", "KB Project", "text", "project"),
    ("KB_Origin", "KB Origin", "choice:origin", "origin"),
    ("KB_AlsoIn", "KB Also In", "text", None),
    ("KB_Topics", "KB Topics", "text", None),
    ("KB_Identifiers", "KB Identifiers", "text", None),
    ("KB_Summary", "KB Summary", "note", None),
    ("KB_TaggedBy", "KB Tagged By", "text", None),
]


def _column_def(name, display, kind):
    if kind.startswith("choice:"):
        choices = {"relevance": ["Y", "N", "Review"], "domain": DOMAINS + ["None"], "doc_type": DOC_TYPES,
                   "origin": list(ORIGINS)}[kind.split(":")[1]]
        return {"name": name, "displayName": display, "choice": {"choices": choices, "displayAs": "dropDownMenu", "allowTextEntry": False}}
    if kind == "note":
        return {"name": name, "displayName": display, "text": {"allowMultipleLines": True, "textType": "plain", "linesForEditing": 6}}
    return {"name": name, "displayName": display, "text": {"allowMultipleLines": False, "maxLength": 255}}


class SharePointBackend:
    kind = "sharepoint"
    label = "KB columns"

    def __init__(self, graph):
        self.g = graph
        self.cfg = SETTINGS.get("sharepoint", {}) or {}
        self.downloads = bool(self.cfg.get("download_missing", False))
        self._ids: dict | None = None

    # site -> drive (library) -> list
    def ids(self) -> dict:
        if self._ids:
            return self._ids
        u = urlparse(self.cfg["site_url"])
        site = self.g.get_json(f"/sites/{u.hostname}:{u.path.rstrip('/') or '/'}")
        drives = self.g.get_json(f"/sites/{site['id']}/drives").get("value", [])
        lib = self.cfg.get("library", "Documents")
        drive = next((d for d in drives if d.get("name") == lib), None) or next(
            (d for d in drives if (d.get("webUrl") or "").rstrip("/").endswith("/" + quote(lib))), None)
        if not drive:
            raise RuntimeError(f"Library '{lib}' not found on {self.cfg['site_url']}. Libraries: {[d.get('name') for d in drives]}")
        lst = self.g.get_json(f"/drives/{drive['id']}/list", {"$select": "id"})
        self._ids = {"site": site["id"], "drive": drive["id"], "list": lst["id"]}
        return self._ids

    def prepare(self):
        i = self.ids()
        have = {c.get("name") for c in self.g.get_json(f"/sites/{i['site']}/lists/{i['list']}/columns", {"$select": "name"}).get("value", [])}
        missing = [c for c in KB_COLUMNS if c[0] not in have]
        if not missing:
            return
        if not self.cfg.get("create_columns"):
            raise RuntimeError("These columns are missing on the library: " + ", ".join(f"{d} ({n})" for n, d, _k, _f in missing)
                               + ". Ask the site owner to create them (README › SharePoint columns) or set sharepoint.create_columns: true.")
        for n, d, k, _f in missing:
            self.g.post_json(f"/sites/{i['site']}/lists/{i['list']}/columns", _column_def(n, d, k))

    def root_id(self) -> str:
        d = self.ids()["drive"]
        folder = (self.cfg.get("folder") or "").strip("/")
        return self.g.get_json(f"/drives/{d}/root:/{quote(folder)}" if folder else f"/drives/{d}/root")["id"]

    def delta_start(self, root_id):
        return f"/drives/{self.ids()['drive']}/root/delta"   # SharePoint: delta only at the library root; the sync filters by folder

    def page(self, url):
        return self.g.get_json(url)

    def download(self, iid, dest):
        self.g.download(f"/drives/{self.ids()['drive']}/items/{iid}/content", dest)

    def read_raw(self, iid):
        fields = self.g.get_json(f"/drives/{self.ids()['drive']}/items/{iid}/listItem/fields")
        return json.dumps({n: fields.get(n) for n, *_ in KB_COLUMNS}, sort_keys=True)

    def raw_from_delta(self, it):
        return None

    @staticmethod
    def _canon(values: dict) -> str:
        return "\n".join(f"{n}={_one_line(values.get(n))}" for n, *_ in KB_COLUMNS)

    def parse(self, raw):
        vals = json.loads(raw) if raw else {}
        if not any(_one_line(vals.get(n)) for n, *_ in KB_COLUMNS):
            return None, None
        return {fld: _one_line(vals.get(n)) for n, _d, _k, fld in KB_COLUMNS if fld}, _h(self._canon(vals))

    def render(self, f, tags, raw):
        vals = {
            "KB_Relevant": f["kb_relevant"] or "", "KB_Domain": f["primary_domain"] or "", "KB_DocType": f["doc_type"] or "",
            "KB_Project": f["project"] or "", "KB_Origin": f["origin"] or "",
            "KB_AlsoIn": ", ".join(tags.get("secondary_domain", []))[:255],
            "KB_Topics": ", ".join(tags.get("topic", [])[:12])[:255],
            "KB_Identifiers": ", ".join(tags.get("identifier_top", [])[:20])[:255],
            "KB_Summary": _one_line(f["summary"])[:2000], "KB_TaggedBy": tagged_by(f)[:255],
        }
        vals = {k: _one_line(v) for k, v in vals.items()}
        return vals, _h(self._canon(vals))

    def write(self, updates):
        d = self.ids()["drive"]
        res = self.g.batch_patch({iid: (f"/drives/{d}/items/{iid}/listItem/fields", vals) for iid, vals in updates.items()})
        out = {}
        for iid, vals in updates.items():
            r = res.get(iid) or {}
            ok = bool(r.get("status")) and 200 <= r["status"] < 300
            out[iid] = {"ok": ok, "status": r.get("status"), "etag": None, "raw": json.dumps(vals, sort_keys=True)}
        return out


def make_backend(graph, mode: str):
    if mode == "onedrive":
        return OneDriveBackend(graph)
    if mode == "sharepoint":
        return SharePointBackend(graph)
    raise RuntimeError(f"remote.mode is '{mode}': set it to onedrive or sharepoint to sync")
