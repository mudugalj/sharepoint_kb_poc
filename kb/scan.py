"""Scan pipeline: inventory -> extract (hierarchy) -> identifiers -> dedupe -> tag -> link -> index -> report."""
from __future__ import annotations

import csv
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import chunker, dedupe, identifiers, indexer, quality, tagger
from .code_graph import LANGUAGES
from .config import MODELS, SETTINGS, llm_enabled, resolve, source_root
from .db import connect, init_db, now, text_hash
from .extract import extract
from .graphify_integration import (
    extract_code_lineage,
    graphify_output_dir,
    remove_graphify_section,
    replace_graphify_section,
)
from .inventory import is_superseded_path, run_inventory


def fmt_secs(s: float | None) -> str:
    if s is None:
        return "?"
    s = int(s)
    return f"{s // 3600}h{s % 3600 // 60:02d}m" if s >= 3600 else f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


class Progress:
    """Scan/sync progress: phase, done/total, elapsed and estimated time left (shown in the UI and the CLI)."""

    def __init__(self, sink=None, tick_seconds: float = 5.0, log_dir: Path | None = None):
        self.state = {"running": False, "phase": "", "done": 0, "total": 0, "message": "", "log": [], "result": None,
                      "started": None, "elapsed_s": 0, "phase_elapsed_s": 0, "eta_s": None, "timings": {},
                      "folder_progress": [], "folder_count": 0, "folder_phase": None, "current_item": None,
                      "recent_file_timings": [], "file_timings": [], "activity": [], "activity_seq": 0,
                      "log_file": None, "methods": {}, "tag_model": None, "llm_enabled": False,
                      "llm_totals": {"calls": 0, "cache_hits": 0, "failed_calls": 0, "input_tokens": 0,
                                     "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
                                     "cost_usd": 0.0}}
        self.sink = sink
        self.tick = tick_seconds
        self.log_dir = Path(log_dir) if log_dir is not None else resolve(SETTINGS.get("scan_log_dir", "logs/scans"))
        self._t0 = self._p0 = self._last = time.time()
        self._file_seconds: dict[str, float] = {}
        self._journal = None
        self._journal_lock = threading.Lock()
        self._scan_id = None
        self._item_folders: dict[str, list[str]] = {}
        self._folder_totals: dict[str, int] = {}
        self._folder_done: dict[str, int] = {}
        self._folder_activity: dict[str, int] = {}
        self._activity = 0

    def __call__(self, msg: str):
        self.state["message"] = msg
        self.state["log"] = (self.state["log"] + [msg])[-300:]
        if self._journal is not None:
            self.record_event("message", stage=self.state.get("phase"), message=msg)
        if self.sink:
            self.sink(msg)

    def record_event(self, event: str, **fields):
        with self._journal_lock:
            sequence = self.state["activity_seq"] + 1
            item = {"seq": sequence, "timestamp": now(), "scan_id": self._scan_id, "event": event, **fields}
            self.state["activity_seq"] = sequence
            self.state["activity"] = (self.state["activity"] + [item])[-300:]
            if self._journal is not None:
                self._journal.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
                self._journal.flush()
            return item

    def _close_phase(self):
        ph = self.state.get("phase")
        if ph:
            self.state["timings"][ph] = {"seconds": round(time.time() - self._p0, 1), "items": self.state["done"]}

    def start(self):
        if self._journal is not None:
            self._journal.close()
        self._t0 = time.time()
        self._scan_id = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_{uuid.uuid4().hex[:8]}"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.log_dir / f"scan_{self._scan_id}.jsonl"
        self._journal = log_path.open("a", encoding="utf-8")
        self.state.update(running=True, started=now(), timings={}, phase="", done=0, total=0, eta_s=None,
                          folder_progress=[], folder_count=0, folder_phase=None, current_item=None,
                          recent_file_timings=[], file_timings=[], activity=[], activity_seq=0,
                          log_file=log_path.name,
                          llm_totals={"calls": 0, "cache_hits": 0, "failed_calls": 0, "input_tokens": 0,
                                      "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
                                      "cost_usd": 0.0})
        self._file_seconds = {}
        self._item_folders = {}
        self._folder_totals = {}
        self._folder_done = {}
        self._folder_activity = {}
        self._activity = 0
        methods = {
            "inventory": "filesystem walk and change detection",
            "extraction": "native format extractors; Tree-sitter AST for supported source code",
            "metadata_tagging": "deterministic rules plus Claude when configured",
            "graphify": "local Graphify AST for eligible code files; no model calls"
            if (SETTINGS.get("graphify") or {}).get("enabled", True) else "disabled in config/settings.yaml",
            "question_lineage": "Graphify graph over metadata tags, file hierarchy, and retrieved evidence"
            if (SETTINGS.get("graphify") or {}).get("enabled", True) else "disabled in config/settings.yaml",
            "vector_embeddings": "not used",
            "semantic_retrieval": "not used during scanning",
        }
        self.state["methods"] = methods
        self.state["tag_model"] = MODELS["tagger"]["model"] if llm_enabled() else None
        self.state["llm_enabled"] = llm_enabled()
        self.record_event(
            "scan_started", stage="scan",
            methods=methods,
            model=MODELS["tagger"]["model"] if llm_enabled() else None,
            llm_enabled=llm_enabled(),
        )

    def phase(self, name: str, total: int = 0, paths: list[str] | None = None):
        self._close_phase()
        self._p0 = time.time()
        self.state.update(phase=name, done=0, total=total, eta_s=None, phase_elapsed_s=0)
        self._item_folders = {}
        self._folder_totals = {}
        self._folder_done = {}
        self._folder_activity = {}
        self.state["current_item"] = None
        if paths:
            self.set_items(paths)
            self.state["folder_phase"] = name
        elif paths is not None and not self.state["folder_progress"]:
            self.set_items(paths)
            self.state["folder_phase"] = name
        self.record_event("phase_started", stage=name, total=total)
        self(f"== {name}" + (f" ({total} items)" if total else ""))

    def set_items(self, paths: list[str]):
        if self.state.get("phase"):
            self.state["folder_phase"] = self.state["phase"]
        self._item_folders = {}
        self._folder_totals = {}
        self._folder_done = {}
        self._folder_activity = {}
        for path in paths:
            parts = Path(path).parts[:-1]
            folders = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)] or ["."]
            self._item_folders[path] = folders
            for folder in folders:
                self._folder_totals[folder] = self._folder_totals.get(folder, 0) + 1
                self._folder_done.setdefault(folder, 0)
        self.state["total"] = len(paths)
        self._refresh_folders()

    def _refresh_folders(self):
        folders = sorted(
            self._folder_totals,
            key=lambda folder: (self._folder_activity.get(folder, -1), folder),
            reverse=True,
        )
        self.state["folder_count"] = len(folders)
        self.state["folder_progress"] = [
            {"path": folder, "done": self._folder_done[folder], "total": self._folder_totals[folder],
             "complete": self._folder_done[folder] == self._folder_totals[folder]}
            for folder in folders[:50]
        ]

    def file_started(self, path: str, method: str, details: dict | None = None):
        self.state["current_item"] = path
        self.record_event(
            "file_stage_started", file=path, stage=self.state["phase"], method=method,
            status="running", details=details or {},
        )

    def file_done(self, path: str, seconds: float, outcome: str, persist: bool = True,
                  method: str | None = None, details: dict | None = None):
        seconds = max(0, seconds)
        total_seconds = self._file_seconds.get(path, 0.0) + seconds
        self._file_seconds[path] = total_seconds
        phase = self.state["phase"]
        item = {"path": path, "phase": phase, "seconds": round(seconds, 3), "outcome": outcome}
        self.state["current_item"] = path
        self.state["recent_file_timings"] = (self.state["recent_file_timings"] + [item])[-12:]
        if persist:
            self.state["file_timings"].append(item)
        self._activity += 1
        for folder in self._item_folders.get(path, ["."]):
            self._folder_done[folder] = self._folder_done.get(folder, 0) + 1
            self._folder_activity[folder] = self._activity
        self._refresh_folders()
        usage = (details or {}).get("llm")
        if phase.startswith("Tag ") and usage:
            totals = self.state["llm_totals"]
            totals["calls"] += int(bool(usage.get("api_call")))
            totals["cache_hits"] += int(bool(usage.get("cache_hit")))
            totals["failed_calls"] += int(usage.get("status") == "failed")
            for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
                totals[key] += int(usage.get(key, 0) or 0)
            totals["cost_usd"] = round(totals["cost_usd"] + float(usage.get("cost_usd", 0) or 0), 8)
        self.record_event(
            "file_stage_completed", file=path, stage=phase, method=method or phase.lower(),
            status=outcome, seconds=round(seconds, 3),
            cumulative_processing_seconds=round(total_seconds, 3), details=details or {},
        )
        self.step()

    def batch_file_done(self, path: str, outcome: str, method: str, details: dict | None = None):
        """Track per-file completion for a shared batch whose runtime is measured as a whole."""
        self.state["current_item"] = path
        self._activity += 1
        for folder in self._item_folders.get(path, ["."]):
            self._folder_done[folder] = self._folder_done.get(folder, 0) + 1
            self._folder_activity[folder] = self._activity
        self._refresh_folders()
        self.record_event(
            "graphify_file_completed", file=path, stage=self.state["phase"], method=method,
            status=outcome, details=details or {},
        )
        self.step()

    def step(self, n=1):
        st = self.state
        st["done"] += n
        t = time.time()
        st["elapsed_s"] = round(t - self._t0, 1)
        st["phase_elapsed_s"] = round(t - self._p0, 1)
        if st["total"] and st["done"]:
            st["eta_s"] = round((t - self._p0) / st["done"] * max(0, st["total"] - st["done"]), 1)
        if self.sink and t - self._last >= self.tick and st["total"]:
            self._last = t
            self.sink(f"   [{st['phase']}] {st['done']}/{st['total']} · {fmt_secs(st['phase_elapsed_s'])} elapsed · "
                      f"~{fmt_secs(st['eta_s'])} left in this phase · total {fmt_secs(st['elapsed_s'])}")

    def finish(self):
        self._close_phase()
        self.state.update(elapsed_s=round(time.time() - self._t0, 1), eta_s=0)

    def close(self, status: str):
        if self._journal is None:
            return
        self.record_event("scan_finished", stage="scan", status=status,
                          elapsed_seconds=round(time.time() - self._t0, 1))
        with self._journal_lock:
            self._journal.close()
            self._journal = None


def estimate(conn) -> dict:
    """Rough tagging cost before any Claude call (Stage 0)."""
    cfg = MODELS["tagger"]
    price = MODELS["pricing"].get(cfg["model"], {"input": 0, "output": 0})
    todo = conn.execute("SELECT COUNT(*), COALESCE(SUM(MIN(size, ?)),0) FROM files WHERE deleted=0 AND status='Inventoried'",
                        (SETTINGS["extract"]["tag_sample_chars"],)).fetchone()
    n, chars = todo[0], todo[1]
    in_tok = int(chars / 3.5) + n * 2500
    out_tok = n * 600
    # time: seconds per file measured on earlier scans (defaults until a scan has run)
    per = {"Extract": 0.3, "Tag": 1.2, "Index": 0.15}
    for (st,) in conn.execute("SELECT stats FROM scans ORDER BY id DESC LIMIT 5"):
        for ph, t in (json.loads(st).get("timings") or {}).items():
            key = next((k for k in per if ph.startswith(k)), None)
            if key and t.get("items", 0) >= 10 and key not in per.get("_seen", []):
                per[key] = t["seconds"] / t["items"]
                per.setdefault("_seen", []).append(key)
    per.pop("_seen", None)
    to_read = conn.execute("SELECT COUNT(*) FROM files WHERE deleted=0 AND status='Inventoried'").fetchone()[0]
    secs = to_read * (per["Extract"] + per["Index"]) + n * per["Tag"] * (1 if llm_enabled() else 0.05)
    return {"files_to_tag": n, "est_input_tokens": in_tok, "est_output_tokens": out_tok,
            "est_cost_usd": round((in_tok * price["input"] + out_tok * price["output"]) / 1e6, 2), "model": cfg["model"],
            "est_seconds": round(secs), "est_time": fmt_secs(secs), "seconds_per_file": {k: round(v, 2) for k, v in per.items()}}


def scan_assessment(conn, action: str) -> dict:
    """Estimate the local work for a selected scan action without starting it."""
    if action not in {"incremental", "retag", "reextract"}:
        raise ValueError(f"unsupported scan action: {action}")

    llm = llm_enabled()
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(files)")}
    source_only = " AND prepared_from IS NULL" if "prepared_from" in columns else ""
    files = [dict(r) for r in conn.execute(
        "SELECT id, size, status, n_chunks, tagged_hash, text_hash, content_hash, tagger "
        "FROM files WHERE deleted=0" + source_only
    )]
    if action == "reextract":
        to_extract = [f for f in files if f["status"] != "Skipped"]
        to_tag = [f for f in files if f["status"] != "Skipped"]
    else:
        to_extract = [f for f in files if f["status"] == "Inventoried"]
        if action == "retag":
            to_tag = [f for f in files if f["status"] not in ("Skipped", "Error")]
        else:
            to_tag = [
                f for f in files
                if f["status"] == "Inventoried" or (
                    f["status"] not in ("Skipped", "Error")
                    and (f["n_chunks"] or 0) > 0
                    and (
                        f["tagged_hash"] is None
                        or f["tagged_hash"] != (f["text_hash"] or f["content_hash"])
                        or (llm and (f["tagger"] or "").startswith("rules (llm"))
                    )
                )
            ]

    involved = {f["id"]: f for f in (*to_extract, *to_tag)}
    bytes_involved = sum(max(0, f["size"] or 0) for f in involved.values())
    bytes_to_extract = sum(max(0, f["size"] or 0) for f in to_extract)

    timing = estimate(conn)["seconds_per_file"]
    extract_work_units = sum(max(1.0, (f["size"] or 0) / (1024 * 1024)) for f in to_extract)
    seconds = extract_work_units * (timing["Extract"] + timing["Index"])
    seconds += len(to_tag) * timing["Tag"] * (1 if llm else 0.05)

    tag_sample_chars = SETTINGS["extract"]["tag_sample_chars"]
    tag_chars = sum(min(max(0, f["size"] or 0), tag_sample_chars) for f in to_tag)
    input_tokens = int(tag_chars / 3.5) + len(to_tag) * 2500
    output_tokens = len(to_tag) * 600
    model = MODELS["tagger"]["model"]
    price = MODELS["pricing"].get(model, {"input": 0, "output": 0})
    cost = ((input_tokens * price["input"] + output_tokens * price["output"]) / 1_000_000
            if llm else 0)

    return {
        "action": action,
        "files_involved": len(involved),
        "files_to_extract": len(to_extract),
        "files_to_tag": len(to_tag),
        "size_bytes": bytes_involved,
        "extract_size_bytes": bytes_to_extract,
        "est_seconds": round(seconds),
        "est_time": fmt_secs(seconds),
        "est_cost_usd": round(cost, 2),
        "model": model if llm else None,
        "note": "Rough estimate from the current local inventory, file sizes, and recent scan timings. Remote sync may change the file set; actual time and cost can vary by file type and model availability.",
    }


def run_scan(inventory_only: bool = False, force_retag: bool = False, force_reextract: bool = False,
             progress: Progress | None = None, root: Path | None = None) -> dict:
    progress = progress or Progress(print)
    root = root or source_root()
    resolved_root = root.resolve()
    output_dirs = {
        "scan_log_dir": progress.log_dir.resolve(),
        "reports_dir": resolve(SETTINGS.get("reports_dir", "reports")).resolve(),
        "database": resolve(SETTINGS["db_path"]).resolve().parent,
        "graphify_output_dir": graphify_output_dir().resolve(),
    }
    inside_source = [name for name, output_dir in output_dirs.items()
                     if output_dir.is_relative_to(resolved_root)]
    if inside_source:
        raise ValueError(f"{', '.join(inside_source)} must be outside the scanned source root to protect originals and avoid rescanning generated outputs")
    progress.start()
    t0 = time.time()
    scan_status = "failed"
    conn = None
    stats: dict = {"root": str(root), "started": now()}
    try:
        progress.record_event("source_boundary", stage="scan", source_root=str(resolved_root),
                              output_directories={name: str(path) for name, path in output_dirs.items()},
                              originals_read_only=True,
                              note="The scan reads source content; metadata/index/log/report outputs are kept outside the source root.",
                              content_filtering="No dedicated content-moderation classifier is configured; model prompts treat source text as untrusted data.")
        init_db()
        conn = connect()
        progress.phase("Inventory")
        inv = run_inventory(conn, root, progress)
        stats["inventory"] = {k: v for k, v in inv.items() if k != "changed_ids"}
        stats["estimate"] = estimate(conn)
        if inventory_only:
            e = stats["estimate"]
            progress.finish()
            stats["timings"] = progress.state["timings"]
            stats["log_file"] = progress.state["log_file"]
            progress(f"Inventory done: {inv['files_seen']} files ({inv['new']} new, {inv['changed']} changed, {inv['deleted']} deleted). "
                     f"To read: {e['files_to_tag']} files · estimated time {e['est_time']} · estimated tagging cost ${e['est_cost_usd']}")
            scan_status = "complete"
            return stats

        # ---- extract
        if force_reextract:
            conn.execute("UPDATE files SET status='Inventoried' WHERE deleted=0 AND status NOT IN ('Skipped') "
                         "AND prepared_from IS NULL")
        todo = [dict(r) for r in conn.execute(
            "SELECT id, path, name FROM files WHERE deleted=0 AND status='Inventoried' AND prepared_from IS NULL")]
        lexicon_before = conn.execute("SELECT COUNT(*) FROM identifier_lexicon").fetchone()[0]
        progress.phase("Extract", len(todo), paths=[f["path"] for f in todo])
        extracted, errors = [], 0
        for f in todo:
            item_started = time.perf_counter()
            outcome = "error"
            name = None
            details = {}
            progress.file_started(f["path"], "native format extraction")
            try:
                name, sections = extract(root / f["path"])
                if name == "unsupported" or not sections:
                    conn.execute("UPDATE files SET status='Skipped', skip_reason=?, extractor=?, kb_relevant='N' WHERE id=?",
                                 ("unsupported_type" if name == "unsupported" else "no_text", name, f["id"]))
                    outcome = f"skipped: {'unsupported_type' if name == 'unsupported' else 'no_text'}"
                else:
                    r = chunker.store_sections(conn, f["id"], sections)
                    identifiers.learn_lexicon(conn, f["path"], sections)
                    conn.execute("UPDATE files SET status='Extracted', extractor=?, error=NULL, text_hash=? WHERE id=?",
                                 (name, text_hash(conn, f["id"]), f["id"]))
                    extracted.append(f["id"])
                    progress(f"Extracted {f['path']}: {r['sections']} sections, {r['chunks']} chunks")
                    outcome = "extracted"
                    methods = (["Tree-sitter AST"] + (["Python AST"] if Path(f["path"]).suffix.lower() == ".py" else [])) \
                        if name == "code" else [f"{name} native extractor"]
                    details = {"extractor": name, "analysis_methods": methods,
                               "section_count": r["sections"], "chunk_count": r["chunks"]}
                    if name == "code":
                        details.update(
                            graphify="pending" if (SETTINGS.get("graphify") or {}).get("enabled", True) else "disabled",
                            vector_embeddings="not_used",
                        )
            except Exception as e:  # one bad file must not stop the scan
                errors += 1
                conn.execute("UPDATE files SET status='Error', error=?, kb_relevant='Review' WHERE id=?", (f"{type(e).__name__}: {e}"[:500], f["id"]))
                progress(f"ERROR extracting {f['path']}: {type(e).__name__}: {e}")
                details = {"extractor": name, "error": f"{type(e).__name__}: {e}"[:500]}
            conn.commit()
            progress.file_done(f["path"], time.perf_counter() - item_started, outcome,
                               method="native format extraction", details=details)
        stats["extract"] = {"extracted": len(extracted), "errors": errors}

        # ---- Graphify code lineage (one local AST batch preserves cross-file edges)
        graphify_changed = False
        graphify_cfg = SETTINGS.get("graphify") or {}
        if graphify_cfg.get("enabled", True):
            code_files = [dict(row) for row in conn.execute(
                "SELECT id,path,name,ext,size,content_hash,status FROM files "
                "WHERE deleted=0 AND prepared_from IS NULL AND n_chunks>0 "
                "AND status NOT IN ('Skipped','Error') ORDER BY path"
            ) if Path(row["path"]).suffix.lower() in LANGUAGES]
            code_paths = [file["path"] for file in code_files]
            progress.phase("Graphify", len(code_files), paths=code_paths)
            graphify_started = time.perf_counter()
            for path in code_paths:
                progress.file_started(path, "Graphify local AST batch", {"scope": "all eligible code files"})
            try:
                graph_stats = extract_code_lineage(root, code_files, output_dirs["graphify_output_dir"])
                summaries = graph_stats.get("summaries") or {}
                for file in code_files:
                    summary = summaries.get(file["path"])
                    if summary is None:
                        graphify_changed = remove_graphify_section(conn, file["id"]) or graphify_changed
                        continue
                    has_section = conn.execute(
                        "SELECT 1 FROM sections WHERE file_id=? AND title='Graphify code lineage' LIMIT 1",
                        (file["id"],),
                    ).fetchone()
                    if graph_stats.get("summaries_changed") or not has_section:
                        graphify_changed = replace_graphify_section(
                            conn, file["id"], file["name"], summary
                        ) or graphify_changed
                if graphify_changed:
                    conn.commit()
                graphify_elapsed = round(time.perf_counter() - graphify_started, 3)
                graph_stats["summaries_changed"] = graphify_changed
                graph_stats["seconds"] = graphify_elapsed
                stats["graphify"] = {
                    key: value for key, value in graph_stats.items() if key != "summaries"
                }
                for file in code_files:
                    status = "analyzed" if file["path"] in summaries else "skipped"
                    details = {
                        "graphify": status,
                        "artifact_path": graph_stats.get("artifact_path"),
                        "metadata_tags": {
                            "primary_domain": "Technology",
                            "doc_type": "Code Graph",
                            "origin": "generated_output",
                            "tags": {"topic": ["code_lineage"], "system": ["Graphify"]},
                        },
                    }
                    if status == "skipped":
                        details["reason"] = "No source-linked Graphify facts were emitted for this file."
                    progress.batch_file_done(
                        file["path"], status, "Graphify local AST batch", details
                    )
                progress.record_event(
                    "graphify_batch_completed", stage="Graphify", method="Graphify local AST",
                    status=graph_stats.get("status", "complete"), seconds=graphify_elapsed,
                    details={
                        "source_count": graph_stats.get("source_count", 0),
                        "node_count": graph_stats.get("node_count", 0),
                        "edge_count": graph_stats.get("edge_count", 0),
                        "input_tokens": graph_stats.get("input_tokens", 0),
                        "output_tokens": graph_stats.get("output_tokens", 0),
                        "artifact_path": graph_stats.get("artifact_path"),
                        "metadata_tags": {
                            "primary_domain": "Technology",
                            "doc_type": "Code Graph",
                            "origin": "generated_output",
                            "tags": {"topic": ["code_lineage"], "system": ["Graphify"]},
                        },
                        "error": graph_stats.get("error"),
                    },
                )
                if graph_stats.get("error"):
                    progress(f"Graphify did not build a complete code graph: {graph_stats['error']}")
                elif graph_stats.get("status") == "partial":
                    progress(
                        f"Graphify partial coverage: {graph_stats.get('source_count', 0)} source files, "
                        f"{graph_stats.get('node_count', 0)} nodes, {graph_stats.get('edge_count', 0)} edges."
                    )
                else:
                    progress(
                        f"Graphify indexed {graph_stats.get('source_count', 0)} code files: "
                        f"{graph_stats.get('node_count', 0)} nodes, {graph_stats.get('edge_count', 0)} edges."
                    )
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                graphify_elapsed = round(time.perf_counter() - graphify_started, 3)
                graph_stats = {
                    "status": "failed", "error": f"{type(error).__name__}: {error}",
                    "source_count": len(code_files), "node_count": 0, "edge_count": 0,
                    "input_tokens": 0, "output_tokens": 0,
                    "artifact_path": str(output_dirs["graphify_output_dir"] / "code_lineage_graph.json"),
                    "seconds": graphify_elapsed,
                }
                stats["graphify"] = graph_stats
                for file in code_files:
                    graphify_changed = remove_graphify_section(conn, file["id"]) or graphify_changed
                if graphify_changed:
                    conn.commit()
                for path in code_paths:
                    progress.batch_file_done(
                        path, "failed", "Graphify local AST batch",
                        {"error": graph_stats["error"], "artifact_path": graph_stats["artifact_path"]},
                    )
                progress.record_event(
                    "graphify_batch_completed", stage="Graphify", method="Graphify local AST",
                    status="failed", seconds=graphify_elapsed,
                    details={"error": graph_stats["error"], "source_count": len(code_files)},
                )
                progress(f"ERROR Graphify code-lineage stage: {graph_stats['error']}")
        else:
            stats["graphify"] = {"status": "disabled", "source_count": 0}
            old_graph_files = [dict(row) for row in conn.execute(
                "SELECT id,path FROM files WHERE deleted=0 AND prepared_from IS NULL AND n_chunks>0"
            ) if Path(row["path"]).suffix.lower() in LANGUAGES]
            for file in old_graph_files:
                graphify_changed = remove_graphify_section(conn, file["id"]) or graphify_changed
            if graphify_changed:
                conn.commit()
            progress.record_event(
                "graphify_batch_completed", stage="Graphify", method="Graphify local AST",
                status="disabled", details={"reason": "Disabled in config/settings.yaml"},
            )

        # ---- identifiers: new/changed files; every file only when new codes were learnt (they may appear anywhere)
        lexicon_grew = conn.execute("SELECT COUNT(*) FROM identifier_lexicon").fetchone()[0] > lexicon_before
        live = [dict(r) for r in conn.execute("SELECT id, name FROM files WHERE deleted=0 AND n_chunks>0 AND status NOT IN ('Skipped','Error')")]
        if not (lexicon_grew or force_reextract):
            live = [f for f in live if f["id"] in set(extracted)]
        live_paths = {r["id"]: r["path"] for r in conn.execute(
            f"SELECT id, path FROM files WHERE id IN ({','.join(str(f['id']) for f in live) or '0'})")}
        progress.phase("Identifiers", len(live), paths=list(live_paths.values()))
        matcher = identifiers.load_matcher(conn)
        for f in live:
            item_started = time.perf_counter()
            progress.file_started(live_paths[f["id"]], "pattern and learned-lexicon identifier matching")
            identifiers.scan_file_identifiers(conn, matcher, f["id"], f["name"])
            found = [r[0] for r in conn.execute("SELECT identifier FROM file_identifiers WHERE file_id=? ORDER BY identifier", (f["id"],))]
            progress.file_done(live_paths[f["id"]], time.perf_counter() - item_started, "identified",
                               persist=False, method="pattern and learned-lexicon identifier matching",
                               details={"identifier_count": len(found), "identifiers": found[:50]})
        conn.commit()
        stats["identifiers"] = {"lexicon_size": len(matcher.lexicon)}

        # ---- dedupe
        progress.phase("Dedupe")
        stats["dedupe"] = dedupe.run_dedupe(conn)
        progress(f"Exact duplicates: {stats['dedupe']['exact_duplicates']}, superseded: {stats['dedupe']['superseded']}")

        # ---- tag
        if force_retag:
            to_tag = [r["id"] for r in conn.execute("SELECT id FROM files WHERE deleted=0 AND status NOT IN ('Skipped','Error')")]
        else:
            # only files whose content changed since they were last tagged
            to_tag = [r["id"] for r in conn.execute(
                "SELECT id FROM files WHERE deleted=0 AND status NOT IN ('Skipped','Error') AND n_chunks>0 "
                "AND (tagged_hash IS NULL OR tagged_hash != COALESCE(text_hash, content_hash)" + (" OR tagger LIKE 'rules (llm%'" if llm_enabled() else "") + ")")]
        use_llm = llm_enabled()
        tag_paths = [r["path"] for r in conn.execute(
            f"SELECT path FROM files WHERE id IN ({','.join(map(str, to_tag)) or '0'})")]
        progress.phase(f"Tag ({'Claude ' + MODELS['tagger']['model'] if use_llm else 'rules only - no API key'})",
                       len(to_tag), paths=tag_paths)
        stats["tag"] = tag_files(conn, to_tag, use_llm, progress)
        tag_skipped(conn, progress)

        # ---- index + links (only when something changed: new/changed/deleted files or new tags)
        changed = bool(extracted or graphify_changed or inv["deleted"] or inv["new"] or inv["changed"] or to_tag or force_reextract or force_retag
                       or not conn.execute("SELECT 1 FROM chunks WHERE indexed=1 LIMIT 1").fetchone())
        progress.phase("Index")
        if changed:
            stats["index"] = indexer.build_index(conn, progress)
            quality.post_index_flags(conn)
        else:
            stats["index"] = {"skipped": "nothing changed"}
            progress("Index unchanged: no new, changed or deleted files")
        stats["counts"] = counts(conn)
        stats["quality"] = quality.summary(conn)
        progress.finish()
        stats["timings"] = progress.state["timings"]
        stats["finished"] = now()
        stats["seconds"] = round(time.time() - t0, 1)
        stats["log_file"] = progress.state["log_file"]
        cur = conn.execute("INSERT INTO scans(started,finished,root,mode,stats) VALUES (?,?,?,?,?)",
                     (stats["started"], stats["finished"], str(root), SETTINGS["source"]["mode"], json.dumps(stats)))
        conn.executemany(
            "INSERT INTO scan_file_timings(scan_id,sequence,path,phase,seconds,outcome) VALUES (?,?,?,?,?,?)",
            [(cur.lastrowid, i, item["path"], item["phase"], item["seconds"], item["outcome"])
             for i, item in enumerate(progress.state["file_timings"])],
        )
        conn.commit()
        stats["report"] = write_report(conn)
        progress(f"Scan finished in {stats['seconds']}s. Report: {stats['report']}")
        scan_status = "complete"
        return stats
    except Exception as error:
        progress.record_event("scan_failed", stage=progress.state.get("phase"),
                              error=f"{type(error).__name__}: {error}"[:500])
        raise
    finally:
        progress.close(scan_status)
        progress.state["running"] = False
        progress.state["result"] = stats
        if conn is not None:
            conn.close()


def _tag_snapshot(conn, file_id: int) -> dict:
    file_row = conn.execute(
        "SELECT kb_relevant, primary_domain, doc_type, project, origin, confidence, relevance_source "
        "FROM files WHERE id=?", (file_id,),
    ).fetchone()
    tags = indexer.file_tags(conn, file_id)
    return {"kb_relevant": file_row["kb_relevant"], "primary_domain": file_row["primary_domain"],
            "doc_type": file_row["doc_type"], "project": file_row["project"], "origin": file_row["origin"],
            "confidence": file_row["confidence"], "source": file_row["relevance_source"], "tags": tags}


def tag_files(conn, ids: list[int], use_llm: bool, progress: Progress) -> dict:
    files = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT * FROM files WHERE id IN ({','.join(map(str, ids)) or '0'})")}
    out = {"tagged": 0, "llm": 0, "rules": 0, "copied_from_canonical": 0, "llm_errors": 0,
           "usage": {"calls": 0, "cache_hits": 0, "failed_calls": 0, "input_tokens": 0, "output_tokens": 0,
                     "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0}}
    # duplicates are not sent to Claude: they inherit the canonical file's tags later
    primary = [i for i in ids if not files[i]["duplicate_of"]]
    ai_results: dict[int, dict | None] = {}
    ai_errors: dict[int, str] = {}
    ai_durations: dict[int, float] = {}
    ai_usage: dict[int, dict] = {}

    billing_stop = {"hit": False}

    def work(fid: int):
        started = time.perf_counter()
        progress.file_started(files[fid]["path"], "Claude metadata classification (or cached tag result)",
                              {"model": MODELS["tagger"]["model"]})
        if billing_stop["hit"]:
            return fid, None, "skipped: Anthropic credit balance too low", time.perf_counter() - started, {
                "status": "skipped", "provider": "anthropic", "model": MODELS["tagger"]["model"],
                "api_call": False, "cache_hit": False, "input_tokens": 0, "output_tokens": 0,
                "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0,
            }
        c = None
        purpose = f"tag:{files[fid]['path']}"
        previous_usage_id = 0
        try:
            c = connect()
            previous_usage_id = c.execute(
                "SELECT COALESCE(MAX(id),0) FROM llm_usage WHERE purpose=?", (purpose,),
            ).fetchone()[0]
            f = dict(c.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone())
            res = tagger.llm_tag(c, f, tagger.top_identifiers(c, fid))
            c.commit()
            return fid, res, None, time.perf_counter() - started, res.get("_scan_usage", {})
        except Exception as e:
            if "credit balance" in str(e):
                billing_stop["hit"] = True
            usage = None
            if c is not None:
                row = c.execute(
                    "SELECT model, input_tokens, output_tokens, cache_read, cache_write, cost_usd, request_id "
                    "FROM llm_usage WHERE purpose=? AND id>? ORDER BY id DESC LIMIT 1",
                    (purpose, previous_usage_id),
                ).fetchone()
                if row:
                    usage = {"status": "failed", "provider": "anthropic", "model": row["model"],
                             "api_call": True, "cache_hit": False, "input_tokens": row["input_tokens"] or 0,
                             "output_tokens": row["output_tokens"] or 0, "cache_read_tokens": row["cache_read"] or 0,
                             "cache_write_tokens": row["cache_write"] or 0, "cost_usd": row["cost_usd"] or 0,
                             "request_id": row["request_id"]}
            return fid, None, f"{type(e).__name__}: {e}", time.perf_counter() - started, usage or {
                "status": "failed", "provider": "anthropic", "model": MODELS["tagger"]["model"],
                "api_call": True, "cache_hit": False, "input_tokens": 0, "output_tokens": 0,
                "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0,
            }
        finally:
            if c is not None:
                c.close()

    if use_llm and primary:
        with ThreadPoolExecutor(max_workers=SETTINGS["scan"]["workers"]) as pool:
            futs = [pool.submit(work, fid) for fid in primary]
            for fut in as_completed(futs):
                fid, res, err, duration, usage = fut.result()
                ai_results[fid] = res
                ai_durations[fid] = duration
                ai_usage[fid] = usage
                if err:
                    ai_errors[fid] = err
                    out["llm_errors"] += 1
                    progress(f"Claude tagging failed for {files[fid]['path']} ({err[:160]}); using rules")
    for fid in primary:
        f = files[fid]
        item_started = time.perf_counter()
        ids_ = tagger.top_identifiers(conn, fid)
        rule = tagger.rules_tag(conn, f, ids_)
        ai = ai_results.get(fid)
        if ai is None and use_llm and (f.get("tagger") or "").startswith("llm:") and f.get("tagged_hash") == (f.get("text_hash") or f.get("content_hash")):
            # Claude call failed but this file already has Claude tags for the same content: keep them
            out["kept_existing"] = out.get("kept_existing", 0) + 1
            usage = dict(ai_usage.get(fid) or {})
            usage["error"] = ai_errors.get(fid)
            progress.file_done(
                f["path"], ai_durations.get(fid, 0) + time.perf_counter() - item_started,
                "kept_existing_tags", method="existing Claude tags retained after failed request",
                details={"metadata_tags": _tag_snapshot(conn, fid), "llm": usage},
            )
            continue
        res, source = tagger.merge(rule, ai, ids_, f)
        name = f"llm:{ai.get('_model')}" if ai else ("rules (llm error)" if use_llm else "rules")
        tagger.write_tags(conn, fid, res, source, name)
        f["tagger"] = name
        name_ids = [r[0] for r in conn.execute("SELECT identifier FROM file_identifiers WHERE file_id=? AND in_name=1", (fid,))]
        flags = quality.file_flags(conn, f, rule, ai, res, name_ids)
        conn.execute("UPDATE files SET quality_flags=? WHERE id=?", (json.dumps(flags), fid))
        out["llm" if ai else "rules"] += 1
        llm_info = ai_usage.get(fid) if use_llm else None
        if llm_info is None and ai:
            llm_info = ai.get("_scan_usage")
        if llm_info is None:
            llm_info = {
                "status": "failed" if fid in ai_errors else "not_used",
                "provider": "anthropic" if use_llm else None,
                "model": MODELS["tagger"]["model"] if use_llm else None,
                "api_call": False, "cache_hit": False, "input_tokens": 0, "output_tokens": 0,
                "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0,
                "error": ai_errors.get(fid),
            }
        for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            out["usage"][key] += int(llm_info.get(key, 0) or 0)
        out["usage"]["cost_usd"] += float(llm_info.get("cost_usd", 0) or 0)
        out["usage"]["calls"] += int(bool(llm_info.get("api_call")))
        out["usage"]["cache_hits"] += int(llm_info.get("cache_hit", False))
        out["usage"]["failed_calls"] += int(llm_info.get("status") == "failed")
        if ai:
            progress(f"Tagged {f['path']} -> {res['kb_relevant']} / {res['primary_domain']} / {res['doc_type']}")
        method = ("tag_cache (no model call)" if llm_info.get("cache_hit") else
                  "Claude structured classification + deterministic rule merge" if ai else
                  "deterministic rules" if not use_llm else "rules fallback after Claude failure")
        duration = ai_durations.get(fid, 0) + time.perf_counter() - item_started
        progress.file_done(
            f["path"], duration, "tagged" if ai or not use_llm else "rules_fallback",
            method=method, details={"metadata_tags": _tag_snapshot(conn, fid), "llm": llm_info},
        )
    for fid in ids:
        f = files[fid]
        if not f["duplicate_of"]:
            continue
        item_started = time.perf_counter()
        canon = conn.execute("SELECT * FROM files WHERE id=?", (f["duplicate_of"],)).fetchone()
        tags = indexer.file_tags(conn, f["duplicate_of"])
        res = {"kb_relevant": "N", "primary_domain": canon["primary_domain"] or "None", "secondary_domains": tags.get("secondary_domain", []),
               "doc_type": canon["doc_type"] or "Other", "project": canon["project"] or "",
               "origin": "superseded" if is_superseded_path(f["path"]) else (canon["origin"] or "internal_authored"),
               "topics": tags.get("topic", []), "regulations": tags.get("regulation", []), "systems": tags.get("system", []),
               "identifiers": tags.get("identifier", []), "summary": canon["summary"] or "", "confidence": 1.0,
               "reason": f"Exact duplicate of {canon['path']} (identical content). Only the original is used for answers."}
        tagger.write_tags(conn, fid, res, "rules", "dedupe")
        out["copied_from_canonical"] += 1
        progress.file_done(f["path"], time.perf_counter() - item_started, "inherited_duplicate_tags",
                           method="inherit canonical file metadata (no model call)",
                           details={"metadata_tags": _tag_snapshot(conn, fid),
                                    "llm": {"status": "not_used", "provider": None, "model": None,
                                            "cache_hit": False, "input_tokens": 0, "output_tokens": 0,
                                            "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0}})
    out["tagged"] = len(ids)
    out["usage"]["cost_usd"] = round(out["usage"]["cost_usd"], 8)
    conn.commit()
    return out


def tag_skipped(conn, progress: Progress | None = None) -> None:
    for f in conn.execute("SELECT id, path, ext, skip_reason FROM files WHERE deleted=0 AND status='Skipped' AND tagged_at IS NULL").fetchall():
        started = time.perf_counter()
        if progress:
            progress.file_started(f["path"], "deterministic skip metadata")
        conn.execute("UPDATE files SET kb_relevant='N', relevance_source='rules', primary_domain='None', doc_type='Other',"
                     " origin=?, reason=?, tagger='rules', tagged_at=? WHERE id=?",
                     (tagger.rule_origin(f["path"], f["ext"]), f"Skipped: {f['skip_reason']} (not read).", now(), f["id"]))
        if progress:
            progress.file_done(f["path"], time.perf_counter() - started, "skipped",
                               persist=False, method="deterministic skip metadata",
                               details={"skip_reason": f["skip_reason"],
                                        "metadata_tags": _tag_snapshot(conn, f["id"]),
                                        "llm": {"status": "not_used", "provider": None, "model": None,
                                                "api_call": False, "cache_hit": False, "input_tokens": 0,
                                                "output_tokens": 0, "cache_read_tokens": 0,
                                                "cache_write_tokens": 0, "cost_usd": 0}})
    conn.commit()


def counts(conn) -> dict:
    q = lambda sql: {r[0] or "-": r[1] for r in conn.execute(sql)}
    return {
        "status": q("SELECT status, COUNT(*) FROM files WHERE deleted=0 GROUP BY 1"),
        "relevance": q("SELECT kb_relevant, COUNT(*) FROM files WHERE deleted=0 GROUP BY 1"),
        "domain": q("SELECT primary_domain, COUNT(*) FROM files WHERE deleted=0 AND kb_relevant='Y' GROUP BY 1"),
        "origin": q("SELECT origin, COUNT(*) FROM files WHERE deleted=0 GROUP BY 1"),
        "skip_reason": q("SELECT skip_reason, COUNT(*) FROM files WHERE deleted=0 AND skip_reason IS NOT NULL GROUP BY 1"),
    }


REGISTER_COLS = ["id", "path", "name", "ext", "size", "status", "kb_relevant", "relevance_source", "primary_domain",
                 "secondary_domains", "doc_type", "project", "origin", "topics", "regulations", "systems", "identifiers",
                 "summary", "confidence", "reason", "quality_flags", "duplicate_of", "superseded_by", "skip_reason", "tagger",
                 "n_sections", "n_chunks", "n_dup_chunks", "tagged_at"]


def register_rows(conn) -> list[dict]:
    out = []
    for f in conn.execute("SELECT * FROM files WHERE deleted=0 ORDER BY path").fetchall():
        f = dict(f)
        tags = indexer.file_tags(conn, f["id"])
        f["secondary_domains"] = "; ".join(tags.get("secondary_domain", []))
        for t, k in (("topic", "topics"), ("regulation", "regulations"), ("system", "systems"), ("identifier", "identifiers")):
            f[k] = "; ".join(tags.get(t, []))
        out.append({k: f.get(k) for k in REGISTER_COLS})
    return out


def write_report(conn) -> str:
    d = resolve(SETTINGS["reports_dir"])
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"run_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    rows = register_rows(conn)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=REGISTER_COLS)
        w.writeheader()
        w.writerows(rows)
    return str(path)
