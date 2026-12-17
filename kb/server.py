"""FastAPI app: Ask (plan -> approve -> answer over SSE), Search, Browse, Register, Scan."""
from __future__ import annotations

import csv
import io
import json
import threading
from collections import deque
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import qa, quality, reconcile, remote_sync, search, tagger, text2sql
from .config import MODELS, PROFILE, SETTINGS, has_api_key, llm_enabled, remote_mode, source_root
from .db import connect, init_db, now, rows
from . import prescan
from .scan import REGISTER_COLS, Progress, counts, register_rows, run_scan, scan_assessment

STATIC = Path(__file__).parent / "static"
SCANNING_INITIATIVE = Path(__file__).parent.parent / "SCANNING_AND_TAGGING_INITIATIVE.md"
CONTENT_SAFETY_GUIDE = Path(__file__).parent.parent / "docs" / "07-content-safety-guardrails.md"
app = FastAPI(title="Knowledge Compass")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
init_db()
SCAN = Progress()


# ---------------------------------------------------------------- remote sync (OneDrive / SharePoint): on start, every N minutes, on rescan

def _rcfg() -> dict:
    return SETTINGS.get("remote", {}) or {}


def _remote_on() -> bool:
    return remote_mode() in ("onedrive", "sharepoint")


def _signed_in() -> bool:
    from .graph import auth, client_id
    return _remote_on() and bool(client_id()) and auth().account() is not None


def run_job(full: bool = False, retag: bool = False, reextract: bool = False, inventory_only: bool = False) -> bool:
    """Start a rescan in the background: with a connected remote it polls it first (sync), else a local scan.
    Returns False if a scan/sync is already running."""
    if prescan.PRESCAN_LOCK.locked() or not remote_sync.JOB_LOCK.acquire(blocking=False):
        return False
    SCAN.state.update(log=[], result=None)

    def go():
        try:
            if _signed_in() and not inventory_only:
                remote_sync.sync(full=full, progress=SCAN, force_retag=retag, force_reextract=reextract)
            else:
                run_scan(inventory_only=inventory_only, force_retag=retag, force_reextract=reextract, progress=SCAN)
        except Exception as e:
            SCAN(f"ERROR: {type(e).__name__}: {e}")   # also kept in remote_sync.STATE / sync_log
        finally:
            SCAN.state["running"] = False
            remote_sync.JOB_LOCK.release()

    threading.Thread(target=go, daemon=True).start()
    return True


def _poller():
    import time as _t
    if _rcfg().get("sync_on_start", True) and _signed_in():
        run_job()
    minutes = float(_rcfg().get("poll_minutes", 0) or 0)
    while minutes > 0:
        _t.sleep(minutes * 60)
        if _signed_in():
            run_job()


if _remote_on():
    threading.Thread(target=_poller, daemon=True).start()


def sse(gen):
    def stream():
        for ev in gen:
            yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'], default=str)}\n\n"
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _filters(**kw):
    return {k: v for k, v in kw.items() if v}


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text(encoding="utf-8")


@app.get("/SCANNING_AND_TAGGING_INITIATIVE.md")
def scanning_initiative():
    if not SCANNING_INITIATIVE.is_file():
        raise HTTPException(404, "scanning initiative document is unavailable")
    return FileResponse(SCANNING_INITIATIVE, media_type="text/markdown", content_disposition_type="inline")


@app.get("/docs/07-content-safety-guardrails.md")
def content_safety_guide():
    if not CONTENT_SAFETY_GUIDE.is_file():
        raise HTTPException(404, "content safety guide is unavailable")
    return FileResponse(CONTENT_SAFETY_GUIDE, media_type="text/markdown", content_disposition_type="inline")


# ---------------------------------------------------------------- ask

@app.post("/api/plan")
def api_plan(body: dict = Body(...)):
    q = (body.get("question") or "").strip()
    if not q:
        raise HTTPException(400, "question is required")
    return sse(qa.plan_events(
        q, body.get("previous"), body.get("feedback", ""), bool(body.get("skip_reuse")),
        body.get("structured_file_ids") or [],
    ))


@app.post("/api/answer")
def api_answer(body: dict = Body(...)):
    plan = body.get("plan")
    if not plan or not plan.get("understood_question"):
        raise HTTPException(400, "an approved plan is required")
    if plan.get("clarifying_question"):
        raise HTTPException(422, "Please answer the plan's clarification and create an updated plan before answering.")
    if plan.get("in_scope") is False:
        raise HTTPException(422, plan.get("scope_note") or "No supporting passages were found in the indexed knowledge base.")
    return sse(qa.answer_events(
        plan, body.get("question", ""), body.get("structured_file_ids") or plan.get("structured_file_ids") or [],
    ))


# ---------------------------------------------------------------- search / browse

@app.get("/api/files")
def api_files(q: str = "", domain: str = "", doc_type: str = "", project: str = "", origin: str = "", relevance: str = "",
              ext: str = "", folder: str = "", tag: str = "", identifier: str = "",
              modified_older_than_days: int | None = None, modified_within_days: int | None = None,
              indexed_older_than_days: int | None = None, min_size_bytes: int | None = None,
              limit: int = 50, offset: int = 0):
    conn = connect()
    try:
        return search.file_search(conn, q, _filters(domain=domain, doc_type=doc_type, project=project, origin=origin,
                                                    relevance=relevance, ext=ext, folder=folder, tag=tag, identifier=identifier,
                                                    modified_older_than_days=modified_older_than_days,
                                                    modified_within_days=modified_within_days,
                                                    indexed_older_than_days=indexed_older_than_days,
                                                    min_size_bytes=min_size_bytes),
                                  limit=limit, offset=offset)
    finally:
        conn.close()


@app.get("/api/search")
def api_search(q: str, domain: str = "", doc_type: str = "", project: str = "", origin: str = "", folder: str = "",
               tag: str = "", identifier: str = "", include_review: bool = False, limit: int = 20, offset: int = 0):
    from .identifiers import detect_in_query
    conn = connect()
    try:
        ids = detect_in_query(conn, q)
        hits = search.content_search(conn, q, _filters(domain=domain, doc_type=doc_type, project=project, origin=origin,
                                                       folder=folder, tag=tag, identifier=identifier),
                                     limit=limit, offset=offset, relevance=("Y", "Review") if include_review else ("Y",),
                                     identifiers=ids)
        for h in hits:
            h.pop("text", None)
        return {"identifiers": ids, "items": hits}
    finally:
        conn.close()


@app.get("/api/facets")
def api_facets(domain: str = "", doc_type: str = "", project: str = "", origin: str = "", relevance: str = "",
               folder: str = "", tag: str = "", identifier: str = "",
               modified_older_than_days: int | None = None, modified_within_days: int | None = None,
               indexed_older_than_days: int | None = None, min_size_bytes: int | None = None):
    conn = connect()
    try:
        return search.facets(conn, _filters(domain=domain, doc_type=doc_type, project=project, origin=origin,
                                            relevance=relevance, folder=folder, tag=tag, identifier=identifier,
                                            modified_older_than_days=modified_older_than_days,
                                            modified_within_days=modified_within_days,
                                            indexed_older_than_days=indexed_older_than_days,
                                            min_size_bytes=min_size_bytes))
    finally:
        conn.close()


@app.get("/api/tree")
def api_tree():
    conn = connect()
    try:
        return search.folder_tree(conn)
    finally:
        conn.close()


@app.get("/api/files/{file_id}")
def api_file(file_id: int):
    conn = connect()
    try:
        f = search.file_detail(conn, file_id)
        if not f:
            raise HTTPException(404)
        r = conn.execute("SELECT web_url, meta_raw, desc_hash, synced_at, pushed_at, modified FROM remote_items WHERE file_id=?",
                         (file_id,)).fetchone()
        f["onedrive"] = dict(r) if r else None
        return f
    finally:
        conn.close()


@app.get("/api/chunks/{chunk_id}")
def api_chunk(chunk_id: int):
    conn = connect()
    try:
        c = search.chunk_detail(conn, chunk_id)
        if not c:
            raise HTTPException(404)
        return c
    finally:
        conn.close()


@app.get("/api/files/{file_id}/open")
def api_open(file_id: int):
    """Serve the original source or its app-owned prepared copy, always read-only."""
    conn = connect()
    try:
        f = conn.execute("SELECT path, name, prepared_from FROM files WHERE id=?", (file_id,)).fetchone()
        prepared = conn.execute(
            "SELECT prepared_path FROM prescan_recommendations WHERE prepared_file_id=?",
            (file_id,),
        ).fetchone() if f and f["prepared_from"] is not None else None
    finally:
        conn.close()
    if not f:
        raise HTTPException(404)
    root = prescan.OUTPUT_DIR.resolve() if prepared else source_root().resolve()
    p = Path(prepared["prepared_path"]).resolve() if prepared else (root / f["path"]).resolve()
    if not p.is_relative_to(root) or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, filename=f["name"], content_disposition_type="inline")


@app.post("/api/files/{file_id}/override")
def api_override(file_id: int, body: dict = Body(...)):
    """Reviewer override of relevance / domain / doc type / project. Kept across rescans."""
    conn = connect()
    try:
        try:
            tagger.set_override(conn, file_id, body)
        except ValueError:
            raise HTTPException(404)
        conn.execute(
            "UPDATE prescan_recommendations SET status='stale', updated=? "
            "WHERE file_id=? AND status IN ('ready','approved')",
            (now(), file_id),
        )
        conn.commit()
        from .indexer import build_index
        build_index(conn)
        if _signed_in():   # show the correction in OneDrive / SharePoint right away
            threading.Thread(target=lambda: remote_sync.push_now([file_id]), daemon=True).start()
        return search.file_detail(conn, file_id)
    finally:
        conn.close()


# ---------------------------------------------------------------- register / scan / admin

@app.get("/api/register")
def api_register():
    conn = connect()
    try:
        return {"columns": REGISTER_COLS, "rows": register_rows(conn)}
    finally:
        conn.close()


@app.get("/api/register.xlsx")
def api_register_xlsx():
    import openpyxl
    conn = connect()
    try:
        data = register_rows(conn)
    finally:
        conn.close()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "KB Register"
    ws.append(REGISTER_COLS)
    for r in data:
        ws.append([r.get(c) for c in REGISTER_COLS])
    ws.freeze_panes = "C2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": "attachment; filename=KB_Register.xlsx"})


@app.get("/api/status")
def api_status():
    conn = connect()
    try:
        usage = rows(conn, "SELECT purpose_group AS purpose, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens, "
                           "SUM(output_tokens) AS output_tokens, ROUND(SUM(cost_usd),4) AS cost_usd FROM "
                           "(SELECT CASE WHEN purpose LIKE 'tag:%' THEN 'tagging' ELSE purpose END AS purpose_group, * FROM llm_usage) GROUP BY 1")
        last = conn.execute("SELECT stats FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        last_scan = json.loads(last["stats"]) if last else None
        scan_state = {k: v for k, v in SCAN.state.items() if k not in ("result", "file_timings", "activity")}
        return {"api_key_present": has_api_key(), "llm_enabled": llm_enabled(), "models": {k: MODELS[k]["model"] for k in ("tagger", "planner", "answerer", "prescanner")},
                "source": {"mode": SETTINGS["source"]["mode"], "root": str(source_root())},
                "counts": counts(conn), "quality": quality.summary(conn), "usage": usage,
                "last_scan": last_scan, "scan": scan_state,
                "prescan": {k: v for k, v in prescan.PRESCAN_STATE.items() if k not in ("result", "log")}}
    finally:
        conn.close()


@app.post("/api/scan")
def api_scan(body: dict = Body(default={})):
    if SCAN.state["running"] or prescan.PRESCAN_LOCK.locked() or not run_job(full=bool(body.get("full")), retag=bool(body.get("retag")),
                                            reextract=bool(body.get("reextract")), inventory_only=bool(body.get("inventory_only"))):
        raise HTTPException(409, "a scan or sync is already running")
    return {"started": True, "polls_remote": _signed_in() and not body.get("inventory_only")}


@app.get("/api/scan/estimate")
def api_scan_estimate(action: str = Query(...)):
    if SCAN.state["running"]:
        raise HTTPException(409, "wait for the current inventory or scan to finish before estimating")
    conn = connect()
    try:
        try:
            return scan_assessment(conn, action)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    finally:
        conn.close()


def _scan_file_timings(limit: int | None = None) -> dict:
    if not SCAN.state.get("running") and SCAN.state.get("started"):
        all_items = SCAN.state["file_timings"]
        return {"scan_started": SCAN.state["started"], "items": all_items[-limit:] if limit else all_items,
                "total": len(all_items)}
    conn = connect()
    try:
        row = conn.execute("SELECT id, started FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return {"scan_started": None, "items": [], "total": 0}
        total = conn.execute("SELECT COUNT(*) FROM scan_file_timings WHERE scan_id=?", (row["id"],)).fetchone()[0]
        sql = "SELECT path, phase, seconds, outcome FROM scan_file_timings WHERE scan_id=? ORDER BY sequence"
        params = (row["id"],)
        if limit:
            sql += " DESC LIMIT ?"
            items = rows(conn, sql, (row["id"], limit))
            items.reverse()
        else:
            items = rows(conn, sql, params)
        return {"scan_started": row["started"], "items": items, "total": total}
    finally:
        conn.close()


@app.get("/api/scan/file-timings")
def api_scan_file_timings(limit: int = Query(default=100, ge=1, le=500)):
    return _scan_file_timings(limit)


@app.get("/api/scan/file-timings.csv")
def api_scan_file_timings_csv():
    data = _scan_file_timings()
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=["path", "phase", "seconds", "outcome"])
    writer.writeheader()
    writer.writerows(data["items"])
    return StreamingResponse(
        iter([stream.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="scan-file-timings.csv"'},
    )


def _scan_logs() -> list[Path]:
    if not SCAN.log_dir.is_dir():
        return []
    return sorted(SCAN.log_dir.glob("scan_*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)


@app.get("/api/scan/logs")
def api_scan_logs():
    return {"items": [{"name": path.name, "bytes": path.stat().st_size,
                       "modified": path.stat().st_mtime} for path in _scan_logs()[:20]]}


@app.get("/api/scan/logs/{filename}")
def api_scan_log(filename: str):
    if Path(filename).name != filename or not filename.startswith("scan_") or not filename.endswith(".jsonl"):
        raise HTTPException(404, "scan log not found")
    path = (SCAN.log_dir / filename).resolve()
    if path.parent != SCAN.log_dir.resolve() or not path.is_file():
        raise HTTPException(404, "scan log not found")
    return FileResponse(path, media_type="application/x-ndjson", filename=filename)


@app.get("/api/scan/activity")
def api_scan_activity(after: int = Query(default=0, ge=0), limit: int = Query(default=40, ge=1, le=200)):
    log_file = SCAN.state.get("log_file")
    methods = SCAN.state.get("methods") or {}
    llm_totals = dict(SCAN.state.get("llm_totals") or {})
    tag_model = SCAN.state.get("tag_model")
    llm_enabled_for_scan = SCAN.state.get("llm_enabled", False)
    activity = SCAN.state.get("activity") or []
    if log_file and activity:
        items = ([item for item in activity if item["seq"] > after][:limit]
                 if after else activity[-limit:])
        latest_sequence = SCAN.state.get("activity_seq", 0)
    else:
        logs = _scan_logs()
        latest = logs[0] if logs else None
        log_file = latest.name if latest else None
        items = []
        latest_sequence = 0
        if latest:
            selected = deque(maxlen=limit) if not after else []
            with latest.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    latest_sequence = max(latest_sequence, int(event.get("seq", 0)))
                    if event.get("event") == "scan_started":
                        methods = event.get("methods") or {}
                        tag_model = event.get("model")
                        llm_enabled_for_scan = event.get("llm_enabled", False)
                    details = event.get("details") or {}
                    usage = details.get("llm") or {}
                    if event.get("event") == "file_stage_completed" and str(event.get("stage", "")).startswith("Tag "):
                        llm_totals.setdefault("calls", 0)
                        llm_totals.setdefault("cache_hits", 0)
                        llm_totals.setdefault("failed_calls", 0)
                        llm_totals["calls"] += int(bool(usage.get("api_call")))
                        llm_totals["cache_hits"] += int(bool(usage.get("cache_hit")))
                        llm_totals["failed_calls"] += int(usage.get("status") == "failed")
                        for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
                            llm_totals[key] = llm_totals.get(key, 0) + int(usage.get(key, 0) or 0)
                        llm_totals["cost_usd"] = round(
                            llm_totals.get("cost_usd", 0) + float(usage.get("cost_usd", 0) or 0), 8)
                    if after and event.get("seq", 0) > after:
                        items.append(event)
                        if len(items) >= limit:
                            break
                    elif not after:
                        selected.append(event)
            items = list(selected) if not after else items
    files = _scan_logs()
    next_sequence = items[-1]["seq"] if after and items else (after if after else latest_sequence)
    return {"items": items, "latest_sequence": latest_sequence, "next_sequence": next_sequence, "log_file": log_file,
            "methods": methods, "tag_model": tag_model, "llm_enabled": llm_enabled_for_scan,
            "llm_totals": llm_totals,
            "logs": [{"name": path.name, "bytes": path.stat().st_size} for path in files[:10]]}


@app.get("/api/scan/reconcile")
def api_scan_reconcile():
    if SCAN.state["running"] or prescan.PRESCAN_LOCK.locked() or remote_sync.JOB_LOCK.locked():
        raise HTTPException(409, "wait for the current scan or sync to finish before reconciling")
    conn = connect()
    try:
        try:
            return reconcile.reconcile_source(conn, source_root())
        except FileNotFoundError as e:
            raise HTTPException(409, str(e)) from e
    finally:
        conn.close()


@app.get("/api/prescan/files")
def api_prescan_files(limit: int = 1000):
    conn = connect()
    try:
        return {"items": prescan.files(conn, limit)}
    finally:
        conn.close()


@app.post("/api/prescan/estimate")
def api_prescan_estimate(body: dict = Body(...)):
    if SCAN.state["running"] or prescan.PRESCAN_LOCK.locked():
        raise HTTPException(409, "Wait for the current scan or Pre-scan to finish before estimating.")
    conn = connect()
    try:
        try:
            return prescan.estimate(conn, body.get("file_ids") or [])
        except (TypeError, ValueError) as error:
            raise HTTPException(400, str(error)) from error
    finally:
        conn.close()


@app.post("/api/prescan/run")
def api_prescan_run(body: dict = Body(...)):
    if not has_api_key():
        raise HTTPException(503, "Configure the model API key before starting Pre-scan.")
    if SCAN.state["running"] or not remote_sync.JOB_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Wait for the current scan or Pre-scan to finish.")
    if not prescan.PRESCAN_LOCK.acquire(blocking=False):
        remote_sync.JOB_LOCK.release()
        raise HTTPException(409, "Wait for the current scan or Pre-scan to finish.")
    try:
        conn = connect()
        try:
            try:
                assessment = prescan.estimate(conn, body.get("file_ids") or [])
                ids = list(dict.fromkeys(int(i) for i in body.get("file_ids") or []))
            except (TypeError, ValueError) as error:
                raise HTTPException(400, str(error)) from error
        finally:
            conn.close()
        prescan.PRESCAN_STATE.update(running=True, phase="Queued", done=0, total=len(ids),
                                     message="Starting Pre-scan", log=[], started=None, result=None)

        def run():
            try:
                prescan.run_batch(ids)
            finally:
                prescan.PRESCAN_LOCK.release()
                remote_sync.JOB_LOCK.release()

        threading.Thread(target=run, daemon=True).start()
        return {"started": True, "assessment": assessment}
    except Exception:
        prescan.PRESCAN_LOCK.release()
        remote_sync.JOB_LOCK.release()
        raise


@app.get("/api/prescan/status")
def api_prescan_status():
    return {k: v for k, v in prescan.PRESCAN_STATE.items() if k != "result"}


@app.post("/api/prescan/{file_id}/decision")
def api_prescan_decision(file_id: int, body: dict = Body(...)):
    if SCAN.state["running"] or prescan.PRESCAN_LOCK.locked() or not remote_sync.JOB_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Wait for the current scan or preparation job to finish.")
    try:
        try:
            return prescan.decide(file_id, body.get("decision", ""))
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
    finally:
        remote_sync.JOB_LOCK.release()


@app.get("/api/prescan/{file_id}/preview")
def api_prescan_preview(file_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT prepared_path FROM prescan_recommendations WHERE file_id=? "
            "AND status IN ('ready','approved','rejected','stale')",
            (file_id,),
        ).fetchone()
    finally:
        conn.close()
    root = prescan.OUTPUT_DIR.resolve()
    path = Path(row["prepared_path"]).resolve() if row and row["prepared_path"] else None
    if not path or not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="text/markdown", filename=path.name)


@app.get("/api/structured/files")
def api_structured_files():
    return {"items": text2sql.structured_sources(), "folder": text2sql.structured_folder_label()}


@app.get("/api/scan/cleanup-report")
def api_scan_cleanup_report():
    conn = connect()
    try:
        path = quality.write_cleanup_report(conn)
    finally:
        conn.close()
    return FileResponse(path, media_type="text/markdown", filename=path.name)


@app.get("/api/quality/{flag}")
def api_quality_files(flag: str):
    conn = connect()
    try:
        return rows(conn, "SELECT id, path, kb_relevant, primary_domain, doc_type, confidence, reason FROM files "
                          "WHERE deleted=0 AND quality_flags LIKE ? ORDER BY path", (f'%"{flag}"%',))
    finally:
        conn.close()


# ---------------------------------------------------------------- answer memory

@app.post("/api/reuse")
def api_reuse(body: dict = Body(...)):
    try:
        structured_file_ids = body.get("structured_file_ids")
        if structured_file_ids is not None and not isinstance(structured_file_ids, list):
            raise ValueError("structured_file_ids must be an array")
        return qa.reuse(
            int(body["qa_id"]), body.get("question", ""), body.get("method", ""),
            body.get("score"), structured_file_ids,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/feedback")
def api_feedback(body: dict = Body(...)):
    try:
        return qa.set_feedback(int(body["qa_id"]), body.get("value", ""), body.get("note", ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/question-suggestions")
def api_question_suggestions(q: str = "", limit: int = 7):
    conn = connect()
    try:
        return qa.question_suggestions(conn, q[:300], max(1, min(limit, 10)))
    finally:
        conn.close()


@app.get("/api/qa")
def api_qa(feedback: str = ""):
    conn = connect()
    try:
        where = "WHERE feedback=?" if feedback else ""
        items = rows(conn, f"SELECT id, ts, question, approved_question, feedback, feedback_note, reused_from, tokens_in, tokens_out, "
                           f"cost_usd, model, metrics_json, substr(answer,1,400) AS answer FROM qa_log {where} ORDER BY id DESC LIMIT 300",
                     (feedback,) if feedback else ())
        for it in items:
            m = json.loads(it.pop("metrics_json") or "{}")
            it["metrics"] = {k: m.get(k) for k in (
                "grounding", "context_precision", "context_recall", "answer_relevancy", "completeness_proxy", "reasons",
            )}
            it["judge"] = {
                k: (m.get("judge") or {}).get(k)
                for k in ("completeness", "relevancy", "groundedness", "reasons")
            } if m.get("judge") else None
        return items
    finally:
        conn.close()


@app.get("/api/qa/{qa_id}")
def api_qa_item(qa_id: int):
    conn = connect()
    try:
        r = conn.execute("SELECT * FROM qa_log WHERE id=?", (qa_id,)).fetchone()
        if not r:
            raise HTTPException(404)
        r = dict(r)
        for k in ("plan", "answer_json", "metrics_json", "sources", "identifiers"):
            r[k] = json.loads(r[k]) if r.get(k) else None
        return r
    finally:
        conn.close()


# ---------------------------------------------------------------- usage dashboard

@app.get("/api/usage")
def api_usage(question_limit: int = 50, question_offset: int = 0):
    conn = connect()
    try:
        question_limit = max(1, min(question_limit, 100))
        question_offset = max(0, question_offset)
        grp = "CASE WHEN purpose LIKE 'tag:%' THEN 'tagging' ELSE purpose END"
        by_stage = rows(conn, f"SELECT {grp} AS stage, model, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
                              f"SUM(cache_read) AS cache_read, SUM(cache_write) AS cache_write, ROUND(SUM(cost_usd),4) AS cost_usd "
                              f"FROM llm_usage GROUP BY 1,2 ORDER BY cost_usd DESC")
        by_day = rows(conn, f"SELECT substr(ts,1,10) AS day, {grp} AS stage, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
                            f"ROUND(SUM(cost_usd),4) AS cost_usd FROM llm_usage GROUP BY 1,2 ORDER BY 1 DESC, 2")
        totals = dict(conn.execute("SELECT COUNT(*) AS calls, COALESCE(SUM(input_tokens),0) AS input_tokens, COALESCE(SUM(output_tokens),0) AS output_tokens, "
                                   "COALESCE(SUM(cache_read),0) AS cache_read, COALESCE(SUM(cache_write),0) AS cache_write, "
                                   "ROUND(COALESCE(SUM(cost_usd),0),4) AS cost_usd FROM llm_usage").fetchone())
        reuse = dict(conn.execute("SELECT COUNT(*) AS reuses, COALESCE(SUM(saved_input),0) AS saved_input, COALESCE(SUM(saved_output),0) AS saved_output, "
                                  "ROUND(COALESCE(SUM(saved_cost),0),4) AS saved_cost FROM reuse_log").fetchone())
        qa_stats = dict(conn.execute("SELECT COUNT(*) AS questions, SUM(reused_from IS NOT NULL) AS reused, "
                                     "ROUND(AVG(CASE WHEN reused_from IS NULL THEN cost_usd END),4) AS avg_fresh_question_cost "
                                     "FROM qa_log").fetchone())
        question_total = conn.execute("SELECT COUNT(*) FROM qa_log").fetchone()[0]
        question_items = rows(
            conn,
            "SELECT id, ts, question, approved_question, reused_from, tokens_in, tokens_out, cost_usd, usage_json "
            "FROM qa_log ORDER BY id DESC LIMIT ? OFFSET ?",
            (question_limit, question_offset),
        )
        for item in question_items:
            try:
                question_usage = json.loads(item.pop("usage_json") or "null")
            except json.JSONDecodeError:
                question_usage = None
            if not isinstance(question_usage, dict):
                stages = {}
                if item.get("reused_from") is None:
                    stages["answer"] = {
                        "input_tokens": item.get("tokens_in") or 0,
                        "output_tokens": item.get("tokens_out") or 0,
                        "cache_read_tokens": 0,
                        "cache_write_tokens": 0,
                        "cost_usd": item.get("cost_usd") or 0,
                    }
                question_usage = {"stages": stages, "totals": {
                    "input_tokens": item.get("tokens_in") or 0,
                    "output_tokens": item.get("tokens_out") or 0,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "cost_usd": item.get("cost_usd") or 0,
                }}
            item["usage"] = question_usage
        question_usage = {"items": question_items, "total": question_total,
                          "limit": question_limit, "offset": question_offset}
        recent = rows(conn, "SELECT ts, purpose, model, input_tokens, output_tokens, cache_read, ROUND(cost_usd,5) AS cost_usd, stop_reason "
                            "FROM llm_usage ORDER BY id DESC LIMIT 60")
        request_status = rows(conn, "SELECT status, COUNT(*) AS requests FROM llm_requests GROUP BY status ORDER BY status")
        recent_requests = rows(
            conn,
            "SELECT started, stage, purpose, status, model, request_id, stop_reason, input_tokens, output_tokens, "
            "cache_hit, error FROM llm_requests ORDER BY id DESC LIMIT 50",
        )
        recent_reuse = rows(conn, "SELECT r.ts, r.qa_id, r.reused_from, r.method, r.score, r.saved_input, r.saved_output, r.saved_cost, q.question "
                                  "FROM reuse_log r LEFT JOIN qa_log q ON q.id=r.qa_id ORDER BY r.id DESC LIMIT 30")
        return {"totals": totals, "by_stage": by_stage, "by_day": by_day, "reuse": reuse, "qa": qa_stats,
                "question_usage": question_usage, "recent": recent, "recent_reuse": recent_reuse,
                "request_status": request_status, "recent_requests": recent_requests,
                "pricing": MODELS.get("pricing", {})}
    finally:
        conn.close()


# ---------------------------------------------------------------- index space (metadata review)

@app.get("/api/index/overview")
def api_index_overview():
    conn = connect()
    try:
        q = lambda sql: rows(conn, sql)
        return {
            "files": dict(conn.execute("SELECT COUNT(*) AS files, SUM(kb_relevant='Y') AS y, SUM(kb_relevant='N') AS n, SUM(kb_relevant='Review') AS review, "
                                       "SUM(n_sections) AS sections, SUM(n_chunks) AS chunks, SUM(n_dup_chunks) AS dup_chunks FROM files WHERE deleted=0").fetchone()),
            "indexed_chunks": conn.execute("SELECT COUNT(*) FROM chunks WHERE indexed=1").fetchone()[0],
            "by_extractor": q("SELECT extractor, COUNT(*) AS files, SUM(n_chunks) AS chunks FROM files WHERE deleted=0 GROUP BY 1 ORDER BY 2 DESC"),
            "by_tagger": q("SELECT tagger, COUNT(*) AS files FROM files WHERE deleted=0 GROUP BY 1 ORDER BY 2 DESC"),
            "quality": quality.summary(conn),
            "relations": q("SELECT rel, COUNT(*) AS n FROM relations GROUP BY 1"),
            "lexicon": conn.execute("SELECT COUNT(*) FROM identifier_lexicon").fetchone()[0],
        }
    finally:
        conn.close()


@app.get("/api/index/identifiers")
def api_index_identifiers(q: str = ""):
    conn = connect()
    try:
        like = f"%{q}%"
        return rows(conn, "SELECT fi.identifier, fi.id_type, COUNT(DISTINCT fi.file_id) AS files, SUM(fi.hits) AS hits, SUM(fi.in_name) AS named_files "
                          "FROM file_identifiers fi JOIN files f ON f.id=fi.file_id WHERE f.deleted=0 AND fi.identifier LIKE ? "
                          "GROUP BY 1,2 ORDER BY files DESC, hits DESC LIMIT 400", (like,))
    finally:
        conn.close()


@app.get("/api/index/identifier/{identifier}")
def api_index_identifier(identifier: str):
    conn = connect()
    try:
        return rows(conn, "SELECT f.id, f.path, f.kb_relevant, f.doc_type, fi.hits, fi.in_name FROM file_identifiers fi JOIN files f ON f.id=fi.file_id "
                          "WHERE fi.identifier=? AND f.deleted=0 ORDER BY fi.in_name DESC, fi.hits DESC", (identifier,))
    finally:
        conn.close()


@app.get("/api/index/links")
def api_index_links(rel: str = ""):
    conn = connect()
    try:
        where = "WHERE r.rel=?" if rel else ""
        return rows(conn, f"SELECT r.rel, r.detail, r.src, a.path AS src_path, r.dst, b.path AS dst_path FROM relations r "
                          f"JOIN files a ON a.id=r.src JOIN files b ON b.id=r.dst {where} ORDER BY r.rel, a.path LIMIT 1000",
                    (rel,) if rel else ())
    finally:
        conn.close()


@app.get("/api/index/taxonomy")
def api_index_taxonomy():
    from .config import TAXONOMY
    conn = connect()
    try:
        used = {r[0]: r[1] for r in conn.execute("SELECT doc_type, COUNT(*) FROM files WHERE deleted=0 GROUP BY 1")}
        dom = {r[0]: r[1] for r in conn.execute("SELECT primary_domain, COUNT(*) FROM files WHERE deleted=0 AND kb_relevant='Y' GROUP BY 1")}
        sec = {r[0]: r[1] for r in conn.execute("SELECT value, COUNT(*) FROM file_tags WHERE tag_type='secondary_domain' GROUP BY 1")}
        topics = rows(conn, "SELECT value, COUNT(*) AS files FROM file_tags WHERE tag_type='topic' GROUP BY 1 ORDER BY 2 DESC")
        controlled = set(TAXONOMY.get("topics", []))
        for t in topics:
            t["controlled"] = t["value"] in controlled
        return {"domains": [{"domain": d, "description": desc, "primary": dom.get(d, 0), "secondary": sec.get(d, 0)} for d, desc in TAXONOMY["domains"].items()],
                "doc_types": [{"doc_type": d, "files": used.get(d, 0)} for d in TAXONOMY["doc_types"]],
                "origins": TAXONOMY["origins"], "projects": TAXONOMY.get("projects", {}), "topics": topics}
    finally:
        conn.close()


# ---------------------------------------------------------------- remote (OneDrive / SharePoint) endpoints

@app.get("/api/remote/status")
def api_remote_status():
    from .graph import auth, client_id
    mode = remote_mode()
    a = auth() if (_remote_on() and client_id()) else None
    acct = a.account() if a else None
    target = (SETTINGS.get("sharepoint", {}).get("site_url", "") + " › " + SETTINGS.get("sharepoint", {}).get("library", "")
              + (" › " + SETTINGS["sharepoint"]["folder"] if SETTINGS.get("sharepoint", {}).get("folder") else "")) if mode == "sharepoint" \
        else (SETTINGS.get("onedrive", {}).get("root_folder") if mode == "onedrive" else None)
    conn = connect()
    try:
        recent = rows(conn, "SELECT ts, action, path, detail FROM sync_log WHERE action != 'sync' ORDER BY id DESC LIMIT 60")
        return {"mode": mode, "profile": PROFILE or "default", "target": target, "configured": bool(client_id()),
                "signed_in": acct is not None, "account": acct.get("username") if acct else None,
                "pending_sign_in": a.pending() if a else None, "sign_in_error": a.flow_error if a else None,
                "poll_minutes": _rcfg().get("poll_minutes"), "sync": dict(remote_sync.STATE),
                "items": remote_sync.status(conn), "recent": recent, "source_root": str(source_root())}
    finally:
        conn.close()


@app.post("/api/remote/login")
def api_remote_login():
    from .graph import auth, client_id
    if not _remote_on():
        raise HTTPException(400, "remote.mode is none (local only). Set it to onedrive or sharepoint in the settings profile.")
    if not client_id():
        raise HTTPException(400, "Set MS_CLIENT_ID in .env (README › Sign-in) and restart the app.")
    try:
        return auth().start_device_flow()
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/remote/logout")
def api_remote_logout():
    from .graph import auth, client_id
    if client_id():
        auth().sign_out()
    return {"signed_in": False}


@app.post("/api/remote/sync")
def api_remote_sync(body: dict = Body(default={})):
    if not _signed_in():
        raise HTTPException(400, "Not connected: sign in first.")
    if not run_job(full=bool(body.get("full"))):
        raise HTTPException(409, "a scan or sync is already running")
    return {"started": True}
