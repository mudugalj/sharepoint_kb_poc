"""SQLite store: register, hierarchy (file -> section -> chunk), tags, links, FTS5 indexes, logs."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import db_path

TOKENIZE = "porter unicode61 tokenchars '_'"

SCHEMA = f"""
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,          -- relative to the scan root, '/' separated
  name TEXT, ext TEXT, folder TEXT,
  size INTEGER, mtime REAL, content_hash TEXT,
  status TEXT,                        -- Inventoried | Extracted | Tagged | Indexed | Skipped | Error
  skip_reason TEXT,
  extractor TEXT, outline TEXT, text_chars INTEGER DEFAULT 0,
  kb_relevant TEXT,                   -- Y | N | Review
  relevance_source TEXT,              -- rules | llm | human
  primary_domain TEXT, doc_type TEXT, project TEXT, origin TEXT,
  summary TEXT, confidence REAL, reason TEXT,
  duplicate_of INTEGER, superseded_by INTEGER,
  tagger TEXT, tagged_hash TEXT, human_override TEXT,   -- JSON of fields a reviewer set; kept across rescans
  n_sections INTEGER DEFAULT 0, n_chunks INTEGER DEFAULT 0, n_dup_chunks INTEGER DEFAULT 0,
  quality_flags TEXT,                 -- JSON list of metadata-quality warnings
  error TEXT, first_seen TEXT, scanned_at TEXT, tagged_at TEXT, deleted INTEGER DEFAULT 0,
  prepared_from INTEGER               -- source file id when this row represents a prepared copy
);

CREATE TABLE IF NOT EXISTS file_tags(
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  tag_type TEXT NOT NULL,             -- secondary_domain | topic | regulation | system | identifier
  value TEXT NOT NULL,
  PRIMARY KEY(file_id, tag_type, value)
);
CREATE INDEX IF NOT EXISTS ix_tags_value ON file_tags(tag_type, value);

CREATE TABLE IF NOT EXISTS file_identifiers(
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  identifier TEXT NOT NULL, id_type TEXT, hits INTEGER, in_name INTEGER DEFAULT 0,
  PRIMARY KEY(file_id, identifier)
);
CREATE INDEX IF NOT EXISTS ix_fid_ident ON file_identifiers(identifier);

CREATE TABLE IF NOT EXISTS identifier_lexicon(
  identifier TEXT PRIMARY KEY, id_type TEXT, label TEXT, source TEXT
);

CREATE TABLE IF NOT EXISTS sections(
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  parent_id INTEGER, level INTEGER, ordinal INTEGER,
  title TEXT, heading_path TEXT, locator TEXT, kind TEXT,
  n_rows INTEGER, fingerprint TEXT, dup_of_section INTEGER
);
CREATE INDEX IF NOT EXISTS ix_sections_file ON sections(file_id);

CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  section_id INTEGER, ordinal INTEGER,
  locator TEXT, heading_path TEXT, text TEXT, text_hash TEXT,
  dup_of INTEGER, indexed INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_chunks_file ON chunks(file_id);
CREATE INDEX IF NOT EXISTS ix_chunks_hash ON chunks(text_hash);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, heading, context, expand, tokenize="{TOKENIZE}");
CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(name, path, summary, tags, tokenize="{TOKENIZE}");

CREATE TABLE IF NOT EXISTS relations(
  src INTEGER NOT NULL, dst INTEGER NOT NULL, rel TEXT NOT NULL, detail TEXT,
  PRIMARY KEY(src, dst, rel)
);

CREATE TABLE IF NOT EXISTS tag_cache(cache_key TEXT PRIMARY KEY, result TEXT, created TEXT);

CREATE TABLE IF NOT EXISTS llm_usage(
  id INTEGER PRIMARY KEY, ts TEXT, purpose TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER,
  cost_usd REAL, request_id TEXT, stop_reason TEXT
);

CREATE TABLE IF NOT EXISTS llm_requests(
  id INTEGER PRIMARY KEY, stage TEXT NOT NULL, purpose TEXT NOT NULL, request_key TEXT NOT NULL,
  status TEXT NOT NULL, started TEXT NOT NULL, finished TEXT, model TEXT, request_id TEXT,
  stop_reason TEXT, input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
  cost_usd REAL DEFAULT 0, cache_hit INTEGER DEFAULT 0, error TEXT
);
CREATE INDEX IF NOT EXISTS ix_llm_requests_stage_status ON llm_requests(stage, status, started);

CREATE TABLE IF NOT EXISTS llm_cache(
  cache_key TEXT PRIMARY KEY, job TEXT NOT NULL, response_text TEXT NOT NULL, created TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scans(
  id INTEGER PRIMARY KEY, started TEXT, finished TEXT, root TEXT, mode TEXT, stats TEXT
);

CREATE TABLE IF NOT EXISTS scan_file_timings(
  scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL,
  path TEXT NOT NULL,
  phase TEXT NOT NULL,
  seconds REAL NOT NULL,
  outcome TEXT NOT NULL,
  PRIMARY KEY(scan_id, sequence)
);

CREATE TABLE IF NOT EXISTS prescan_recommendations(
  file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
  source_hash TEXT NOT NULL,
  status TEXT NOT NULL,               -- analyzing | ready | approved | rejected | stale | unsupported | error
  recommendation TEXT,                -- JSON model recommendations and analysis coverage
  prepared_path TEXT,
  prepared_file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  cost_usd REAL DEFAULT 0,
  error TEXT,
  updated TEXT NOT NULL,
  approved_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_prescan_status ON prescan_recommendations(status, updated);

CREATE TABLE IF NOT EXISTS text2sql_log(
  id INTEGER PRIMARY KEY,
  created TEXT NOT NULL,
  question TEXT NOT NULL,
  generated_sql TEXT,
  status TEXT NOT NULL,
  result_rows INTEGER DEFAULT 0,
  error TEXT
);
CREATE TABLE IF NOT EXISTS qa_log(
  id INTEGER PRIMARY KEY, ts TEXT, question TEXT, plan TEXT, approved_question TEXT,
  answer TEXT, sources TEXT, feedback TEXT
);

CREATE TABLE IF NOT EXISTS reuse_log(
  id INTEGER PRIMARY KEY, ts TEXT, qa_id INTEGER, reused_from INTEGER, method TEXT, score REAL,
  saved_input INTEGER, saved_output INTEGER, saved_cost REAL
);

-- OneDrive sync: every item under the synced folder, tracked by its Graph id (paths can change)
CREATE TABLE IF NOT EXISTS remote_items(
  id TEXT PRIMARY KEY, parent_id TEXT, name TEXT, is_folder INTEGER,
  ctag TEXT, etag TEXT, sha1 TEXT, size INTEGER, web_url TEXT, modified TEXT,
  meta_raw TEXT,                      -- KB metadata as last seen remotely (OneDrive Description text / JSON of SharePoint KB_* columns)
  desc_hash TEXT,                     -- hash of the KB metadata we last wrote / accepted; differs => someone edited it
  local_path TEXT,                    -- path in the mirror (= files.path) the last time we synced
  file_id INTEGER, synced_at TEXT, pushed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_remote_file ON remote_items(file_id);
CREATE TABLE IF NOT EXISTS sync_state(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sync_log(id INTEGER PRIMARY KEY, ts TEXT, run INTEGER, action TEXT, path TEXT, detail TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        rcols = {r[1] for r in conn.execute("PRAGMA table_info(remote_items)")}
        if rcols and "meta_raw" not in rcols:      # sync cache from an older layout: relisted on the next sync
            conn.execute("DROP TABLE remote_items")
            conn.execute("DELETE FROM sync_state WHERE key LIKE 'delta:%'")
        fts_cols = [r[1] for r in conn.execute("PRAGMA table_info(chunks_fts)")]
        if fts_cols and "expand" not in fts_cols:   # older index layout: rebuilt on the next scan
            conn.execute("DROP TABLE chunks_fts")
        conn.executescript(SCHEMA)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(files)")}
        if "prepared_from" not in cols:
            conn.execute("ALTER TABLE files ADD COLUMN prepared_from INTEGER")
        if "in_name" not in {r[1] for r in conn.execute("PRAGMA table_info(file_identifiers)")}:
            conn.execute("ALTER TABLE file_identifiers ADD COLUMN in_name INTEGER DEFAULT 0")
        qcols = {r[1] for r in conn.execute("PRAGMA table_info(qa_log)")}
        for col, typ in (("answer_json", "TEXT"), ("metrics_json", "TEXT"), ("feedback_note", "TEXT"), ("feedback_ts", "TEXT"),
                         ("reused_from", "INTEGER"), ("identifiers", "TEXT"), ("tokens_in", "INTEGER"), ("tokens_out", "INTEGER"),
                         ("cost_usd", "REAL"), ("model", "TEXT"), ("usage_json", "TEXT"),
                         ("answer_cache_key", "TEXT"), ("completion_status", "TEXT NOT NULL DEFAULT 'complete'")):
            if col not in qcols:
                conn.execute(f"ALTER TABLE qa_log ADD COLUMN {col} {typ}")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_qa_answer_cache ON qa_log(answer_cache_key, completion_status)")
        if "tagged_hash" not in cols:
            conn.execute("ALTER TABLE files ADD COLUMN tagged_hash TEXT")
        if "quality_flags" not in cols:
            conn.execute("ALTER TABLE files ADD COLUMN quality_flags TEXT")
        if "text_hash" not in cols:
            # hash of the extracted text: re-tag only when the text changes, not when only the bytes do
            # (e.g. SharePoint writing column values into Office files). Existing tags stay valid.
            conn.execute("ALTER TABLE files ADD COLUMN text_hash TEXT")
            for (fid,) in conn.execute("SELECT id FROM files WHERE n_chunks>0").fetchall():
                conn.execute("UPDATE files SET text_hash=? WHERE id=?", (text_hash(conn, fid), fid))
            conn.execute("UPDATE files SET tagged_hash=text_hash WHERE text_hash IS NOT NULL AND tagged_hash=content_hash")


def text_hash(conn, file_id: int) -> str:
    import hashlib
    h = hashlib.sha256()
    for (t,) in conn.execute("SELECT text FROM chunks WHERE file_id=? ORDER BY id", (file_id,)):
        h.update((t or "").encode())
        h.update(b"\x00")
    return h.hexdigest()


@contextmanager
def session():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def rows(conn, sql: str, params=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn, sql: str, params=()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None
