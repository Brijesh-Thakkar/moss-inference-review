"""Compute our side of the Portal reconciliation from the JSONL logs (no API calls).
Usage: python scripts/reconcile_portal.py   -> prints JSON used in results/portal_reconciliation.md"""

import collections as C
import glob
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def jl(path):
    return [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]


def inference():
    recs = []
    for f in sorted(glob.glob(str(ROOT / "results/inference/*.jsonl")) + glob.glob(str(ROOT / "results/inference/followups/*.jsonl"))):
        for r in jl(f):
            r["_file"] = Path(f).name
            recs.append(r)
    inf = [r for r in recs if r.get("endpoint") in ("/responses", "/chat/completions") and "status" in r]
    sent = [r for r in inf if r["status"] is not None]  # status None = transport error, never answered by the server
    hit = lambda r: r["status"] == 200 and (r.get("usage") or {}).get("input_tokens") == 0  # reply-cache hit: 0 prompt tokens
    idx = [r for r in inf if (r.get("moss_headers") or {}).get("X-Moss-Indexes")]
    retrieve_off = [r for r in idx if (r.get("moss_headers") or {}).get("X-Moss-Retrieve") == "off"]
    tok = C.defaultdict(lambda: {"requests": 0, "input_incl_cached": 0, "cached": 0, "output": 0, "output_excl_cache_hits": 0})
    for r in inf:
        u = r.get("usage") or {}
        t = tok[r["model"]]
        t["requests"] += 1
        t["input_incl_cached"] += u.get("input_tokens") or 0
        t["cached"] += u.get("cached_tokens") or 0
        t["output"] += u.get("output_tokens") or 0
        if not hit(r):
            t["output_excl_cache_hits"] += u.get("output_tokens") or 0
    for t in tok.values():
        t["input_uncached"] = t["input_incl_cached"] - t["cached"]
    # client TTFT p50 as reported in REPORT.md: sanity.jsonl, row "moss/fastlane-1 | responses | stream" (n=20)
    sanity = next(r for r in recs if r.get("kind") == "a_latency_fixed")
    row = next(x for x in sanity["rows"] if x["config"] == "moss/fastlane-1 | responses | stream")
    return {
        "inference_requests_logged": len(inf),
        "inference_requests_answered_by_server": len(sent),
        "transport_errors_no_response": len(inf) - len(sent),
        "status_counts": dict(C.Counter(r["status"] for r in inf)),
        "http_4xx": [{"file": r["_file"], "model": r["model"], "status": r["status"],
                      "message": ((r.get("error") or {}).get("error") or {}).get("message")} for r in inf if (r["status"] or 0) >= 400],
        "requests_with_x_moss_indexes": len(idx),
        "of_which_retrieve_off": len(retrieve_off),
        "of_which_reply_cache_hits": sum(1 for r in idx if hit(r)),
        "server_retrievals": len(idx) - len(retrieve_off) - sum(1 for r in idx if hit(r)),
        "reply_cache_hits_total": sum(1 for r in inf if hit(r)),
        "tokens_by_model": tok,
        "client_ttft_p50_ms_fastlane_responses_stream": round(row["ttft_p50"], 1),
        "client_ttft_n": row["ttft_n"],
        "est_cost_usd_from_docs_prices": round(sum(r.get("est_cost_usd") or 0 for r in inf), 4),
        "docs_written": {
            "grounding_create": 15,
            "upserts_1_doc_each": sum(1 for r in recs if r.get("kind") in ("index_update", "job")),
            "index_scale_creates": sum(r.get("docs") or 0 for r in recs if r.get("kind") == "create"),
            "index_limit_creates_2_docs_each": 2 * sum(1 for r in recs if r.get("kind") == "create_attempt" and r.get("ok")),
        },
        "sdk_index_cap_errors": sum(1 for r in recs if r.get("kind") == "create_attempt" and r.get("ok") is False),
    }


def tasks():
    req = jl(ROOT / "results/tasks/requests.jsonl")
    created = [r for r in req if r.get("method") == "POST" and r.get("path") == "/tasks" and r.get("status") == 202]
    usage = {}
    for s in jl(ROOT / "results/tasks/summary.jsonl"):
        if s["kind"] == "run" and s.get("task_id"):
            usage[s["task_id"]] = (s["model"], s.get("usage") or {}, s.get("status"))
    for f in glob.glob(str(ROOT / "results/tasks/CONC/*/tasks.json")):
        for tid, t in json.load(open(f, encoding="utf-8")).items():
            usage[tid] = (t.get("model"), t.get("usage") or {}, t.get("status"))
    agg = C.defaultdict(lambda: C.defaultdict(float))
    for model, u, _ in usage.values():
        a = agg[model]
        a["tasks"] += 1
        for k in ("model_calls", "input_tokens", "cached_input_tokens", "output_tokens", "browser_minutes"):
            a[k] += u.get(k) or 0
        for k, v in (u.get("cost") or {}).items():
            if isinstance(v, (int, float)):
                a["cost_" + k] += v
    for a in agg.values():
        a["input_uncached"] = a["input_tokens"] - a["cached_input_tokens"]
    total = C.defaultdict(float)
    for a in agg.values():
        for k, v in a.items():
            total[k] += v
    errs = C.Counter((r["method"], "/tasks" if r["path"] == "/tasks" else r["path"].split("/")[-1], r["status"])
                     for r in req if r.get("method") and (r.get("status") or 0) >= 400)
    return {
        "tasks_created_202": len(created),
        "first_create_utc": created[0]["timestamp"], "last_create_utc": created[-1]["timestamp"],
        "tasks_with_usage": len(usage),
        "final_status_counts": dict(C.Counter(s for *_, s in usage.values())),
        "by_model": {m: {k: round(v, 4) for k, v in a.items()} for m, a in agg.items()},
        "total": {k: round(v, 4) for k, v in total.items()},
        "tasks_api_4xx": {f"{m} {p} {s}": n for (m, p, s), n in errs.items()},
    }


def cold_start():
    out = {}
    for f in sorted(glob.glob(str(ROOT / "results/cold_start_*.txt"))):
        out[Path(f).name] = open(f, encoding="utf-8").read().strip().splitlines()
    return out


if __name__ == "__main__":
    print(json.dumps({"inference": inference(), "tasks": tasks(), "cold_start": cold_start()}, indent=1, default=dict))
