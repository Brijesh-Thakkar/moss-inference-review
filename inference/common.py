"""Shared plumbing: credentials, JSONL logging, cost/budget guard, request runners.

Secrets: the API key (`<project_id>:<project_key>`) is built in memory only. It is
never put in a logged field, and every logged string is scrubbed for it anyway.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import time
from collections import Counter
from typing import Any

import httpx
from dotenv import load_dotenv

from .pricing import RETRIEVAL_USD, price

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULTS_DIR = ROOT / "results" / "inference"
BASE_URL = "https://inference.moss.dev/v1"

load_dotenv(ROOT / ".env")


def creds() -> tuple[str, str]:
    return os.environ["MOSS_PROJECT_ID"], os.environ["MOSS_PROJECT_KEY"]


def _api_key() -> str:
    pid, key = creds()
    return f"{pid}:{key}"


def _scrub(obj: Any) -> Any:
    """Remove the project key from anything about to be logged."""
    key = os.environ.get("MOSS_PROJECT_KEY") or ""
    if not key:
        return obj
    s = json.dumps(obj, ensure_ascii=False, default=str)
    if key in s:
        s = s.replace(key, "***REDACTED***")
        return json.loads(s)
    return obj


def openai_client():
    from openai import OpenAI

    # max_retries=0 so documented refusals/errors are observed as-is.
    return OpenAI(base_url=BASE_URL, api_key=_api_key(), max_retries=0, timeout=180)


def http_client() -> httpx.Client:
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {_api_key()}"},
        timeout=httpx.Timeout(180.0, connect=15.0),
        http2=False,
    )


def moss_client():
    from moss import MossClient

    pid, key = creds()
    return MossClient(pid, key)


def base_args(desc: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=desc)
    p.add_argument("--budget", type=float, default=1.0, help="hard stop if estimated spend (USD) exceeds this")
    return p


class BudgetExceeded(RuntimeError):
    pass


# ---------------------------------------------------------------- usage / cost

def norm_usage(u: dict | None) -> dict | None:
    """Normalise Responses / Chat Completions usage into one shape."""
    if not u:
        return None
    inp = u.get("input_tokens", u.get("prompt_tokens"))
    out = u.get("output_tokens", u.get("completion_tokens"))
    det = u.get("input_tokens_details") or u.get("prompt_tokens_details") or {}
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cached_tokens": det.get("cached_tokens"),
        "total_tokens": u.get("total_tokens"),
        "raw": u,
    }


def estimate_cost(model: str, usage: dict | None, retrieval: bool) -> tuple[float, dict]:
    """usage x models.md price table (+ $0.50/1k retrievals). Cache-write tokens are
    not reported in usage, so vendor cache-write charges cannot be included."""
    (_, p_in, p_cached, _p_write, p_out), known = price(model)
    note = {"price_known": known}
    cost = 0.0
    if usage:
        inp = usage.get("input_tokens") or 0
        cached = usage.get("cached_tokens") or 0
        out = usage.get("output_tokens") or 0
        cost += ((inp - cached) * p_in + cached * p_cached + out * p_out) / 1e6
        if inp == 0 and retrieval:
            retrieval = False  # reply-cache hit: 0 prompt tokens, not a retrieval
            note["reply_cache_hit"] = True
    if retrieval:
        cost += RETRIEVAL_USD
    return cost, note


# ---------------------------------------------------------------- run / logging

class Run:
    """One test run: appends JSONL, tracks spend and errors, enforces --budget."""

    def __init__(self, test: str, budget: float, subdir: str | None = None):
        self.test = test
        self.budget = budget
        self.spent = 0.0
        self.requests = 0
        self.errors: Counter = Counter()
        out_dir = RESULTS_DIR / subdir if subdir else RESULTS_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        self.path = out_dir / f"{test}.jsonl"
        self._f = self.path.open("a", encoding="utf-8")

    def write(self, rec: dict) -> None:
        rec = {"timestamp": dt.datetime.now(dt.timezone.utc).isoformat(), "test": self.test, **rec}
        self._f.write(json.dumps(_scrub(rec), ensure_ascii=False, default=str) + "\n")
        self._f.flush()

    def record_request(self, rec: dict) -> dict:
        self.requests += 1
        if rec.get("status") is None or rec["status"] >= 400 or rec.get("stream_error"):
            err = rec.get("error") or rec.get("stream_error") or {}
            e = err.get("error", err) if isinstance(err, dict) else {}
            code = (e.get("code") or e.get("type") if isinstance(e, dict) else None) or f"http_{rec.get('status')}"
            self.errors[code] += 1
        cost = rec.get("est_cost_usd") or 0.0
        self.spent += cost
        rec["run_spend_usd"] = round(self.spent, 6)
        self.write(rec)
        if self.spent > self.budget:
            raise BudgetExceeded(f"estimated spend ${self.spent:.4f} exceeds budget ${self.budget:.2f}")
        return rec

    def guard(self, est_next: float) -> None:
        """Refuse to send a request whose worst-case cost would cross the budget."""
        if self.spent + est_next > self.budget:
            raise BudgetExceeded(
                f"next request (worst case ${est_next:.4f}) would push spend ${self.spent:.4f} past budget ${self.budget:.2f}"
            )

    def summary(self) -> str:
        errs = dict(self.errors) if self.errors else "none"
        line = f"[summary] {self.test}: requests={self.requests} errors={errs} est_spend=${self.spent:.4f} (budget ${self.budget:.2f}) -> {self.path.relative_to(ROOT)}"
        self.write({"kind": "summary", "requests": self.requests, "errors": dict(self.errors), "est_spend_usd": self.spent})
        self._f.close()
        return line


def worst_case_cost(model: str, approx_input_tokens: int, max_out: int, retrieval: bool = False) -> float:
    (_, p_in, _, _, p_out), _ = price(model)
    return (approx_input_tokens * p_in + max_out * p_out) / 1e6 + (RETRIEVAL_USD if retrieval else 0)


def _resp_headers(h: httpx.Headers) -> dict:
    out = {
        "x_moss_request_id": h.get("x-moss-request-id"),
        "x_moss_retrieve_ms": h.get("x-moss-retrieve-ms"),
        "ratelimit": {k: v for k, v in h.items() if k.lower().startswith("x-ratelimit-")},
    }
    for k in ("retry-after", "x-should-retry"):
        if k in h:
            out[k.replace("-", "_")] = h[k]
    return out


# ---------------------------------------------------------------- raw httpx runner

def _extract_text_responses(body: dict) -> str:
    parts = []
    for item in body.get("output") or []:
        if item.get("type") == "message":
            for c in item.get("content") or []:
                if c.get("type") == "output_text":
                    parts.append(c.get("text", ""))
    return "".join(parts)


def _extract_text_chat(body: dict) -> str:
    ch = body.get("choices") or []
    return (ch[0].get("message") or {}).get("content") or "" if ch else ""


def call(
    run: Run,
    *,
    endpoint: str,  # "responses" | "chat"
    model: str,
    body: dict,
    stream: bool,
    moss_headers: dict | None = None,
    client: httpx.Client,
    extra: dict | None = None,
    max_text_chunks: int | None = None,
    est_input_tokens: int = 500,
    retries_429: int = 3,
) -> dict:
    """Send one request, time it (TTFT = first text delta), log one JSONL line.

    moss_headers: only X-Moss-* / X-Request-Id headers; these are logged (no secrets).
    max_text_chunks: close the stream after this many text deltas (stream_abort).
    """
    path = "/responses" if endpoint == "responses" else "/chat/completions"
    payload = {"model": model, **body, "stream": stream}
    max_out = body.get("max_output_tokens") or body.get("max_tokens") or 1024
    hdrs = dict(moss_headers or {})
    retrieval = bool(hdrs.get("X-Moss-Indexes")) and hdrs.get("X-Moss-Retrieve", "on") != "off"
    run.guard(worst_case_cost(model, est_input_tokens, max_out, retrieval))

    for attempt in range(retries_429 + 1):
        rec = _do_call(client, path, payload, hdrs, stream, endpoint, max_text_chunks)
        if rec["status"] == 429 and attempt < retries_429:
            ra = float(rec["headers"].get("retry_after") or 2 ** attempt)
            rec["note"] = f"429, retrying after {ra}s"
            _finalise(run, rec, model, endpoint, path, stream, body, hdrs, retrieval, extra)
            time.sleep(min(ra, 60))
            continue
        return _finalise(run, rec, model, endpoint, path, stream, body, hdrs, retrieval, extra)
    raise AssertionError("unreachable")


def _finalise(run, rec, model, endpoint, path, stream, body, hdrs, retrieval, extra):
    usage = norm_usage(rec.pop("usage_raw", None))
    if rec["status"] == 200 and not rec.get("stream_error"):
        cost, note = estimate_cost(model, usage, retrieval)
        if usage is None and rec.get("aborted"):
            # no usage reported on an aborted stream: book the worst case so the guard stays safe
            mo = body.get("max_output_tokens") or body.get("max_tokens") or 1024
            cost = worst_case_cost(model, 500, mo, retrieval)
            note["cost_basis"] = "worst_case_no_usage"
    else:
        cost, note = 0.0, {"cost_basis": "error_assumed_unbilled"}
    full = {
        "model": model,
        "endpoint": path,
        "stream": stream,
        "params": {k: v for k, v in body.items() if k not in ("input", "messages")},
        "prompt": body.get("input", body.get("messages")),
        "moss_headers": hdrs,
        "status": rec["status"],
        **rec["headers"],
        "ttft_ms": rec.get("ttft_ms"),
        "total_ms": rec["total_ms"],
        "usage": usage,
        "error": rec.get("error"),
        "stream_error": rec.get("stream_error"),
        "output_text": rec.get("text"),
        "response_model": rec.get("response_model"),
        "est_cost_usd": round(cost, 8),
        "cost_note": note,
        **({k: rec[k] for k in ("aborted", "text_chunks", "events_seen", "body_extra", "note", "function_calls") if k in rec}),
        **(extra or {}),
    }
    out = run.record_request(full)
    out["_body"] = rec.get("_body")  # full parsed body for callers; not logged
    return out


_STD_RESPONSE_KEYS = {
    "id", "object", "created_at", "created", "model", "output", "status", "usage", "error",
    "incomplete_details", "instructions", "metadata", "parallel_tool_calls", "temperature",
    "tool_choice", "tools", "top_p", "store", "text", "reasoning", "max_output_tokens",
    "choices", "system_fingerprint", "service_tier", "truncation", "user", "background",
    "previous_response_id", "output_text",
}


def _do_call(client, path, payload, hdrs, stream, endpoint, max_text_chunks) -> dict:
    t0 = time.perf_counter()
    rec: dict = {"ttft_ms": None, "text": ""}
    if not stream:
        try:
            r = client.post(path, json=payload, headers=hdrs)
        except httpx.HTTPError as e:
            return {**rec, "status": None, "headers": {}, "total_ms": (time.perf_counter() - t0) * 1000,
                    "error": {"type": "transport", "message": repr(e)}}
        rec["total_ms"] = (time.perf_counter() - t0) * 1000
        rec["status"] = r.status_code
        rec["headers"] = _resp_headers(r.headers)
        try:
            b = r.json()
        except ValueError:
            b = {"raw": r.text[:2000]}
        if r.status_code >= 400:
            rec["error"] = b
            return rec
        rec["usage_raw"] = b.get("usage")
        rec["response_model"] = b.get("model")
        rec["text"] = _extract_text_responses(b) if endpoint == "responses" else _extract_text_chat(b)
        extra_keys = {k: b[k] for k in b if k not in _STD_RESPONSE_KEYS}
        if extra_keys:
            rec["body_extra"] = extra_keys
        if endpoint == "responses":
            fcs = [o for o in b.get("output") or [] if o.get("type") != "message"]
            if fcs:
                rec["function_calls"] = fcs
        rec["_body"] = b
        return rec

    # ---- streaming
    text_chunks = 0
    events = Counter()
    try:
        with client.stream("POST", path, json=payload, headers=hdrs) as r:
            rec["status"] = r.status_code
            rec["headers"] = _resp_headers(r.headers)
            if r.status_code >= 400:
                r.read()
                try:
                    rec["error"] = r.json()
                except ValueError:
                    rec["error"] = {"raw": r.text[:2000]}
                rec["total_ms"] = (time.perf_counter() - t0) * 1000
                return rec
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    events["[DONE]"] += 1
                    break
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                delta = None
                if endpoint == "responses":
                    et = ev.get("type", "?")
                    events[et] += 1
                    if et == "response.output_text.delta":
                        delta = ev.get("delta")
                    elif et in ("response.completed", "response.incomplete", "response.failed"):
                        resp = ev.get("response") or {}
                        rec["usage_raw"] = resp.get("usage")
                        rec["response_model"] = resp.get("model")
                        if et == "response.failed":
                            rec["stream_error"] = resp.get("error") or {"type": "response.failed"}
                        if et == "response.incomplete":
                            rec["incomplete_details"] = resp.get("incomplete_details")
                else:
                    events["chunk"] += 1
                    if "error" in ev:
                        rec["stream_error"] = ev["error"]
                    if ev.get("usage"):
                        rec["usage_raw"] = ev["usage"]
                    rec["response_model"] = ev.get("model") or rec.get("response_model")
                    ch = ev.get("choices") or []
                    if ch:
                        delta = (ch[0].get("delta") or {}).get("content")
                if delta:
                    if rec["ttft_ms"] is None:
                        rec["ttft_ms"] = (time.perf_counter() - t0) * 1000
                    rec["text"] += delta
                    text_chunks += 1
                    if max_text_chunks and text_chunks >= max_text_chunks:
                        rec["aborted"] = True
                        break  # leaving the context manager closes the connection
    except httpx.HTTPError as e:
        rec.setdefault("status", None)
        rec.setdefault("headers", {})
        rec["error"] = {"type": "transport", "message": repr(e)}
    rec["total_ms"] = (time.perf_counter() - t0) * 1000
    rec["text_chunks"] = text_chunks
    rec["events_seen"] = dict(events)
    return rec


# ---------------------------------------------------------------- openai SDK runner

def sdk_call(run: Run, *, endpoint: str, model: str | None, params: dict, fn, extra: dict | None = None,
             retrieval: bool = False, est_input_tokens: int = 500) -> dict:
    """Run an openai-SDK `with_raw_response` call, log it. Returns record + parsed object."""
    import openai

    max_out = params.get("max_output_tokens") or params.get("max_tokens") or 256
    if model:
        run.guard(worst_case_cost(model, est_input_tokens, max_out, retrieval))
    t0 = time.perf_counter()
    parsed, status, headers, err = None, None, {}, None
    try:
        raw = fn()
        status = raw.status_code
        headers = _resp_headers(raw.headers)
        parsed = raw.parse()
    except openai.APIStatusError as e:
        status = e.status_code
        headers = _resp_headers(e.response.headers)
        try:
            err = e.response.json()
        except ValueError:
            err = {"raw": e.response.text[:2000]}
    except openai.APIConnectionError as e:
        err = {"type": "transport", "message": repr(e)}
    total = (time.perf_counter() - t0) * 1000

    usage = None
    text = None
    if parsed is not None and hasattr(parsed, "model_dump"):
        d = parsed.model_dump()
        usage = norm_usage(d.get("usage"))
        text = getattr(parsed, "output_text", None) if endpoint == "/responses" else None
        if endpoint == "/chat/completions" and d.get("choices"):
            text = d["choices"][0]["message"].get("content")
    cost, note = estimate_cost(model, usage, retrieval) if (status == 200 and model) else (0.0, {})
    rec = {
        "model": model,
        "endpoint": endpoint,
        "stream": False,
        "params": {k: v for k, v in params.items() if k not in ("input", "messages")},
        "prompt": params.get("input", params.get("messages")),
        "status": status,
        **headers,
        "ttft_ms": None,
        "total_ms": total,
        "usage": usage,
        "error": err,
        "output_text": text,
        "est_cost_usd": round(cost, 8),
        "cost_note": note,
        **(extra or {}),
    }
    rec = run.record_request(rec)
    return {**rec, "_parsed": parsed}


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def main_wrapper(run: Run, body) -> None:
    """Run `body()`, always print the one-line summary, surface budget stops."""
    try:
        body()
    except BudgetExceeded as e:
        print(f"\n!! HARD STOP: {e}")
    finally:
        print(run.summary())
