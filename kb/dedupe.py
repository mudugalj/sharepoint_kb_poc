"""File-level duplicate and version handling.

- Exact duplicates (same SHA-256): one canonical file stays; the rest get duplicate_of and N.
- Older versions: files whose names differ only by version / (old) / draft markers; the highest version wins.
- Snapshots: files under history/, archive/, timestamp folders are superseded by the same-named live file.
Chunk- and table-level duplicates are removed at index time (indexer.py).
"""
from __future__ import annotations

import re
from collections import defaultdict

from .inventory import is_copy_name, is_superseded_path

VERSION_RX = re.compile(r"(?i)[\s_\-]*\bv(\d+(?:\.\d+)*)\b")
NOISE_RX = re.compile(r"(?i)[\s_\-]*(\(old\)|\bold\b|\bdraft\b|\bfinal\b|\bcopy of\b|\(\d+\))")


def base_name(name: str) -> tuple[str, tuple]:
    stem, _, ext = name.rpartition(".")
    m = VERSION_RX.search(stem)
    ver = tuple(int(x) for x in m.group(1).split(".")) if m else ()
    b = VERSION_RX.sub("", stem)
    b = NOISE_RX.sub("", b)
    b = re.sub(r"[\s_\-]+", " ", b).strip().lower()
    return f"{b}.{ext.lower()}", ver


def _canonical_key(f: dict):
    p = f["path"].lower()
    return (is_superseded_path(f["path"]), is_copy_name(f["name"]), "shared" in p, p.count("/"), len(p), f["id"])


def run_dedupe(conn) -> dict:
    files = [dict(r) for r in conn.execute(
        "SELECT id, path, name, content_hash, mtime FROM files WHERE deleted=0 AND status NOT IN ('Skipped','Error')")]
    conn.execute("UPDATE files SET duplicate_of=NULL, superseded_by=NULL WHERE deleted=0")
    conn.execute("DELETE FROM relations WHERE rel IN ('duplicate_of','supersedes')")
    dup = sup = 0

    by_hash = defaultdict(list)
    for f in files:
        if f["content_hash"]:
            by_hash[f["content_hash"]].append(f)
    dups = set()
    for group in by_hash.values():
        if len(group) < 2:
            continue
        group.sort(key=_canonical_key)
        keep = group[0]
        for other in group[1:]:
            conn.execute("UPDATE files SET duplicate_of=? WHERE id=?", (keep["id"], other["id"]))
            conn.execute("INSERT OR IGNORE INTO relations(src,dst,rel,detail) VALUES (?,?,?,?)",
                         (other["id"], keep["id"], "duplicate_of", "identical content (SHA-256)"))
            dups.add(other["id"])
            dup += 1

    live = [f for f in files if f["id"] not in dups]
    by_base = defaultdict(list)
    for f in live:
        b, ver = base_name(f["name"])
        f["_ver"] = ver
        by_base[b].append(f)
    for group in by_base.values():
        if len(group) < 2:
            continue
        current = [f for f in group if not is_superseded_path(f["path"])]
        if not current:
            continue
        newest = max(current, key=lambda f: (f["_ver"], f["mtime"] or 0))
        for f in group:
            if f is newest:
                continue
            older_version = f["_ver"] and newest["_ver"] and f["_ver"] < newest["_ver"]
            snapshot = is_superseded_path(f["path"])
            if older_version or snapshot:
                why = f"older version v{'.'.join(map(str, f['_ver']))}" if older_version else "snapshot in history/archive folder"
                conn.execute("UPDATE files SET superseded_by=? WHERE id=?", (newest["id"], f["id"]))
                conn.execute("INSERT OR IGNORE INTO relations(src,dst,rel,detail) VALUES (?,?,?,?)",
                             (newest["id"], f["id"], "supersedes", why))
                sup += 1
    conn.commit()
    return {"exact_duplicates": dup, "superseded": sup}
