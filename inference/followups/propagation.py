"""Follow-up 3: how long until an index update is visible?

On eval-inf-grounding: upsert f02 (4419 -> 5523), poll get_job_status to completion,
then every 5 s (max 5 min) run in parallel:
  - inference: grounded moss/fastlane-1 call, X-Moss-Cache: off, logs the answer
  - SDK: subprocess with a FRESH MossClient -> load_index + query (and get_docs)
until both show the new value. Then restore 4419 and measure the same way.
All times are measured from the start of the add_docs call.
"""

import asyncio
import json
import subprocess
import sys
import time

from moss import DocumentInfo, MutationOptions

from ..common import ROOT, Run, base_args, call, http_client, main_wrapper, moss_client
from ..grounding_data import FACTS_BY_ID, INDEX, INSTRUCTIONS, ensure_index, wait_job
from . import SUBDIR, remaining_budget

FACT_ID = "f02"
OLD, NEW = "4419", "5523"
PROMPT = "What is the Quarrowind billing support extension?"
INTERVAL, MAX_S = 5.0, 300.0
SUB_CAP = 0.04


def main():
    args = base_args(__doc__).parse_args()
    run = Run("propagation", min(args.budget, SUB_CAP, remaining_budget()), subdir=SUBDIR)
    loop = asyncio.new_event_loop()
    mc = moss_client()
    report = {}

    def phase(label, target, other, hc):
        text = FACTS_BY_ID[FACT_ID].replace(OLD, target)
        t0 = time.perf_counter()
        res = loop.run_until_complete(mc.add_docs(INDEX, [DocumentInfo(id=FACT_ID, text=text)], MutationOptions(upsert=True)))
        add_s = time.perf_counter() - t0
        job = loop.run_until_complete(wait_job(mc, res.job_id, poll_s=0.25))
        job_s = time.perf_counter() - t0
        run.write({"kind": "job", "phase": label, "target": target, "add_docs_s": add_s, "job_complete_s": job_s, **job})
        print(f"\n== {label}: {other} -> {target}: add_docs returned {add_s:.2f}s, job {job['status']} at {job_s:.2f}s ({job['polls']} polls)")
        seen = {"inference": None, "sdk_query": None, "sdk_stored": None}
        rnd = 0
        while True:
            r0 = time.perf_counter()
            el = r0 - t0
            if el > MAX_S:
                print("   5-minute limit reached")
                break
            p = subprocess.Popen([sys.executable, "-m", "inference.followups._prop_probe", INDEX, FACT_ID, PROMPT],
                                 cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            rec = call(run, endpoint="responses", model="moss/fastlane-1", stream=False, client=hc,
                       body={"instructions": INSTRUCTIONS, "input": PROMPT, "max_output_tokens": 60},
                       moss_headers={"X-Moss-Indexes": INDEX, "X-Moss-Cache": "off"},
                       extra={"phase": label, "round": rnd, "elapsed_s": el})
            inf_t = time.perf_counter() - t0
            out, err = p.communicate(timeout=120)
            sdk_t = time.perf_counter() - t0
            try:
                sdk = json.loads(out.strip().splitlines()[-1])
            except Exception:
                sdk = {"error": err.strip()[-800:]}
            ans = rec["output_text"] or ""
            inf_ok = target in ans and other not in ans
            q_ok = target in (sdk.get("query_doc_text") or "")
            s_ok = target in (sdk.get("stored_doc_text") or "")
            for k, ok, t in (("inference", inf_ok, inf_t), ("sdk_query", q_ok, sdk_t), ("sdk_stored", s_ok, sdk_t)):
                if ok and seen[k] is None:
                    seen[k] = t
            run.write({"kind": "round", "phase": label, "round": rnd, "start_s": el, "inference_answer": ans,
                       "inference_sees_target": inf_ok, "inference_done_s": inf_t,
                       "x_moss_retrieve_ms": rec.get("x_moss_retrieve_ms"), "sdk": sdk,
                       "sdk_query_sees_target": q_ok, "sdk_stored_sees_target": s_ok, "sdk_done_s": sdk_t})
            print(f"   r{rnd:<2} t={el:5.1f}s  inference={'NEW' if inf_ok else 'old'} ({ans[:60]!r})  "
                  f"sdk query={'NEW' if q_ok else 'old'} stored={'NEW' if s_ok else 'old'} load={sdk.get('load_ms', 0):.0f}ms")
            rnd += 1
            if all(v is not None for v in seen.values()):
                break
            time.sleep(max(0.0, INTERVAL - (time.perf_counter() - r0)))
        res_ = {"job_complete_s": job_s, "add_docs_s": add_s, **{f"{k}_first_seen_s": v for k, v in seen.items()}, "rounds": rnd}
        report[label] = res_
        run.write({"kind": "phase_result", "phase": label, **res_})
        return res_

    def body():
        loop.run_until_complete(ensure_index(mc))
        with http_client() as hc:
            try:
                phase("update", NEW, OLD, hc)
            finally:
                phase("restore", OLD, NEW, hc)
        print("\n== propagation summary (seconds from add_docs start; 5 s polling granularity, "
              "SDK times include a ~5 s fresh load_index)")
        print(f"{'phase':8} {'job done':>9} {'SDK stored':>11} {'SDK query':>10} {'inference':>10} rounds")
        f = lambda v: f"{v:10.1f}" if v is not None else f"{'never':>10}"
        for k, r in report.items():
            print(f"{k:8} {r['job_complete_s']:9.1f} {f(r['sdk_stored_first_seen_s']):>11} {f(r['sdk_query_first_seen_s'])} "
                  f"{f(r['inference_first_seen_s'])} {r['rounds']}")

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
