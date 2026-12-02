"""Reply cache: same grounded prompt 10x with X-Moss-Cache on vs off, then a staleness check.

Phase 1: 10x cache on, then 10x cache off. Records prefix-cache cached_tokens,
         reply-cache hit (documented: a hit reports 0 prompt tokens), TTFT and total.
Phase 2: upsert one fact (f02: billing extension 4419 -> 5523), poll get_job_status
         until the job completes (logging how long), then ask:
           a) X-Moss-Cache on   -> the stale check
           b) X-Moss-Cache off  -> control: proves the index update landed
         Verdict "STALE" only if (b) has the new value and (a) has the old one.
Finally the original fact is restored (also polled to completion).
"""

import asyncio
import time

from moss import DocumentInfo, MutationOptions

from .common import Run, base_args, call, http_client, main_wrapper, moss_client, pct
from .grounding_data import FACTS_BY_ID, INDEX, INSTRUCTIONS, ensure_index, wait_job

FACT_ID = "f02"
OLD, NEW = "4419", "5523"
NEW_TEXT = FACTS_BY_ID[FACT_ID].replace(OLD, NEW)
PROMPT = "What is the Quarrowind billing support extension?"


def main():
    ap = base_args(__doc__)
    ap.add_argument("--model", default="moss/fastlane-1")
    ap.add_argument("-n", type=int, default=10)
    args = ap.parse_args()
    run = Run("cache", args.budget)
    loop = asyncio.new_event_loop()  # one loop for every MossClient call
    mc = moss_client()

    def ask(hc, cache: str, phase: str, i: int = 0):
        rec = call(run, endpoint="responses", model=args.model, stream=True, client=hc,
                   body={"instructions": INSTRUCTIONS, "input": PROMPT, "max_output_tokens": 60},
                   moss_headers={"X-Moss-Indexes": INDEX, "X-Moss-Cache": cache},
                   extra={"phase": phase, "cache": cache, "i": i})
        u = rec["usage"] or {}
        hit = u.get("input_tokens") == 0
        rec["reply_cache_hit"] = hit
        run.write({"kind": "reply_cache_flag", "phase": phase, "cache": cache, "i": i, "reply_cache_hit": hit,
                   "x_moss_request_id": rec["x_moss_request_id"]})
        print(f"{phase:10} cache={cache:3} #{i:<2} status={rec['status']} hit={'Y' if hit else 'n'} "
              f"in={u.get('input_tokens')} cached={u.get('cached_tokens')} out={u.get('output_tokens')} "
              f"ttft={rec['ttft_ms'] or 0:.0f}ms total={rec['total_ms']:.0f}ms retrieve_ms={rec.get('x_moss_retrieve_ms')} "
              f"| {(rec['output_text'] or '')[:70]!r}")
        return rec

    async def upsert(text: str, label: str) -> dict:
        t0 = time.perf_counter()
        res = await mc.add_docs(INDEX, [DocumentInfo(id=FACT_ID, text=text)], MutationOptions(upsert=True))
        add_ms = (time.perf_counter() - t0) * 1000
        job = await wait_job(mc, res.job_id)
        out = {"kind": "index_update", "label": label, "doc_id": FACT_ID, "text": text,
               "add_docs_call_ms": add_ms, **job, "update_total_ms": (time.perf_counter() - t0) * 1000}
        run.write(out)
        print(f"index update [{label}]: add_docs {add_ms:.0f} ms, job {job['status']} after "
              f"{job['poll_elapsed_ms']:.0f} ms polling ({job['polls']} polls), total {out['update_total_ms']:.0f} ms")
        return out

    def body():
        run.write({"kind": "index", **loop.run_until_complete(ensure_index(mc))})
        updated = False
        with http_client() as hc:
            try:
                summary = {}
                for cache in ("on", "off"):
                    recs = [ask(hc, cache, "repeat", i) for i in range(args.n)]
                    ok = [r for r in recs if r["status"] == 200]
                    summary[cache] = {
                        "hits": sum(r["reply_cache_hit"] for r in ok),
                        "cached_tokens": [(r["usage"] or {}).get("cached_tokens") for r in ok],
                        "ttft_p50": pct([r["ttft_ms"] for r in ok if r["ttft_ms"]], 50),
                        "total_p50": pct([r["total_ms"] for r in ok], 50),
                    }
                print()
                for cache, s in summary.items():
                    print(f"cache={cache:3}: reply-cache hits {s['hits']}/{args.n}, cached_tokens {s['cached_tokens']}, "
                          f"TTFT p50 {s['ttft_p50'] or 0:.0f} ms, total p50 {s['total_p50'] or 0:.0f} ms")
                run.write({"kind": "repeat_summary", **summary})

                print(f"\nupdating {FACT_ID}: extension {OLD} -> {NEW}")
                upd = loop.run_until_complete(upsert(NEW_TEXT, "change"))
                updated = True
                if upd["status"].upper() != "COMPLETED":
                    print("update job did not complete; staleness check would be meaningless, skipping")
                    return
                on = ask(hc, "on", "post_update")
                off = ask(hc, "off", "post_update")
                t_on, t_off = on["output_text"] or "", off["output_text"] or ""
                if NEW in t_off and OLD in t_on and NEW not in t_on:
                    verdict = "STALE (cache-on served the old fact; cache-off shows the update landed)"
                elif NEW not in t_off:
                    verdict = "INCONCLUSIVE (cache-off control does not show the new fact: update not visible to retrieval)"
                elif NEW in t_on:
                    verdict = "FRESH (cache-on returned the new fact)"
                else:
                    verdict = "INCONCLUSIVE (cache-on returned neither value)"
                print(f"\nverdict: {verdict}\n  cache-on  hit={on['reply_cache_hit']}: {t_on!r}\n  cache-off hit={off['reply_cache_hit']}: {t_off!r}")
                run.write({"kind": "stale_verdict", "verdict": verdict, "cache_on_text": t_on, "cache_off_text": t_off,
                           "cache_on_hit": on["reply_cache_hit"], "cache_off_hit": off["reply_cache_hit"],
                           "update_total_ms": upd["update_total_ms"]})
            finally:
                if updated:
                    loop.run_until_complete(upsert(FACTS_BY_ID[FACT_ID], "restore"))

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
