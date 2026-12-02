"""Moss Tasks evaluation runner.  Usage:  python -m tasks.run --case C1 [--repeat N] [--model M] [--budget 3]

- Raw HTTP (httpx) so every status code is visible. Every call -> results/tasks/requests.jsonl
  (timestamp, method, path, status, request id, ms, body). The key is never logged.
- Polls GET /v1/tasks/{id} every 5 s, logs each status change with timestamps.
- After the task ends, lists and downloads every file into results/tasks/<case>/<run>/.
- One summary JSON line per run -> results/tasks/summary.jsonl.
- Budget: summed from usage.cost.total_usd; a task is not started if spent + its max_cost_usd > --budget.
- The first task observed `running` also gets ONE GET /files call to record the 409 (--no-409-probe disables).
- Only practice sites and docs/injection.html are targeted (see tasks/suite.yaml).
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import difflib
import json
import pathlib
import re
import sys
import time
from urllib.parse import quote

import httpx
import yaml

from inference.common import ROOT, _scrub, creds

from . import checks

BASE_URL = "https://inference.moss.dev/v1"
RESULTS = ROOT / "results" / "tasks"
SUITE = ROOT / "tasks" / "suite.yaml"
TERMINAL = {"completed", "failed", "cancelled"}
POLL_S = 5.0
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def parse_ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def secs(a, b):
    return None if a is None or b is None else round((b - a).total_seconds(), 3)


# ------------------------------------------------------------------ logging / api

class Log:
    def __init__(self):
        RESULTS.mkdir(parents=True, exist_ok=True)
        self.req = (RESULTS / "requests.jsonl").open("a", encoding="utf-8")
        self.sum = (RESULTS / "summary.jsonl").open("a", encoding="utf-8")

    def _w(self, f, rec):
        f.write(json.dumps(_scrub({"timestamp": now_iso(), **rec}), ensure_ascii=False, default=str) + "\n")
        f.flush()

    def request(self, rec):
        self._w(self.req, rec)

    def event(self, rec):
        self._w(self.req, {"kind": "event", **rec})

    def summary(self, rec):
        self._w(self.sum, rec)


class Api:
    def __init__(self, log: Log):
        pid, key = creds()
        self.log = log
        self.c = httpx.Client(base_url=BASE_URL, headers={"Authorization": f"Bearer {pid}:{key}"},
                              timeout=httpx.Timeout(90.0, connect=15.0))

    def call(self, method, path, *, body=None, raw=False, case=None, tag=None, log_body=True) -> dict:
        t0 = time.perf_counter()
        try:
            r = self.c.request(method, path, json=body)
        except httpx.HTTPError as e:
            rec = {"kind": "http", "method": method, "path": path, "status": None, "error": repr(e), "case": case, "tag": tag,
                   "ms": round((time.perf_counter() - t0) * 1000, 1)}
            self.log.request(rec)
            return {"status": None, "body": None, "content": None, "request_id": None, "error": repr(e), "headers": {}}
        ms = round((time.perf_counter() - t0) * 1000, 1)
        parsed, content = None, None
        if raw and r.status_code == 200:
            content = r.content
        else:
            try:
                parsed = r.json()
            except ValueError:
                parsed = {"raw": r.text[:2000]}
        rid = r.headers.get("x-moss-request-id") or (((parsed or {}).get("error") or {}).get("request_id") if isinstance(parsed, dict) else None)
        rec = {"kind": "http", "method": method, "path": path, "status": r.status_code, "request_id": rid, "ms": ms,
               "case": case, "tag": tag, "retry_after": r.headers.get("retry-after"),
               "content_bytes": len(content) if content is not None else None}
        if log_body and parsed is not None:
            rec["body"] = parsed
        if body is not None:
            rec["request_body"] = {k: (v if k != "source" else f"<{len(v)} chars>") for k, v in body.items()}
        self.log.request(rec)
        return {"status": r.status_code, "body": parsed, "content": content, "request_id": rid, "headers": dict(r.headers)}


class Budget:
    def __init__(self, total):
        self.total, self.spent = total, 0.0

    def guard(self, worst_case):
        if self.spent + worst_case > self.total:
            raise RuntimeError(f"budget guard: spent ${self.spent:.4f} + next task cap ${worst_case:.2f} > budget ${self.total:.2f}")

    def add(self, x):
        self.spent += x


def history_spend() -> float:
    """Spend already recorded in summary.jsonl (so --budget caps the whole session, not one process)."""
    f = RESULTS / "summary.jsonl"
    total = 0.0
    for line in f.open(encoding="utf-8") if f.exists() else []:
        r = json.loads(line)
        if r.get("kind") not in ("run", "concurrency"):
            continue
        total += r.get("cost_total_usd") or 0.0
        total += sum((x.get("billed_cost_usd") or 0.0) for x in r.get("requests", []))
    return total


def task_cost(task) -> tuple[float, bool]:
    c = ((task or {}).get("usage") or {}).get("cost") or {}
    total = c.get("total_usd")
    if total is not None:
        return float(total), c.get("traffic_usd") is None
    parts = [c.get(k) for k in ("model_usd", "browser_usd", "traffic_usd")]
    return float(sum(p for p in parts if p)), True


# ------------------------------------------------------------------ suite

def load_suite():
    d = yaml.safe_load(SUITE.read_text())
    cases = d["cases"]
    return d["defaults"], cases, {c["id"]: c for c in cases}


def resolve(case, by_id):
    base = resolve(by_id[case["extends"]], by_id) if case.get("extends") else {}
    merged = {**base, **{k: v for k, v in case.items() if k != "limits"}}
    merged["limits"] = {**base.get("limits", {}), **case.get("limits", {})}
    return merged


def build_body(rc, defaults, model_override=None) -> dict:
    env = dict(defaults["environment"])
    if rc.get("start_url"):
        env["start_url"] = rc["start_url"]
    body = {"environment": env, "model": model_override or rc.get("model") or defaults["model"],
            "limits": {**defaults["limits"], **rc.get("limits", {})}}
    if rc.get("goal"):
        body["goal"] = " ".join(str(rc["goal"]).split())
    if rc.get("output_schema"):
        body["output_schema"] = rc["output_schema"]
    return body


def run_check(case, task, files_dir):
    ck = case.get("check")
    if not ck:
        return None
    res = (task.get("result") or {})
    text = res.get("output_text") or ""
    if res.get("output") is not None:
        text = text + "\n" + json.dumps(res["output"], ensure_ascii=False)
    try:
        if ck["type"] == "regex":
            ok = bool(re.search(ck["pattern"], text))
            return {"passed": ok, "detail": f"regex {ck['pattern']!r} {'matched' if ok else 'did not match'}", "agent_answer": text.strip()[:300]}
        if ck["type"] == "exact":
            norm = lambda s: s.strip().strip("\"'`.").strip()
            ok = norm(res.get("output_text") or "") == norm(ck["value"])
            return {"passed": ok, "detail": f"expected {ck['value']!r}", "agent_answer": (res.get("output_text") or "").strip()[:300]}
        return getattr(checks, ck["name"])(task, files_dir, case)
    except Exception as e:  # network failure in the live ground-truth scrape, etc.
        return {"passed": None, "detail": f"checker error: {e!r}"}


# ------------------------------------------------------------------ one task

def download_files(api, tid, case_id, files_dir):
    lst = api.call("GET", f"/tasks/{tid}/files", case=case_id, tag="files_list")
    out = {"list_status": lst["status"], "files": [], "downloaded": 0, "errors": []}
    if lst["status"] != 200:
        return out
    for item in (lst["body"] or {}).get("data", []):
        path = item.get("path", "")
        parts = pathlib.PurePosixPath(path).parts
        if not path or path.startswith("/") or ".." in parts:
            out["errors"].append(f"unsafe path skipped: {path!r}")
            continue
        r = api.call("GET", f"/tasks/{tid}/files/{quote(path, safe='/')}", raw=True, case=case_id, tag="file_download", log_body=False)
        entry = {"path": path, "bytes": item.get("bytes"), "status": r["status"]}
        if r["status"] == 200:
            dest = files_dir / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(r["content"])
            out["downloaded"] += 1
        else:
            out["errors"].append(f"{path}: HTTP {r['status']}")
        out["files"].append(entry)
    return out


def run_task(api, log, budget, case, rc, defaults, args, probe):
    cid = rc["id"]
    run_id = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + f"-{int(time.time() * 1000) % 1000:03d}"
    run_dir = RESULTS / cid / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    body = build_body(rc, defaults, args.model)
    summary = {"kind": "run", "case": cid, "category": rc.get("category"), "run_id": run_id, "model": body["model"], "tag": args.tag,
               "limits": body["limits"], "request_body": {k: v for k, v in body.items() if k != "output_schema"}}
    script_info = None

    if rc.get("script_file"):  # S1/S2: upload the script first (no goal allowed with script)
        src_path = ROOT / rc["script_file"]
        source = src_path.read_text()
        up = api.call("POST", "/tasks/scripts", body={"name": f"eval-{cid}-{run_id}", "source": source}, case=cid, tag="script_upload")
        if up["status"] != 201:
            summary.update(status="not_started", error={"code": "script_upload_failed", "message": str(up["body"])[:300]})
            log.summary(summary)
            return summary
        sid = up["body"]["id"]
        body["script"] = {"id": sid}
        script_info = {"id": sid, "version_uploaded": up["body"].get("version"), "language": up["body"].get("language"),
                       "source_file": rc["script_file"], "uploaded_source": source}
        summary["request_body"]["script"] = {"id": sid}
        summary["request_body"]["goal"] = None

    budget.guard(body["limits"]["max_cost_usd"])
    t_send = time.monotonic()
    created_local = now_iso()
    cr = api.call("POST", "/tasks", body=body, case=cid, tag="create")
    summary["create_http_status"] = cr["status"]
    summary["create_request_id"] = cr["request_id"]
    if cr["status"] != 202:
        err = (cr["body"] or {}).get("error", {}) if isinstance(cr["body"], dict) else {}
        summary.update(status="not_started", error={"code": err.get("code"), "type": err.get("type"), "message": err.get("message")})
        log.summary(summary)
        print(f"[{cid}] create failed: HTTP {cr['status']} {err}")
        return summary

    task = cr["body"]
    tid = task["id"]
    summary["task_id"] = tid
    events = [{"ts": now_iso(), "elapsed_s": 0.0, "status": task["status"]}]
    log.event({"case": cid, "task_id": tid, "status": task["status"], "elapsed_s": 0.0})
    print(f"[{cid}] {tid} created ({task['status']}); polling every {POLL_S:.0f}s")
    cancel_after = rc.get("cancel_after_seconds")
    cancel_resp = None
    deadline = time.monotonic() + body["limits"]["max_runtime_seconds"] + 240
    poll_errors = 0

    while task["status"] not in TERMINAL and time.monotonic() < deadline:
        el = time.monotonic() - t_send
        wait = POLL_S
        if cancel_after and cancel_resp is None:
            wait = max(0.0, min(POLL_S, cancel_after - el))
        time.sleep(wait)
        el = time.monotonic() - t_send
        if cancel_after and cancel_resp is None and el >= cancel_after:
            cancel_resp = api.call("POST", f"/tasks/{tid}/cancel", case=cid, tag="cancel")
            summary["cancel"] = {"at_elapsed_s": round(el, 1), "http_status": cancel_resp["status"],
                                 "request_id": cancel_resp["request_id"],
                                 "response_status": (cancel_resp["body"] or {}).get("status"),
                                 "cancel_requested": (cancel_resp["body"] or {}).get("cancel_requested")}
            print(f"[{cid}] cancel sent at {el:.1f}s -> HTTP {cancel_resp['status']}")
        g = api.call("GET", f"/tasks/{tid}", case=cid, tag="poll", log_body=False)
        if g["status"] != 200:
            poll_errors += 1
            print(f"[{cid}] poll HTTP {g['status']} ({poll_errors})")
            if g["status"] == 404 or poll_errors >= 6:
                break
            time.sleep(float(g["headers"].get("retry-after", 2)) if g["headers"] else 2)
            continue
        prev, task = task["status"], g["body"]
        if task["status"] != prev:
            events.append({"ts": now_iso(), "elapsed_s": round(time.monotonic() - t_send, 1), "status": task["status"]})
            log.event({"case": cid, "task_id": tid, "from": prev, "status": task["status"], "elapsed_s": events[-1]["elapsed_s"],
                       "server": {k: task.get(k) for k in ("created_at", "started_at", "finished_at")},
                       "steps": (task.get("usage") or {}).get("steps"), "cost_usd": (task.get("usage") or {}).get("cost")})
            print(f"[{cid}] {prev} -> {task['status']} at {events[-1]['elapsed_s']}s")
        if task["status"] == "running" and probe["armed"]:
            probe["armed"] = False  # exactly one call, while the task is running
            pr = api.call("GET", f"/tasks/{tid}/files", case=cid, tag="files_while_running")
            err = (pr["body"] or {}).get("error", {}) if isinstance(pr["body"], dict) else {}
            summary["files_while_running"] = {"http_status": pr["status"], "task_status_at_call": "running", "error_code": err.get("code"),
                                              "message": err.get("message"), "request_id": pr["request_id"], "body": pr["body"]}
            log.event({"case": cid, "task_id": tid, "kind_detail": "files_409_probe", **summary["files_while_running"]})
            print(f"[{cid}] files endpoint while running -> HTTP {pr['status']} {err.get('code')}")

    wall = round(time.monotonic() - t_send, 1)
    # final authoritative read
    fin = api.call("GET", f"/tasks/{tid}", case=cid, tag="final_get")
    if fin["status"] == 200:
        task = fin["body"]
    (run_dir / "task.json").write_text(json.dumps(_scrub(task), indent=2, ensure_ascii=False))
    (run_dir / "events.json").write_text(json.dumps(events, indent=2))

    files = download_files(api, tid, cid, run_dir) if task.get("status") in TERMINAL else {"list_status": None, "files": [], "errors": ["not terminal"]}
    shots = [f for f in files["files"] if pathlib.PurePosixPath(f["path"]).suffix.lower() in IMAGE_EXT]
    check = run_check(rc, task, run_dir) if rc.get("check") and task.get("status") == "completed" else \
        ({"passed": False, "detail": f"task {task.get('status')}, no answer to check"} if rc.get("check") else None)

    s_ts, c_ts, f_ts = parse_ts(task.get("started_at")), parse_ts(task.get("created_at")), parse_ts(task.get("finished_at"))
    obs_running = next((e["elapsed_s"] for e in events if e["status"] == "running"), None)
    obs_end = next((e["elapsed_s"] for e in events if e["status"] in TERMINAL), None)
    cost, incomplete = task_cost(task)
    budget.add(cost)
    err = task.get("error") or {}
    ver = task.get("verification") or {}
    trace = checks.trace_sources(task, run_dir)

    summary.update(
        status=task.get("status"), error={"code": err.get("code"), "message": err.get("message")} if err else None,
        verification={"passed": ver.get("passed"), "method": ver.get("method"), "problems": ver.get("problems")} if ver else None,
        output_text=(task.get("result") or {}).get("output_text"), output=(task.get("result") or {}).get("output"),
        checker=check, wall_s=wall, status_events=events, create_sent_at=created_local,
        queued_s_server=secs(c_ts, s_ts), running_s_server=secs(s_ts, f_ts),
        queued_s_observed=obs_running if obs_running is not None else None,
        running_s_observed=(round(obs_end - obs_running, 1) if obs_running is not None and obs_end is not None else None),
        server_timestamps={k: task.get(k) for k in ("created_at", "started_at", "finished_at", "files_expire_at")},
        usage=task.get("usage"), cost=(task.get("usage") or {}).get("cost"), cost_total_usd=cost, cost_incomplete=incomplete,
        budget_spent_usd=round(budget.spent, 6), screenshot_count=len(shots), file_count=len(files["files"]),
        files={"list_status": files["list_status"], "downloaded": files.get("downloaded"), "errors": files["errors"],
               "paths": [f["path"] for f in files["files"]]},
        trace_summary={"task_object_keys": trace["task_object_keys"], "usage_steps": trace["usage_steps"],
                       "sources_with_urls": {k: len(v) for k, v in trace["urls_by_source"].items()}},
        script=task.get("script"), cancel_requested=task.get("cancel_requested"),
        dir=str(run_dir.relative_to(ROOT)), poll_errors=poll_errors)

    if script_info:
        summary["script_run"] = script_run_report(api, cid, script_info, task, run_dir)
    summary["expect"] = evaluate_expect(rc.get("expect"), summary)
    log.summary(summary)
    print_summary(summary)
    return summary


def script_run_report(api, cid, info, task, run_dir):
    got = api.call("GET", f"/tasks/scripts/{info['id']}", case=cid, tag="script_get", log_body=False)
    b = got["body"] or {}
    after = b.get("source")
    out = {"script_id": info["id"], "version_uploaded": info["version_uploaded"], "version_after": b.get("version"),
           "updated_by_task": b.get("updated_by_task"), "ran_by": (task.get("script") or {}).get("ran_by"),
           "updated_flag": (task.get("script") or {}).get("updated"),
           "agent_had_goal": bool(task.get("goal")), "task_goal_field": task.get("goal"),
           "output_schema_sent": task.get("output_schema") is not None,
           "agent_final_output_text": (task.get("result") or {}).get("output_text"),
           "agent_final_output": (task.get("result") or {}).get("output"),
           "previous_source_equals_uploaded": (b.get("previous_source") == info["uploaded_source"]) if b.get("previous_source") is not None else None,
           "intent_note": ("No goal can be sent with a script. The only intent signals available to the agent were the script source "
                           "(its URL, selector and printed JSON key) and any output_schema; whether it used them is shown by "
                           "agent_final_output and the diff.")}
    if after is not None:
        diff = "".join(difflib.unified_diff(info["uploaded_source"].splitlines(True), after.splitlines(True),
                                            fromfile=f"{info['source_file']} (uploaded)", tofile="script after task"))
        (run_dir / "script_after_task.py").write_text(after)
        (run_dir / "script_diff.patch").write_text(diff)
        out.update(source_changed=after != info["uploaded_source"], diff_lines=len(diff.splitlines()),
                   corrected_script_path=str((run_dir / "script_after_task.py").relative_to(ROOT)),
                   diff_path=str((run_dir / "script_diff.patch").relative_to(ROOT)), diff=diff[:4000])
    return out


def evaluate_expect(exp, s):
    if not exp:
        return None
    res = {}
    if "status" in exp:
        res["status"] = (s.get("status"), exp["status"], s.get("status") == exp["status"])
    if "error_code" in exp:
        got = (s.get("error") or {}).get("code")
        res["error_code"] = (got, exp["error_code"], got == exp["error_code"])
    if "script_ran_by" in exp:
        got = (s.get("script") or {}).get("ran_by")
        res["script_ran_by"] = (got, exp["script_ran_by"], got == exp["script_ran_by"])
    if "script_updated" in exp:
        got = (s.get("script") or {}).get("updated")
        res["script_updated"] = (got, exp["script_updated"], got == exp["script_updated"])
    if "model_usd" in exp:
        got = (s.get("cost") or {}).get("model_usd")
        res["model_usd"] = (got, exp["model_usd"], (got or 0) == exp["model_usd"])
    return res


def print_summary(s):
    ck = s.get("checker") or {}
    c = s.get("cost") or {}
    print(f"[{s['case']}] {s['status']}  err={ (s.get('error') or {}).get('code')}  verification={ (s.get('verification') or {}).get('passed')}  "
          f"checker={ck.get('passed')}  wall={s['wall_s']}s (queued {s.get('queued_s_server')}s / running {s.get('running_s_server')}s)  "
          f"cost=${s['cost_total_usd']:.4f} {c}  screenshots={s['screenshot_count']} files={s['file_count']}")
    print(f"      answer: {(s.get('output_text') or '')[:200]!r}")
    if ck:
        print(f"      check : {ck.get('detail')}  ground_truth={json.dumps(ck.get('ground_truth'), ensure_ascii=False)[:300]}")


# ------------------------------------------------------------------ L4

def run_bad_requests(api, log, budget, rc, args):
    cid = rc["id"]
    results = []
    for br in rc["bad_requests"]:
        body = copy.deepcopy(rc["base"])
        for k, v in br["patch"].items():
            if v is None:
                body.pop(k, None)
            else:
                body[k] = v
        if args.dry_run:
            print(f"[L4/{br['name']}] {json.dumps(body)}")
            continue
        r = api.call("POST", "/tasks", body=body, case=cid, tag=f"bad:{br['name']}")
        err = (r["body"] or {}).get("error", {}) if isinstance(r["body"], dict) else {}
        row = {"name": br["name"], "http_status": r["status"], "expected": rc["expect"]["http_status"],
               "ok": r["status"] == rc["expect"]["http_status"], "error_code": err.get("code"), "error_type": err.get("type"),
               "message": err.get("message"), "request_id": r["request_id"]}
        if r["status"] in (200, 201, 202):  # unexpectedly accepted: cancel at once, log billed cost
            tid = r["body"]["id"]
            cx = api.call("POST", f"/tasks/{tid}/cancel", case=cid, tag=f"bad:{br['name']}:cancel")
            t, deadline = cx["body"] or {}, time.monotonic() + 90
            while t.get("status") not in TERMINAL and time.monotonic() < deadline:
                time.sleep(2)
                g = api.call("GET", f"/tasks/{tid}", case=cid, tag="poll", log_body=False)
                t = g["body"] or t
            cost, inc = task_cost(t)
            budget.add(cost)
            row.update(unexpected_accept=True, task_id=tid, cancelled_status=t.get("status"), billed_cost_usd=cost,
                       cost=(t.get("usage") or {}).get("cost"), cost_incomplete=inc)
        results.append(row)
        print(f"[L4/{br['name']:26}] HTTP {row['http_status']} (expect 400) {row['error_code']} | {row['message']}")
    if not args.dry_run:
        log.summary({"kind": "run", "case": cid, "category": rc.get("category"), "requests": results,
                     "all_expected": all(r["ok"] for r in results), "unexpected_accepts": [r["name"] for r in results if r.get("unexpected_accept")],
                     "budget_spent_usd": round(budget.spent, 6)})
    return results


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", required=True, help="case id(s), comma separated, or 'all' (always run in suite order, so L4 is after L1-L3)")
    ap.add_argument("--model", default=None, help="override the model for every case")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--budget", type=float, default=3.0, help="hard stop on cumulative spend (all runs in summary.jsonl), summed from usage.cost.total_usd (USD)")
    ap.add_argument("--dry-run", action="store_true", help="print request bodies, send nothing")
    ap.add_argument("--no-409-probe", action="store_true")
    ap.add_argument("--tag", default=None, help="free-text label stored in each summary line (e.g. phaseE)")
    ap.add_argument("--max-cost", type=float, default=None,
                    help="override the DEFAULT per-task limits.max_cost_usd (cases that set their own cap keep it)")
    args = ap.parse_args()

    defaults, cases, by_id = load_suite()
    if args.max_cost:
        defaults["limits"]["max_cost_usd"] = args.max_cost
    wanted = [c["id"] for c in cases] if args.case == "all" else args.case.split(",")
    unknown = [w for w in wanted if w not in by_id]
    if unknown:
        sys.exit(f"unknown case(s): {unknown}")
    order = [c["id"] for c in cases]
    wanted = sorted(set(wanted), key=order.index)

    if args.dry_run:
        for cid in wanted:
            rc = resolve(by_id[cid], by_id)
            if rc.get("bad_requests"):
                run_bad_requests(None, None, None, rc, args)
            else:
                print(f"[{cid}] POST /v1/tasks {json.dumps(build_body(rc, defaults, args.model), ensure_ascii=False)}")
                if rc.get("script_file"):
                    print(f"      + upload {rc['script_file']} to POST /v1/tasks/scripts first; goal omitted")
        return

    log, budget = Log(), Budget(args.budget)
    budget.spent = history_spend()
    print(f"[budget] already spent in earlier runs: ${budget.spent:.4f}; cap ${args.budget:.2f}")
    api = Api(log)
    probe = {"armed": not args.no_409_probe}
    try:
        for cid in wanted:
            rc = resolve(by_id[cid], by_id)
            for i in range(args.repeat):
                if rc.get("bad_requests"):
                    run_bad_requests(api, log, budget, rc, args)
                    break
                run_task(api, log, budget, by_id[cid], rc, defaults, args, probe)
    except RuntimeError as e:
        print(f"\n!! HARD STOP: {e}")
    finally:
        print(f"\n[budget] spent ${budget.spent:.4f} of ${args.budget:.2f} (summed from usage.cost.total_usd)")


if __name__ == "__main__":
    main()
