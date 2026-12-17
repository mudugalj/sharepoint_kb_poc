"""Single gateway for Claude calls: model config, server-side fallback, usage + cost logging.
The API key is read by the SDK from ANTHROPIC_API_KEY (.env); it is never logged or stored."""
from __future__ import annotations

import hashlib
import json
import threading

import anthropic

from .config import MODELS
from .db import connect, now

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_client = None
_lock = threading.Lock()
_request_slots = threading.BoundedSemaphore(max(1, int(MODELS.get("max_concurrent_requests", 2))))


def client() -> anthropic.Anthropic:
    global _client
    with _lock:
        if _client is None:
            _client = anthropic.Anthropic(max_retries=4, timeout=600)
        return _client


def job_kwargs(job: str, output_format: dict | None = None, thinking_display: str | None = None) -> dict:
    cfg = MODELS[job]
    kw: dict = {"model": cfg["model"], "max_tokens": cfg["max_tokens"]}
    output_config: dict = {}
    if cfg.get("effort"):
        output_config["effort"] = cfg["effort"]
    if output_format:
        output_config["format"] = {"type": "json_schema", "schema": output_format}
    if output_config:
        kw["output_config"] = output_config
    if thinking_display:
        kw["thinking"] = {"type": "adaptive", "display": thinking_display}
    if cfg.get("fallbacks", MODELS.get("use_fallbacks")):
        kw["betas"] = [FALLBACK_BETA]
        kw["fallbacks"] = "default"
    return kw


def request_cache_key(job: str, system, messages, output_format: dict | None = None,
                      thinking_display: str | None = None) -> str:
    payload = {
        "job": job,
        "parameters": job_kwargs(job, output_format, thinking_display),
        "system": system,
        "messages": messages,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def cached_response(job: str, cache_key: str) -> str | None:
    conn = connect()
    try:
        row = conn.execute("SELECT response_text FROM llm_cache WHERE cache_key=? AND job=?", (cache_key, job)).fetchone()
        return row["response_text"] if row else None
    finally:
        conn.close()


def cache_response(job: str, cache_key: str, response_text: str) -> None:
    conn = connect()
    try:
        conn.execute("INSERT OR REPLACE INTO llm_cache(cache_key,job,response_text,created) VALUES (?,?,?,?)",
                     (cache_key, job, response_text, now()))
        conn.commit()
    finally:
        conn.close()


def record_cache_hit(stage: str, cache_key: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO llm_requests(stage,purpose,request_key,status,started,finished,cache_hit) "
            "VALUES (?,?,?,'cached',?,?,1)",
            (stage, stage, cache_key, now(), now()),
        )
        conn.commit()
    finally:
        conn.close()


def _start_request(stage: str, purpose: str, request_key: str, job: str) -> int:
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO llm_requests(stage,purpose,request_key,status,started,model) VALUES (?,?,?,'queued',?,?)",
            (stage, purpose, request_key, now(), MODELS[job]["model"]),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _mark_running(request_id: int) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE llm_requests SET status='running' WHERE id=? AND status='queued'", (request_id,))
        conn.commit()
    finally:
        conn.close()


def _finish_request(request_id: int, msg) -> None:
    usage = getattr(msg, "usage", None)
    model = getattr(msg, "model", "") or ""
    stop_reason = getattr(msg, "stop_reason", None)
    status = "truncated" if stop_reason == "max_tokens" else "failed" if stop_reason == "refusal" else "complete"
    conn = connect()
    try:
        conn.execute(
            "UPDATE llm_requests SET status=?, finished=?, model=?, request_id=?, stop_reason=?, "
            "input_tokens=?, output_tokens=?, cost_usd=? WHERE id=?",
            (status, now(), model, getattr(msg, "_request_id", None), stop_reason,
             getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0,
             cost(model, usage), request_id),
        )
        conn.commit()
    finally:
        conn.close()


def _fail_request(request_id: int, error: Exception) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE llm_requests SET status='failed', finished=?, error=? WHERE id=?",
                     (now(), friendly_error(error)[:500], request_id))
        conn.commit()
    finally:
        conn.close()


def cost(model: str, usage) -> float:
    p = MODELS.get("pricing", {}).get(model)
    if not p or usage is None:
        return 0.0
    g = lambda k: (getattr(usage, k, 0) or 0)
    return (g("input_tokens") * p["input"] + g("output_tokens") * p["output"]
            + g("cache_read_input_tokens") * p["cache_read"] + g("cache_creation_input_tokens") * p["cache_write"]) / 1e6


def log_usage(purpose: str, msg) -> float:
    usage = getattr(msg, "usage", None)
    model = getattr(msg, "model", "") or ""
    c = cost(model, usage)
    g = lambda k: (getattr(usage, k, 0) or 0) if usage else 0
    conn = connect()
    try:
        conn.execute("INSERT INTO llm_usage(ts,purpose,model,input_tokens,output_tokens,cache_read,cache_write,cost_usd,request_id,stop_reason)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (now(), purpose, model, g("input_tokens"), g("output_tokens"), g("cache_read_input_tokens"),
                      g("cache_creation_input_tokens"), c, getattr(msg, "_request_id", None), getattr(msg, "stop_reason", None)))
        conn.commit()
    finally:
        conn.close()
    return c


def create(job: str, purpose: str, system, messages, output_format: dict | None = None):
    kw = job_kwargs(job, output_format)
    request_key = request_cache_key(job, system, messages, output_format)
    request_id = _start_request(job, purpose, request_key, job)
    try:
        with _request_slots:
            _mark_running(request_id)
            msg = client().beta.messages.create(system=system, messages=messages, **kw)
    except Exception as e:
        _fail_request(request_id, e)
        raise
    _finish_request(request_id, msg)
    log_usage(purpose, msg)
    return msg


def stream(job: str, system, messages, output_format: dict | None = None, thinking_display: str = "summarized",
           purpose: str | None = None):
    """Track a streamed request while limiting concurrent calls; caller logs final usage."""
    return _TrackedStream(job, purpose or job, system, messages, output_format, thinking_display)


class _TrackedStream:
    def __init__(self, job, purpose, system, messages, output_format, thinking_display):
        self.job = job
        self.purpose = purpose
        self.system = system
        self.messages = messages
        self.output_format = output_format
        self.thinking_display = thinking_display
        self.request_id = None
        self.manager = None
        self.stream_ = None
        self.finished = False

    def __enter__(self):
        key = request_cache_key(self.job, self.system, self.messages, self.output_format, self.thinking_display)
        self.request_id = _start_request(self.job, self.purpose, key, self.job)
        _request_slots.acquire()
        try:
            _mark_running(self.request_id)
            kw = job_kwargs(self.job, self.output_format, self.thinking_display)
            self.manager = client().beta.messages.stream(system=self.system, messages=self.messages, **kw)
            self.stream_ = self.manager.__enter__()
            return self
        except Exception as e:
            if self.request_id is not None:
                _fail_request(self.request_id, e)
                self.finished = True
            _request_slots.release()
            raise

    def __iter__(self):
        return iter(self.stream_)

    def __getattr__(self, name):
        return getattr(self.stream_, name)

    def get_final_message(self):
        msg = self.stream_.get_final_message()
        _finish_request(self.request_id, msg)
        self.finished = True
        return msg

    def __exit__(self, exc_type, exc, tb):
        try:
            result = self.manager.__exit__(exc_type, exc, tb)
        except Exception as e:
            if not self.finished:
                _fail_request(self.request_id, e)
                self.finished = True
            raise
        finally:
            if not self.finished and self.request_id is not None:
                error = exc if isinstance(exc, Exception) else RuntimeError("stream closed before final message")
                _fail_request(self.request_id, error)
                self.finished = True
            _request_slots.release()
        return result


RL_HEADERS = ("anthropic-ratelimit-requests-remaining", "anthropic-ratelimit-tokens-remaining",
              "anthropic-ratelimit-input-tokens-remaining", "anthropic-ratelimit-output-tokens-remaining",
              "anthropic-ratelimit-tokens-reset", "retry-after", "request-id")


def rate_headers(stream) -> dict:
    """Rate-limit headroom from the HTTP response of a stream (best effort)."""
    resp = getattr(stream, "response", None)
    headers = getattr(resp, "headers", None)
    if not headers:
        return {}
    return {h.replace("anthropic-ratelimit-", ""): headers.get(h) for h in RL_HEADERS if headers.get(h) is not None}


def friendly_error(e: Exception) -> str:
    """Readable message for API failures (rate limit, credit, overload)."""
    if isinstance(e, anthropic.RateLimitError):
        ra = e.response.headers.get("retry-after") if getattr(e, "response", None) is not None else None
        return f"Rate limited by the Claude API after automatic retries. Try again in {ra or 'a few'} seconds."
    if isinstance(e, anthropic.APIStatusError):
        msg = str(getattr(e, "message", e))
        if "credit balance" in msg:
            return "Claude API credit balance is too low. Top up in the Claude Console (Plans & Billing), then retry."
        if e.status_code == 529 or "overloaded" in msg.lower():
            return "Claude API is overloaded right now; please retry shortly."
        return f"Claude API error {e.status_code}: {msg[:300]}"
    if isinstance(e, anthropic.APIConnectionError):
        return "Could not reach the Claude API (network)."
    return f"{type(e).__name__}: {e}"


def text_of(msg) -> str:
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
