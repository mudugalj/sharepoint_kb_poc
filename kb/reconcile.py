"""Read-only comparison of the configured source folder with its indexed file records."""
from __future__ import annotations

import os
from pathlib import Path

from .db import now
from .inventory import walk

DETAIL_LIMIT = 100


def reconcile_source(conn, root: Path, detail_limit: int = DETAIL_LIMIT) -> dict:
    """Compare source paths and basic file stats with the DB without changing either."""
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"source folder is missing or unavailable: {root}")

    blocked_paths: list[Path] = []
    errors: list[dict] = []

    def record_walk_error(error: OSError) -> None:
        raw_path = Path(error.filename) if error.filename else root
        error_path = Path(os.path.abspath(raw_path if raw_path.is_absolute() else root / raw_path))
        blocked_paths.append(error_path)
        try:
            relative = error_path.relative_to(root).as_posix() or "."
        except ValueError:
            relative = "."
        errors.append({"path": relative, "error": type(error).__name__})

    current: dict[str, dict] = {}
    for path in walk(root, onerror=record_walk_error):
        if path.name == ".DS_Store":
            continue
        relative = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
        except OSError as error:
            record_walk_error(error)
            continue
        current[relative] = {"size": stat.st_size, "mtime": stat.st_mtime}

    database_rows = [
        dict(row)
        for row in conn.execute(
            "SELECT id, path, size, mtime, status, kb_relevant, primary_domain, doc_type, deleted "
            "FROM files WHERE prepared_from IS NULL"
        )
    ]
    database_by_path = {row["path"]: row for row in database_rows}
    active_rows = {row["path"]: row for row in database_rows if not row["deleted"]}

    new_files: list[dict] = []
    missing_files: list[dict] = []
    changed_files: list[dict] = []
    needs_processing: dict[str, dict] = {}
    metadata_review: list[dict] = []
    metadata_incomplete: list[dict] = []
    skipped_files: list[dict] = []
    unverified_files: list[dict] = []

    for relative, source in current.items():
        record = database_by_path.get(relative)
        if record is None or record["deleted"]:
            item = {"path": relative, "status": "Not in knowledge base"}
            new_files.append(item)
            needs_processing[relative] = item
            continue

        changes = []
        if record["size"] != source["size"]:
            changes.append("size")
        if record["mtime"] is None or abs(record["mtime"] - source["mtime"]) >= 1e-6:
            changes.append("modified time")
        if changes:
            item = {"path": relative, "status": record["status"], "changed_fields": changes}
            changed_files.append(item)
            needs_processing[relative] = item

        if record["status"] == "Skipped":
            skipped_files.append({"path": relative, "status": record["status"]})
        elif record["status"] != "Indexed" and not (
            record["status"] == "Tagged" and record["kb_relevant"] == "N"
        ):
            item = {"path": relative, "status": record["status"] or "Unknown"}
            needs_processing.setdefault(relative, item)

        if record["kb_relevant"] == "Review":
            metadata_review.append({"path": relative, "status": record["status"]})
        elif (record["status"] == "Indexed" and record["kb_relevant"] == "Y"
              and (not record["primary_domain"] or not record["doc_type"])):
            metadata_incomplete.append({"path": relative, "status": record["status"]})

    for relative, record in active_rows.items():
        if relative in current:
            continue
        absolute_path = root / relative
        if any(absolute_path == blocked or blocked in absolute_path.parents for blocked in blocked_paths):
            unverified_files.append({"path": relative, "status": record["status"]})
        else:
            missing_files.append({"path": relative, "status": record["status"]})

    categories = {
        "new": new_files,
        "missing": missing_files,
        "changed": changed_files,
        "needs_processing": list(needs_processing.values()),
        "metadata_review": metadata_review,
        "metadata_incomplete": metadata_incomplete,
        "skipped": skipped_files,
        "unverified": unverified_files,
    }
    limit = max(0, detail_limit)
    return {
        "root": str(root),
        "checked_at": now(),
        "complete": not errors,
        "comparison": (
            "Read-only comparison of relative paths, file sizes, modified times, and saved processing/tag status. "
            "It does not read file contents, calculate hashes, run extraction/tagging, or query SharePoint."
        ),
        "counts": {
            "source_files": len(current),
            "database_files": len(active_rows),
            **{name: len(items) for name, items in categories.items()},
        },
        "details": {name: items[:limit] for name, items in categories.items()},
        "truncated": {name: max(0, len(items) - limit) for name, items in categories.items()},
        "errors": errors[:limit],
        "errors_truncated": max(0, len(errors) - limit),
    }
