"""Remote sync against a fake Microsoft Graph: personal OneDrive (Description) and SharePoint (KB_* columns).
No network, no Claude calls (rules-only tagging), temp databases and folders.

Run: PYTHONPATH=. .venv/bin/python tests/test_remote_sync.py
"""
from __future__ import annotations

import hashlib
import itertools
import json
import shutil
import tempfile
from pathlib import Path
from urllib.parse import unquote

from kb import config

TMP = Path(tempfile.mkdtemp(prefix="kb_remote_test_"))
config.SETTINGS["tagging"]["use_llm"] = "false"
config.SETTINGS["reports_dir"] = str(TMP / "reports")
config.SETTINGS["remote"]["removed_dir"] = str(TMP / "removed")
config.SETTINGS["onedrive"]["root_folder"] = "KB Pilot"
config.SETTINGS["sharepoint"].update(site_url="https://contoso.sharepoint.com/sites/RegReporting", library="Documents",
                                     folder="KB", create_columns=True, download_missing=False)

from kb import remote_sync as rs  # noqa: E402
from kb.db import connect  # noqa: E402
from kb.remote_backends import KB_COLUMNS  # noqa: E402


def use(name):
    """Point the app at a fresh database + local folder."""
    config.SETTINGS["db_path"] = str(TMP / f"{name}.sqlite")
    config.SETTINGS["source"]["root"] = str(TMP / name)
    (TMP / name).mkdir()
    return TMP / name


class FakeGraph:
    """In-memory drive. `local` = folder the OS sync client would keep up to date (SharePoint mode)."""

    def __init__(self, root_name, local=None):
        self.seq = itertools.count(1)
        self.items: dict[str, dict] = {"R": {"id": "R", "name": root_name, "parent": "LIBROOT", "content": None, "description": None, "fields": {}}}
        self.changes: list[tuple[int, str]] = []
        self.local = local
        self.columns: set[str] = set()
        self.writes = 0
        self._touch("R", True)

    def _touch(self, iid, content=False):
        n = next(self.seq)
        it = self.items[iid]
        it["eTag"] = f"e{n}"
        if content or "cTag" not in it:
            it["cTag"] = f"c{n}"
        self.changes.append((n, iid))

    def path(self, iid):
        parts = []
        while iid not in ("R", "LIBROOT"):
            parts.append(self.items[iid]["name"])
            iid = self.items[iid]["parent"]
        return "/".join(reversed(parts)) if iid == "R" else None

    def add(self, iid, name, parent="R", content=None, sync_local=True):
        self.items[iid] = {"id": iid, "name": name, "parent": parent, "content": content, "description": None, "fields": {}}
        self._touch(iid, True)
        if self.local and sync_local and content is not None and self.path(iid):
            p = self.local / self.path(iid)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)

    def edit(self, iid, content):
        self.items[iid]["content"] = content
        self._touch(iid, True)
        if self.local:
            (self.local / self.path(iid)).write_bytes(content)

    def edit_desc(self, iid, text):
        self.items[iid]["description"] = text
        self._touch(iid)

    def edit_fields(self, iid, **fields):
        self.items[iid]["fields"].update(fields)
        self._touch(iid)

    def rename(self, iid, name):
        old = self.path(iid)
        self.items[iid]["name"] = name
        self._touch(iid)
        if self.local and old and (self.local / old).exists():
            (self.local / old).rename(self.local / self.path(iid))

    def delete(self, iid):
        if self.local and self.path(iid) and (self.local / self.path(iid)).exists():
            (self.local / self.path(iid)).unlink()
        self.items[iid]["deleted"] = True
        self._touch(iid)

    def _view(self, it):
        if it.get("deleted"):
            return {"id": it["id"], "deleted": {"state": "deleted"}}
        v = {"id": it["id"], "name": it["name"], "parentReference": {"id": it["parent"]}, "eTag": it["eTag"], "cTag": it["cTag"],
             "webUrl": f"https://example/{it['id']}", "lastModifiedDateTime": "2026-12-16T00:00:00Z"}
        if it["content"] is None:
            v["folder"] = {}
        else:
            v["file"] = {"hashes": {"sha1Hash": hashlib.sha1(it["content"]).hexdigest().upper()}}
        return v

    # ---- Graph interface used by the backends
    def get_json(self, url, params=None):
        url = unquote(url)
        if url.startswith("/sites/") and url.endswith("/drives"):
            return {"value": [{"id": "D", "name": "Documents", "webUrl": "https://contoso.sharepoint.com/sites/RegReporting/Shared%20Documents"}]}
        if url.endswith("/columns"):
            return {"value": [{"name": c} for c in self.columns]}
        if url.startswith("/sites/"):
            return {"id": "S"}
        if url == "/drives/D/list":
            return {"id": "L"}
        if url in ("/me/drive/root:/KB Pilot", "/drives/D/root:/KB"):
            return {"id": "R"}
        if "delta" in url:
            since = int(url.split("token=")[1]) if "token=" in url else 0
            ids = list(dict.fromkeys(i for n, i in self.changes if n > since))
            return {"value": [self._view(self.items[i]) for i in ids], "@odata.deltaLink": f"delta?token={self.changes[-1][0]}"}
        if url.endswith("/listItem/fields"):
            return dict(self.items[url.split("/")[4]]["fields"])
        if url.startswith("/me/drive/items/"):
            return {"id": url.split("/")[4], "description": self.items[url.split("/")[4]]["description"]}
        raise AssertionError(f"unexpected GET {url}")

    def post_json(self, url, body):
        assert url.endswith("/columns"), url
        self.columns.add(body["name"])
        return body

    def download(self, url, dest):
        iid = url.split("/")[-2]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.items[iid]["content"])

    def batch_patch(self, updates):
        out = {}
        for k, (url, body) in updates.items():
            iid = url.split("/")[4]
            if "description" in body:
                self.items[iid]["description"] = body["description"]
            else:
                assert set(body) <= self.columns, "writing a column that does not exist"
                self.items[iid]["fields"].update(body)
            self._touch(iid)
            self.writes += 1
            out[k] = {"status": 200, "body": {"eTag": self.items[iid]["eTag"]}}
        return out


def row(path):
    c = connect()
    try:
        return c.execute("SELECT * FROM files WHERE path=?", (path,)).fetchone()
    finally:
        c.close()


def run(g, mode, label, **expect):
    st = rs.sync(graph=g, mode=mode)
    shown = ("content_changed", "downloaded", "missing_local", "moved", "removed", "edits_applied", "edits_ignored", "pushed")
    print(f"  {label:<38} " + " ".join(f"{k}={st[k]}" for k in shown))
    for k, v in expect.items():
        assert st[k] == v, f"{label}: {k}={st[k]}, expected {v} — {st}"
    return st


RUNBOOK = b"# Month-end close runbook\n\nStep 1: reconcile the B1 return.\nStep 2: run validation BU_0002.\n" * 20
NOTES = b"# Design notes\n\nThe MAS 610 data mart loads nightly.\n" * 20
RATES = b"currency,rate\nUSD,1.35\nEUR,1.45\n" * 30

# ======================================================================== personal OneDrive (Description)
print("OneDrive (personal) — metadata in each file's Description, files downloaded into the local folder")
mirror = use("onedrive")
g = FakeGraph("KB Pilot")
g.add("F1", "Runbooks")
g.add("A", "Close runbook.md", "F1", RUNBOOK)
g.add("B", "fx_rates.csv", "R", RATES)
g.add("C", "notes.md", "F1", NOTES)
run(g, "onedrive", "1. first sync", downloaded=3, pushed=3)
assert g.items["A"]["description"].startswith("[KB metadata]")
run(g, "onedrive", "2. no changes (own writes ignored)", downloaded=0, edits_applied=0, pushed=0)
r = row("Runbooks/Close runbook.md")
g.edit_desc("A", "Owner: finance ops\n\n" + g.items["A"]["description"].replace(f"Doc type: {r['doc_type']}", "Doc type: Policy")
            .replace(f"Domain: {r['primary_domain']}", "Domain: Finance"))
run(g, "onedrive", "3. Description edited in OneDrive", edits_applied=1, edits_ignored=1, pushed=1)
assert row("Runbooks/Close runbook.md")["doc_type"] == "Policy"
assert g.items["A"]["description"].startswith("Owner: finance ops") and "Domain: Finance" not in g.items["A"]["description"]
run(g, "onedrive", "4. no changes", pushed=0, edits_applied=0)
g.edit("C", NOTES.replace(b"nightly", b"hourly"))
run(g, "onedrive", "5. content changed", downloaded=1)
assert b"hourly" in (mirror / "Runbooks/notes.md").read_bytes()
g.rename("B", "fx_rates_2026.csv")
g.delete("A")
run(g, "onedrive", "6. rename + delete", moved=1, removed=1)
assert (mirror / "fx_rates_2026.csv").exists() and not (mirror / "Runbooks/Close runbook.md").exists()
assert list((TMP / "removed").rglob("Close runbook.md")), "deleted files are moved aside, never deleted"
run(g, "onedrive", "7. no changes", downloaded=0, moved=0, removed=0, edits_applied=0, pushed=0)

# ======================================================================== SharePoint (KB_* columns, DriveX)
print("\nSharePoint — library synced to this machine (DriveX); metadata in KB_* columns")
drivex = use("drivex")
g = FakeGraph("KB", local=drivex)
g.add("OUT", "Other team", parent="LIBROOT")                       # outside the KB folder: must be ignored
g.add("X", "salary review.docx", parent="OUT", content=b"private")
g.add("F1", "Runbooks")
g.add("A", "Close runbook.md", "F1", RUNBOOK)
g.add("B", "fx_rates.csv", "R", RATES)
g.add("C", "notes.md", "F1", NOTES)
run(g, "sharepoint", "1. first sync (columns created)", downloaded=0, missing_local=0, pushed=3)
assert {c[0] for c in KB_COLUMNS} <= g.columns, "KB columns must be created"
assert g.items["A"]["fields"]["KB_Relevant"] in ("Y", "N", "Review") and not g.items["X"]["fields"], "file outside KB folder untouched"
assert row("Other team/salary review.docx") is None
run(g, "sharepoint", "2. no changes (own writes ignored)", edits_applied=0, pushed=0)
g.edit_fields("A", KB_Relevant="N", KB_Domain="Finance")             # someone flips the KB flag in SharePoint
run(g, "sharepoint", "3. KB Relevant flipped in SharePoint", edits_applied=1, edits_ignored=1, pushed=1)
r = row("Runbooks/Close runbook.md")
assert r["kb_relevant"] == "N" and json.loads(r["human_override"])["kb_relevant"] == "N"
assert g.items["A"]["fields"]["KB_Domain"] != "Finance", "invalid value replaced by the KB value"
run(g, "sharepoint", "4. no changes", pushed=0, edits_applied=0)
before = row("Runbooks/notes.md")["text_hash"]
g.edit("C", NOTES.replace(b"nightly", b"hourly"))
run(g, "sharepoint", "5. content changed (incremental rescan)", content_changed=1, downloaded=0)
assert row("Runbooks/notes.md")["text_hash"] != before, "changed file must be re-read"
g.add("D", "new spec.md", "R", b"# New spec\n\nB2 liabilities mapping.\n" * 10, sync_local=False)
run(g, "sharepoint", "6. new file not on this device yet", missing_local=1)
g.delete("B")
run(g, "sharepoint", "7. deleted in SharePoint", removed=1)
assert row("fx_rates.csv")["deleted"] == 1
run(g, "sharepoint", "8. no changes", content_changed=0, removed=0, edits_applied=0, pushed=0)

shutil.rmtree(TMP, ignore_errors=True)
print("\nOK: all remote sync checks passed (OneDrive and SharePoint)")
