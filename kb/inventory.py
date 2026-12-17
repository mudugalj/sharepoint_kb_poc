"""Stage 0 - inventory every file under the root (metadata only, no content read yet)."""
from __future__ import annotations

import hashlib
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from .config import SETTINGS
from .db import now

SCAN = SETTINGS["scan"]
SUPERSEDED_RX = [re.compile(p, re.I) for p in SCAN["superseded_patterns"]]
COPY_RX = [re.compile(p, re.I) for p in SCAN["copy_name_patterns"]]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def skip_reason(rel: str, path: Path, size: int) -> str | None:
    name = path.name
    ext = path.suffix.lower()
    if name.startswith("~$") or name.startswith(".~lock"):
        return "lock_file"
    if name.startswith("."):
        return "hidden_file"
    if size == 0:
        return "zero_byte"
    if ext in SCAN["skip_extensions"]:
        return "skip_extension"
    if size > SCAN["max_file_mb"] * 1024 * 1024:
        return "too_large"
    if ext in SCAN["binary_extensions"]:
        return "binary_media"
    return None


def is_superseded_path(rel: str) -> bool:
    return any(rx.search(rel) for rx in SUPERSEDED_RX)


def is_copy_name(name: str) -> bool:
    return any(rx.search(name) for rx in COPY_RX)


def walk(root: Path, onerror: Callable[[OSError], None] | None = None):
    skip_dirs = set(SCAN["skip_dirs"])
    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs and not d.startswith("."))
        for fn in sorted(filenames):
            yield Path(dirpath) / fn


def run_inventory(conn, root: Path, progress=None) -> dict:
    """Upsert one row per file. Returns ids of new/changed files and counts."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"Source root is missing or unavailable: {root}")
    seen, changed, new = set(), [], 0
    existing = {r["path"]: dict(r) for r in conn.execute(
        "SELECT id, path, size, mtime, content_hash, status FROM files WHERE prepared_from IS NULL")}
    walk_errors: list[OSError] = []
    files = list(walk(root, onerror=walk_errors.append))
    if walk_errors:
        first_error = walk_errors[0]
        location = f" at {first_error.filename}" if first_error.filename else ""
        additional = f" (+{len(walk_errors) - 1} more traversal errors)" if len(walk_errors) > 1 else ""
        raise OSError(
            f"Source traversal was incomplete{location}{additional}; refusing to mark unseen files as deleted."
        ) from first_error
    if progress is not None and hasattr(progress, "set_items"):
        progress.set_items([path.relative_to(root).as_posix() for path in files])
    elif progress is not None and hasattr(progress, "state"):
        progress.state["total"] = len(files)
    for i, path in enumerate(files):
        rel = path.relative_to(root).as_posix()
        started = time.perf_counter()
        if progress is not None and hasattr(progress, "file_started"):
            progress.file_started(rel, "filesystem inventory and change detection")
        outcome = "checked"
        try:
            if path.name == ".DS_Store":
                outcome = "ignored"
                continue
            st = path.stat()
            seen.add(rel)
            prev = existing.get(rel)
            if prev and prev["size"] == st.st_size and abs((prev["mtime"] or 0) - st.st_mtime) < 1e-6 and prev["status"] not in ("Inventoried", "Error"):
                conn.execute("UPDATE files SET deleted=0 WHERE id=?", (prev["id"],))
                outcome = "unchanged"
                continue
            reason = skip_reason(rel, path, st.st_size)
            digest = sha256(path) if st.st_size <= SCAN["max_file_mb"] * 1024 * 1024 else None
            if prev and prev["content_hash"] == digest and prev["status"] not in ("Inventoried", "Error"):
                conn.execute("UPDATE files SET size=?, mtime=?, deleted=0 WHERE id=?", (st.st_size, st.st_mtime, prev["id"]))
                outcome = "unchanged"
                continue
            folder = path.parent.relative_to(root).as_posix()
            values = dict(path=rel, name=path.name, ext=path.suffix.lower(), folder="" if folder == "." else folder,
                          size=st.st_size, mtime=st.st_mtime, content_hash=digest,
                          status="Skipped" if reason else "Inventoried", skip_reason=reason,
                          kb_relevant="N" if reason else None, scanned_at=now(), tagged_at=None)
            if reason:
                outcome = f"skipped: {reason}"
            if prev:
                sets = ", ".join(f"{k}=:{k}" for k in values)
                conn.execute(f"UPDATE files SET {sets}, deleted=0, error=NULL WHERE id=:id", {**values, "id": prev["id"]})
                if prev["content_hash"] != digest:
                    conn.execute(
                        "UPDATE prescan_recommendations SET status='stale', updated=? "
                        "WHERE file_id=? AND status NOT IN ('error','unsupported') AND source_hash<>?",
                        (now(), prev["id"], digest),
                    )
                changed.append(prev["id"])
                if not reason:
                    outcome = "changed"
            else:
                values["first_seen"] = now()
                cols = ", ".join(values)
                cur = conn.execute(f"INSERT INTO files({cols}) VALUES ({', '.join(':' + k for k in values)})", values)
                changed.append(cur.lastrowid)
                new += 1
                if not reason:
                    outcome = "new"
            if progress and i % 25 == 0:
                progress(f"Inventory {i + 1}/{len(files)}: {rel}")
        finally:
            if progress is not None and hasattr(progress, "file_done"):
                progress.file_done(rel, time.perf_counter() - started, outcome, persist=False,
                                   method="filesystem inventory and change detection")
            elif progress is not None and hasattr(progress, "step"):
                progress.step()
    gone = [p for p in existing if p not in seen]
    for p in gone:
        source_id = existing[p]["id"]
        conn.execute("UPDATE files SET deleted=1 WHERE id=?", (source_id,))
        conn.execute(
            "UPDATE prescan_recommendations SET status='stale', updated=? "
            "WHERE file_id=? AND status NOT IN ('error','unsupported')",
            (now(), source_id),
        )
    conn.commit()
    return {"files_seen": len(seen), "new": new, "changed": len(changed) - new, "deleted": len(gone), "changed_ids": changed}
