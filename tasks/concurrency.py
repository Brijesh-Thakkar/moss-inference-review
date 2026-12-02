"""Concurrency test: create N (default 21) copies of C1 as simultaneously as possible (thread barrier).
Records HTTP 202 vs 429 (too_many_queued_tasks documents a limit of 20 queued tasks), queued time per task
(server created_at -> started_at), and whether all accepted tasks completed. Tasks still `queued` 3 s after the
burst are cancelled (after the create results are collected). Per-task max_cost_usd is lowered (default 0.015,
C1 costs ~0.0075 in model calls) so a 21-task burst stays inside the follow-up budget.
Usage: python -m tasks.concurrency [--copies 21] [--budget <cumulative cap>]"""

import argparse
import concurrent.futures as cf
import json
import statistics as st
import threading
import time

from . import run as R


def parse(s):
    return R.parse_ts(s)


def recover_created(n):
    """Rebuild the create results from requests.jsonl (used after the first run crashed AFTER sending the burst)."""
    recs = [json.loads(line) for line in (R.RESULTS / "requests.jsonl").open(encoding="utf-8")]
    cr = [r for r in recs if r.get("case") == "CONC" and str(r.get("tag", "")).startswith("create")][-n:]
    t0 = parse(cr[0]["timestamp"])
    out = []
    for r in cr:
        b = r.get("body") or {}
        err = (b.get("error") or {}) if isinstance(b, dict) else {}
        out.append({"i": int(r["tag"][6:]), "sent_at_s": R.secs(t0, parse(r["timestamp"])), "latency_s": round((r.get("ms") or 0) / 1000, 3),
                    "http_status": r["status"], "request_id": r.get("request_id"),
                    "task_id": b.get("id") if r["status"] == 202 else None, "error_code": err.get("code"),
                    "message": err.get("message"), "retry_after": r.get("retry_after")})
    return sorted(out, key=lambda x: x["i"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--recover", action="store_true", help="do NOT create tasks; rebuild the burst from requests.jsonl and continue")
    ap.add_argument("--copies", type=int, default=21)
    ap.add_argument("--budget", type=float, required=True, help="cumulative cap (history + this run), like tasks.run --budget")
    ap.add_argument("--max-cost", type=float, default=0.015)
    ap.add_argument("--max-runtime", type=int, default=300)
    ap.add_argument("--tag", default="followup_concurrency")
    args = ap.parse_args()

    defaults, cases, by_id = R.load_suite()
    rc = R.resolve(by_id["C1"], by_id)
    body = R.build_body(rc, defaults, "moss-fast")
    body["limits"] = {"max_cost_usd": args.max_cost, "max_runtime_seconds": args.max_runtime}

    log = R.Log()
    lock = threading.Lock()
    orig = log._w
    log._w = lambda f, rec: (lock.acquire(), orig(f, rec), lock.release())  # serialise writes from threads
    budget = R.Budget(args.budget)
    budget.spent = R.history_spend()
    expected = args.copies * 0.0079 * 1.3  # C1 cost $0.0079 once; the per-task cap bounds the real worst case
    if budget.spent + expected > args.budget:
        raise SystemExit(f"budget guard: spent ${budget.spent:.3f} + expected ${expected:.3f} > cap ${args.budget:.2f}")
    print(f"[budget] spent so far ${budget.spent:.4f}; expected for this test about ${args.copies * 0.0079:.3f}; cap ${args.budget:.2f}")
    api = R.Api(log)

    barrier = threading.Barrier(args.copies)
    t_zero = time.monotonic()

    def create(i):
        barrier.wait()
        t0 = time.monotonic()
        r = api.call("POST", "/tasks", body=dict(body), case="CONC", tag=f"create{i:02d}")
        err = ((r["body"] or {}).get("error") or {}) if isinstance(r["body"], dict) else {}  # 202 bodies carry error: null
        return {"i": i, "sent_at_s": round(t0 - t_zero, 3), "latency_s": round(time.monotonic() - t0, 3), "http_status": r["status"],
                "request_id": r["request_id"], "task_id": (r["body"] or {}).get("id") if r["status"] == 202 else None,
                "error_code": err.get("code"), "message": err.get("message"), "retry_after": (r["headers"] or {}).get("retry-after")}

    if args.recover:
        created = recover_created(args.copies)
    else:
        with cf.ThreadPoolExecutor(args.copies) as ex:
            created = sorted(ex.map(create, range(args.copies)), key=lambda x: x["i"])
    by_status = {}
    for c in created:
        key = f"{c['http_status']}{'/' + c['error_code'] if c['error_code'] else ''}"
        by_status[key] = by_status.get(key, 0) + 1
    spread = max(c["sent_at_s"] for c in created) - min(c["sent_at_s"] for c in created)
    print(f"create results: {by_status}  (all {args.copies} requests sent within {spread:.3f}s)")
    for c in created:
        if c["http_status"] != 202:
            print(f"  #{c['i']:02d} HTTP {c['http_status']} {c['error_code']} retry-after={c['retry_after']} | {c['message']}")

    accepted = [c for c in created if c["http_status"] == 202]
    ids = [c["task_id"] for c in accepted]
    if not args.recover:
        time.sleep(3)
    cancelled_queued = []
    state = {}
    for tid in ids:  # after the 429 results are collected: cancel anything still queued
        g = api.call("GET", f"/tasks/{tid}", case="CONC", tag="post_burst", log_body=False)
        state[tid] = (g["body"] or {}).get("status")
        if state[tid] == "queued":
            cx = api.call("POST", f"/tasks/{tid}/cancel", case="CONC", tag="cancel_queued")
            cancelled_queued.append({"task_id": tid, "http_status": cx["status"], "status_after": (cx["body"] or {}).get("status")})
    print(f"3 s after the burst: {dict((s, list(state.values()).count(s)) for s in set(state.values()))}; cancelled while queued: {len(cancelled_queued)}")

    t_poll = time.monotonic()
    final = {}
    while len(final) < len(ids) and time.monotonic() - t_poll < args.max_runtime + 120:
        for tid in ids:
            if tid in final:
                continue
            g = api.call("GET", f"/tasks/{tid}", case="CONC", tag="poll", log_body=False)
            if g["status"] == 200 and g["body"]["status"] in R.TERMINAL:
                final[tid] = g["body"]
        if len(final) < len(ids):
            time.sleep(R.POLL_S)

    rows, intervals, cost = [], [], 0.0
    for c in accepted:
        t = final.get(c["task_id"])
        if not t:
            rows.append({"i": c["i"], "task_id": c["task_id"], "status": "not_terminal_in_time"})
            continue
        ct, s, f = parse(t.get("created_at")), parse(t.get("started_at")), parse(t.get("finished_at"))
        cst, _ = R.task_cost(t)
        cost += cst
        if s and f:
            intervals.append((s, f))
        ans = ((t.get("result") or {}).get("output_text") or "")
        rows.append({"i": c["i"], "task_id": t["id"], "status": t["status"], "error_code": (t.get("error") or {}).get("code"),
                     "queued_s": R.secs(ct, s), "running_s": R.secs(s, f), "cost_usd": cst, "answer": ans.strip()[:40],
                     "correct": "51.77" in ans})
    peak = 0
    for s, _ in intervals:
        peak = max(peak, sum(1 for a, b in intervals if a <= s <= b))
    q = [r["queued_s"] for r in rows if r.get("queued_s") is not None]
    done = [r for r in rows if r["status"] == "completed"]
    summary = {"kind": "concurrency", "case": "CONC", "tag": args.tag, "recovered_from_log": args.recover,
               "note": ("first run crashed after the 21 creates were sent; this summary was rebuilt from requests.jsonl, so the "
                        "'still queued 3 s after the burst' check ran late (after most tasks had finished)") if args.recover else None, "copies": args.copies, "create_results": by_status,
               "all_requests_sent_within_s": round(spread, 3), "accepted": len(accepted),
               "rejected_429": sum(1 for c in created if c["http_status"] == 429), "other_status": [c for c in created if c["http_status"] not in (202, 429)],
               "cancelled_while_queued": cancelled_queued, "completed": len(done), "correct_answers": sum(1 for r in done if r["correct"]),
               "final_status_counts": {s: sum(1 for r in rows if r["status"] == s) for s in {r["status"] for r in rows}},
               "queued_s": {"min": min(q), "median": st.median(q), "max": max(q)} if q else None,
               "peak_tasks_running_at_once": peak, "cost_total_usd": cost, "per_task": rows, "creates": created,
               "limits_used": body["limits"], "request_body": {k: v for k, v in body.items() if k != "output_schema"}}
    run_dir = R.RESULTS / "CONC" / time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "tasks.json").write_text(json.dumps(R._scrub(final), indent=1, ensure_ascii=False))
    summary["dir"] = str(run_dir.relative_to(R.ROOT))
    log.summary(summary)
    print(f"\naccepted {len(accepted)}  429s {summary['rejected_429']}  completed {len(done)}  correct {summary['correct_answers']}  "
          f"statuses {summary['final_status_counts']}  peak running at once {peak}")
    print(f"queued time (server created->started): {summary['queued_s']}  cost ${cost:.4f} (summed usage.cost.total_usd; traffic still null)")


if __name__ == "__main__":
    main()
