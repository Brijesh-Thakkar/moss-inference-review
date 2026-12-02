"""Close-out 1: is the reply cache stale after an index update?

1. Prime: ask (cache ON) twice with the earlier cache-test prompt so a 4419 reply is cached
   (2nd should be a reply-cache hit: 0 prompt tokens).
2. Upsert f02 4419 -> 5523, wait for job completion.
3. Poll with X-Moss-Cache: off every 5 s (max 3 min) until the answer has 5523 (retrieval has converged).
4. ONLY THEN ask with cache ON. STALE iff it returns 4419 (cache-off already returned 5523).
5. Restore 4419 the same way (upsert, job, poll cache-off, then one cache-on). Final state is verified via get_docs.
"""

import asyncio
import time

from moss import DocumentInfo, GetDocumentsOptions, MutationOptions

from ..common import BudgetExceeded, Run, base_args, call, http_client, main_wrapper, moss_client
from ..grounding_data import FACTS_BY_ID, INDEX, INSTRUCTIONS, ensure_index, wait_job
from . import SUBDIR

FACT_ID, OLD, NEW = "f02", "4419", "5523"
PROMPT = "What is the Quarrowind billing support extension?"  # same as the earlier cache test
POLL_S, MAX_S = 5.0, 180.0


def main():
    args = base_args(__doc__).parse_args()
    if args.budget == 1.0:
        args.budget = 0.02
    run = Run("cache_stale_v2", args.budget, subdir=SUBDIR)
    loop = asyncio.new_event_loop()
    mc = moss_client()
    res = {}

    def ask(hc, cache, phase, i=0):
        rec = call(run, endpoint="responses", model="moss/fastlane-1", stream=True, client=hc,
                   body={"instructions": INSTRUCTIONS, "input": PROMPT, "max_output_tokens": 60},
                   moss_headers={"X-Moss-Indexes": INDEX, "X-Moss-Cache": cache},
                   extra={"phase": phase, "cache": cache, "i": i})
        u = rec["usage"] or {}
        hit = (u.get("input_tokens") == 0) if rec["usage"] else None
        run.write({"kind": "reply_cache_flag", "phase": phase, "cache": cache, "i": i, "reply_cache_hit": hit,
                   "x_moss_request_id": rec["x_moss_request_id"]})
        print(f"   {phase:14} cache={cache:3} #{i:<2} hit={hit} in={u.get('input_tokens')} "
              f"retrieve_ms={rec.get('x_moss_retrieve_ms')} | {(rec['output_text'] or '')[:75]!r}")
        return rec["output_text"] or "", hit

    def stored():
        d = loop.run_until_complete(mc.get_docs(INDEX, GetDocumentsOptions(doc_ids=[FACT_ID])))
        return d[0].text

    def change(hc, target, other, label):
        text = FACTS_BY_ID[FACT_ID].replace(OLD, target)
        t0 = time.perf_counter()
        r = loop.run_until_complete(mc.add_docs(INDEX, [DocumentInfo(id=FACT_ID, text=text)], MutationOptions(upsert=True)))
        job = loop.run_until_complete(wait_job(mc, r.job_id, poll_s=0.25))
        job_s = time.perf_counter() - t0
        run.write({"kind": "job", "phase": label, "job_complete_s": job_s, **job})
        print(f"\n== {label}: {other} -> {target}; job {job['status']} at {job_s:.1f}s")
        conv = None
        n = 0
        try:
            while time.perf_counter() - t0 < MAX_S:
                r0 = time.perf_counter()
                txt, _ = ask(hc, "off", f"{label}_poll", n)
                n += 1
                if target in txt and other not in txt:
                    conv = time.perf_counter() - t0
                    break
                time.sleep(max(0.0, POLL_S - (time.perf_counter() - r0)))
        except BudgetExceeded as e:
            print(f"   budget guard stopped polling: {e}")
        print(f"   cache-off converged at {conv if conv is None else round(conv, 1)} s after add_docs started ({n} polls)")
        out = {"job_complete_s": job_s, "cache_off_converged_s": conv, "polls": n}
        run.write({"kind": "phase_result", "phase": label, **out})
        return conv, out

    def body():
        loop.run_until_complete(ensure_index(mc))
        cur = stored()
        print(f"start state: {cur}")
        if OLD not in cur:
            print("!! f02 not at the original value; aborting before changing anything")
            return
        with http_client() as hc:
            try:
                print("\n== prime cache with the 4419 answer")
                ask(hc, "on", "prime", 0)
                _, hit2 = ask(hc, "on", "prime", 1)
                res["primed_second_is_hit"] = hit2
                conv, out = change(hc, NEW, OLD, "update")
                res["update"] = out
                if conv is None:
                    res["verdict"] = "INCONCLUSIVE (cache-off never returned 5523 within 3 min)"
                else:
                    print("\n== cache ON after cache-off converged")
                    on_txt, on_hit = ask(hc, "on", "post_convergence", 0)
                    off_txt, _ = ask(hc, "off", "post_convergence_control", 0)
                    if OLD in on_txt and NEW not in on_txt:
                        v = "STALE"
                    elif NEW in on_txt:
                        v = "FRESH"
                    else:
                        v = "INCONCLUSIVE (cache-on returned neither value)"
                    res.update(verdict=v, cache_on_text=on_txt, cache_on_reply_cache_hit=on_hit, cache_off_text=off_txt)
                    print(f"\nverdict: {v}  (cache-on hit={on_hit}: {on_txt!r}; cache-off control: {off_txt!r})")
            finally:
                try:
                    conv, out = change(hc, OLD, NEW, "restore")
                    res["restore"] = out
                    ask(hc, "on", "post_restore", 0)
                except BudgetExceeded as e:
                    print(f"   budget guard: {e}")
                final = stored()
                print(f"\nfinal f02 stored text: {final}  (restored={OLD in final})")
                res["restored_ok"] = OLD in final
        run.write({"kind": "result", **res})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
