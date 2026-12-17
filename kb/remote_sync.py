"""Sync between the KB and its remote (personal OneDrive or an org SharePoint library).

SQLite is the master copy of the metadata; the remote shows a copy people can see and correct
(OneDrive: each file's Description; SharePoint: KB_* library columns).

One run (= one incremental rescan when a remote is configured):
 1. Delta query: what changed remotely since the last run (first run lists everything).
 2. Files:
    - onedrive: changed files are downloaded into source.root; renames/moves applied; deleted files moved to data/removed/.
    - sharepoint: source.root is the library synced by the OneDrive client (DriveX), so files are not touched;
      files listed remotely but not on this device yet are reported (or downloaded if download_missing: true).
 3. Incremental scan: only new/changed files are extracted, tagged and indexed; deleted ones leave the KB.
 4. Pull: metadata edited remotely (Description lines / KB_* columns, e.g. the KB Relevant flag) becomes a reviewer
    override, validated against the taxonomy (invalid values are ignored and logged).
 5. Push: files whose KB metadata differs from the remote copy are updated (batched, throttling-aware).
Our own writes change the item's eTag but not its cTag and are recognised by hash, so the sync never loops.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from .config import DOC_TYPES, DOMAINS, ORIGINS, PROJECTS, SETTINGS, remote_mode, resolve, source_root
from .db import connect, init_db, now

JOB_LOCK = threading.Lock()          # one scan or sync at a time (shared with the server's scan endpoint)
STATE: dict = {"running": False, "phase": "", "message": "", "last": None, "error": None, "last_ok": None}


def rcfg() -> dict:
    return SETTINGS.get("remote", {}) or {}


# ------------------------------------------------------------------ validation of remote edits

def _canon(value: str, allowed: list[str]) -> str | None:
    v = value.strip().lower()
    return next((a for a in allowed if a.lower() == v), None)


def validate_edit(fields: dict) -> tuple[dict, list[str]]:
    ok, bad = {}, []
    for k, v in fields.items():
        if not v:
            continue
        if k == "kb_relevant":
            c = _canon(v, ["Y", "N", "Review"])
        elif k == "primary_domain":
            c = _canon(v, DOMAINS + ["None"])
        elif k == "doc_type":
            c = _canon(v, DOC_TYPES)
        elif k == "origin":
            c = _canon(v, list(ORIGINS))
        else:  # project: map synonyms to the canonical name, keep free text otherwise
            c = next((p for p, d in PROJECTS.items()
                      if v.lower() in [p.lower()] + [s.lower() for s in (d or {}).get("synonyms", [])]), v.strip())
        if c:
            ok[k] = c
        else:
            bad.append(f"{k}='{v}' is not in the taxonomy")
    return ok, bad


# ------------------------------------------------------------------ helpers

def _state_get(conn, key):
    r = conn.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return r["value"] if r else None


def _state_set(conn, key, value):
    conn.execute("INSERT INTO sync_state(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def _sha1(p: Path) -> str:
    h = hashlib.sha1()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest().upper()


def _paths(conn, root_id: str) -> dict[str, str]:
    """Path (relative to the synced folder) of every live item under it, built from parent ids
    (delta responses do not carry paths)."""
    items = {r["id"]: (r["parent_id"], r["name"]) for r in conn.execute("SELECT id, parent_id, name FROM remote_items")}
    memo: dict[str, str | None] = {root_id: ""}

    def path(i, depth=0):
        if i in memo:
            return memo[i]
        if i not in items or depth > 64:
            memo[i] = None
            return None
        parent, name = items[i]
        pp = path(parent, depth + 1)
        memo[i] = None if pp is None else (f"{pp}/{name}" if pp else name)
        return memo[i]

    return {i: p for i in items if (p := path(i))}


def _skip(name: str) -> bool:
    return name.startswith(".") or name.startswith("~$") or name.endswith(".kbpart")


def file_tags(conn, file_id: int) -> dict[str, list[str]]:
    tags: dict[str, list[str]] = {}
    for r in conn.execute("SELECT tag_type, value FROM file_tags WHERE file_id=? ORDER BY tag_type, value", (file_id,)):
        tags.setdefault(r["tag_type"], []).append(r["value"])
    tags["identifier_top"] = [r["identifier"] for r in conn.execute(
        "SELECT identifier FROM file_identifiers WHERE file_id=? ORDER BY in_name DESC, hits DESC LIMIT 20", (file_id,))]
    return tags


def _backend(graph=None, mode=None):
    from .graph import Graph
    from .remote_backends import make_backend
    return make_backend(graph or Graph(), mode or remote_mode())


# ------------------------------------------------------------------ sync

def sync(graph=None, full: bool = False, progress=None, push: bool = True, mode: str | None = None,
         force_retag: bool = False, force_reextract: bool = False) -> dict:
    """One sync run = poll the remote + incremental rescan + pull edits + push metadata.
    `graph` defaults to the real Microsoft Graph client (tests pass a fake)."""
    from . import tagger
    from .indexer import build_index
    from .scan import Progress, run_scan

    be = _backend(graph, mode)
    progress = progress or Progress()
    init_db()
    conn = connect()
    t0 = time.time()
    st = {"mode": be.kind, "listed": 0, "content_changed": 0, "downloaded": 0, "unchanged_content": 0, "missing_local": 0,
          "moved": 0, "removed": 0, "meta_changed": 0, "edits_applied": 0, "edits_ignored": 0, "pushed": 0, "push_failed": 0,
          "scan": None}
    run = int(time.time())
    log = lambda action, path, detail="": conn.execute(
        "INSERT INTO sync_log(ts,run,action,path,detail) VALUES (?,?,?,?,?)", (now(), run, action, path, detail))
    STATE.update(running=True, phase=f"Poll {be.kind} for changes", message="", error=None)
    progress(f"== Poll {be.kind} for changes")
    try:
        be.prepare()
        mirror = source_root()
        root_id = be.root_id()
        key = f"delta:{be.kind}:{root_id}"
        url = (None if full else _state_get(conn, key)) or be.delta_start(root_id)
        if full:
            conn.execute("DELETE FROM remote_items")
        before = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM remote_items")}
        content_changed, meta_changed, deleted = set(), set(), set()
        delta_link = None
        while url:
            try:
                page = be.page(url)
            except Exception as e:  # 410 Gone: the delta token expired -> list everything again
                if getattr(getattr(e, "response", None), "status_code", None) == 410:
                    url = be.delta_start(root_id)
                    continue
                raise
            for it in page.get("value", []):
                iid = it["id"]
                if iid == root_id:
                    continue
                if "deleted" in it:
                    deleted.add(iid)
                    continue
                st["listed"] += 1
                is_folder = "folder" in it
                prev = before.get(iid)
                fh = (it.get("file") or {}).get("hashes") or {}
                conn.execute(
                    "INSERT INTO remote_items(id,parent_id,name,is_folder,ctag,etag,sha1,size,web_url,modified,meta_raw) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET parent_id=excluded.parent_id, name=excluded.name, "
                    "is_folder=excluded.is_folder, ctag=excluded.ctag, etag=excluded.etag, sha1=excluded.sha1, size=excluded.size, "
                    "web_url=excluded.web_url, modified=excluded.modified, meta_raw=COALESCE(excluded.meta_raw, remote_items.meta_raw)",
                    (iid, (it.get("parentReference") or {}).get("id"), it.get("name"), int(is_folder), it.get("cTag"),
                     it.get("eTag"), fh.get("sha1Hash"), it.get("size"), it.get("webUrl"), it.get("lastModifiedDateTime"),
                     be.raw_from_delta(it)))
                if is_folder:
                    continue
                if not prev or prev["ctag"] != it.get("cTag"):
                    content_changed.add(iid)
                elif prev["etag"] != it.get("eTag"):
                    meta_changed.add(iid)
            url = page.get("@odata.nextLink")
            delta_link = page.get("@odata.deltaLink") or delta_link
        conn.commit()
        progress(f"{be.kind}: {st['listed']} items listed, {len(content_changed)} new/changed, {len(meta_changed)} metadata-only changes, {len(deleted)} deleted")

        # ---- files
        STATE.update(phase="Update local files" if be.downloads else "Check local copies")
        removed_dir = resolve(rcfg().get("removed_dir", "data/removed")) / datetime.now().strftime("%Y%m%d_%H%M%S")
        for iid in deleted:
            row = conn.execute("SELECT local_path, is_folder FROM remote_items WHERE id=?", (iid,)).fetchone()
            if row and row["local_path"] and not row["is_folder"]:
                if be.downloads:
                    src = mirror / row["local_path"]
                    if src.exists():
                        dst = removed_dir / row["local_path"]
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src), str(dst))
                        log("removed", row["local_path"], f"deleted remotely; local copy moved to {dst}")
                else:
                    log("removed", row["local_path"], "deleted in SharePoint; it leaves the KB once the sync client removes it locally")
                st["removed"] += 1
            conn.execute("DELETE FROM remote_items WHERE id=?", (iid,))
        paths = _paths(conn, root_id)
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM remote_items WHERE is_folder=0")}
        for iid, rel in paths.items():
            r = rows.get(iid)
            if not r or _skip(r["name"]):
                continue
            target = mirror / rel
            if iid in content_changed:
                st["content_changed"] += 1
            if be.downloads:
                if r["local_path"] and r["local_path"] != rel and (mirror / r["local_path"]).exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(mirror / r["local_path"]), str(target))
                    st["moved"] += 1
                    log("moved", rel, f"renamed/moved remotely (was {r['local_path']})")
                if iid in content_changed or not target.exists():
                    if target.exists() and r["sha1"] and _sha1(target) == r["sha1"].upper():
                        st["unchanged_content"] += 1          # local copy already identical
                    else:
                        be.download(iid, target)
                        st["downloaded"] += 1
                        log("downloaded", rel, "new file" if not before.get(iid) else "content changed remotely")
            else:
                if r["local_path"] and r["local_path"] != rel:
                    st["moved"] += 1
                    log("moved", rel, f"renamed/moved in SharePoint (was {r['local_path']})")
                if not target.exists():
                    st["missing_local"] += 1
                    if iid in content_changed:
                        log("not_local", rel, "in SharePoint but not on this device yet (sync client); scanned once it arrives")
                elif iid in content_changed and before.get(iid):
                    log("changed", rel, "content changed in SharePoint")
            conn.execute("UPDATE remote_items SET local_path=?, synced_at=? WHERE id=?", (rel, now(), iid))
        if delta_link:
            _state_set(conn, key, delta_link)
        conn.commit()

        # ---- incremental rescan (unchanged files are skipped by content hash)
        if (not be.downloads) or st["downloaded"] or st["moved"] or st["removed"] or force_retag or force_reextract \
                or not conn.execute("SELECT 1 FROM files LIMIT 1").fetchone():
            STATE.update(phase="Scan new/changed files")
            conn.close()
            res = run_scan(progress=progress, force_retag=force_retag, force_reextract=force_reextract)
            progress.state["running"] = True    # the sync continues after the scan
            conn = connect()
            st["scan"] = (res or {}).get("inventory")
        conn.execute("UPDATE remote_items SET file_id=(SELECT f.id FROM files f WHERE f.path=remote_items.local_path AND f.deleted=0) "
                     "WHERE is_folder=0")
        conn.commit()

        # ---- pull: remote metadata edits become reviewer overrides
        STATE.update(phase="Pull metadata edits")
        need = [i for i in (meta_changed | content_changed) if i in rows and before.get(i)]
        for iid in need:   # delta may not carry the metadata: read it for items that changed
            try:
                conn.execute("UPDATE remote_items SET meta_raw=? WHERE id=?", (be.read_raw(iid), iid))
            except Exception as e:
                log("error", rows[iid]["local_path"] or iid, f"could not read metadata: {e}")
        reindex = False
        for r in conn.execute("SELECT * FROM remote_items WHERE is_folder=0 AND file_id IS NOT NULL").fetchall():
            st["meta_changed"] += r["id"] in meta_changed
            fields, h = be.parse(r["meta_raw"])
            if fields is None:
                if r["desc_hash"]:   # someone cleared the KB metadata: write it again
                    conn.execute("UPDATE remote_items SET desc_hash=NULL WHERE id=?", (r["id"],))
                continue
            if r["desc_hash"] and h == r["desc_hash"]:
                continue             # our own write (or already accepted)
            if not r["desc_hash"] and r["id"] not in meta_changed:
                continue             # first sync: nothing to pull yet
            ok, bad = validate_edit(fields)
            changed = tagger.set_override(conn, r["file_id"], ok) if ok else {}
            if changed:
                st["edits_applied"] += 1
                reindex = True
                log("edit_applied", r["local_path"], f"edited in {be.kind}: " + ", ".join(f"{k}={v}" for k, v in changed.items()))
            for b in bad:
                st["edits_ignored"] += 1
                log("edit_ignored", r["local_path"], b)
            conn.execute("UPDATE remote_items SET desc_hash=NULL WHERE id=?", (r["id"],))  # re-push the canonical values
        if reindex:
            build_index(conn)
        conn.commit()

        # ---- push
        if push:
            st.update(push_files(conn, be, log))
        conn.commit()
        st["seconds"] = round(time.time() - t0, 1)
        log("sync", "", json.dumps(st))
        conn.commit()
        msg = (f"Synced with {be.kind} in {st['seconds']}s: {st['content_changed']} new/changed, {st['moved']} moved, "
               f"{st['removed']} removed, {st['edits_applied']} edits pulled, {st['pushed']} files' metadata written"
               + (f", {st['missing_local']} not on this device yet" if st["missing_local"] else ""))
        STATE.update(last=st, last_ok=now(), phase="Done", message=msg)
        progress(msg)
        return st
    except Exception as e:
        STATE.update(error=f"{type(e).__name__}: {e}")
        progress(f"SYNC ERROR: {type(e).__name__}: {e}")
        try:
            log("error", "", f"{type(e).__name__}: {e}")
            conn.commit()
        except Exception:
            pass
        raise
    finally:
        STATE["running"] = False
        progress.state["running"] = False
        conn.close()


def push_files(conn, be, log, file_ids: list[int] | None = None) -> dict:
    q = ("SELECT r.id AS rid, r.meta_raw, r.desc_hash, r.local_path, f.* FROM remote_items r JOIN files f ON f.id=r.file_id "
         "WHERE r.is_folder=0 AND f.deleted=0")
    args: list = []
    if file_ids:
        q += f" AND f.id IN ({','.join('?' * len(file_ids))})"
        args = file_ids
    updates, hashes, paths = {}, {}, {}
    for r in conn.execute(q, args).fetchall():
        payload, h = be.render(r, file_tags(conn, r["id"]), r["meta_raw"])
        if h == r["desc_hash"]:
            continue
        updates[r["rid"]], hashes[r["rid"]], paths[r["rid"]] = payload, h, r["local_path"]
    out = {"pushed": 0, "push_failed": 0}
    if not updates:
        return out
    STATE.update(phase=f"Write metadata to {be.kind} ({len(updates)} files)")
    res = be.write(updates)
    for rid in updates:
        r = res.get(rid) or {"ok": False, "status": None}
        if r["ok"]:
            out["pushed"] += 1
            conn.execute("UPDATE remote_items SET meta_raw=?, desc_hash=?, etag=COALESCE(?, etag), pushed_at=? WHERE id=?",
                         (r["raw"], hashes[rid], r.get("etag"), now(), rid))
        else:
            out["push_failed"] += 1
            log("error", paths[rid], f"could not write metadata (HTTP {r.get('status')})")
    return out


def push_now(file_ids: list[int]) -> dict:
    """Write metadata for a few files right away (after an override in the app)."""
    if not JOB_LOCK.acquire(blocking=False):
        return {"queued": True}   # a sync is running; it pushes at its end
    conn = connect()
    try:
        run = int(time.time())
        log = lambda action, path, detail="": conn.execute(
            "INSERT INTO sync_log(ts,run,action,path,detail) VALUES (?,?,?,?,?)", (now(), run, action, path, detail))
        out = push_files(conn, _backend(), log, file_ids)
        conn.commit()
        return out
    finally:
        conn.close()
        JOB_LOCK.release()


def status(conn) -> dict:
    r = conn.execute("SELECT COUNT(*) AS items, SUM(file_id IS NOT NULL) AS linked, SUM(desc_hash IS NOT NULL) AS with_metadata, "
                     "MAX(synced_at) AS last_synced FROM remote_items WHERE is_folder=0").fetchone()
    return dict(r)
