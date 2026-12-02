"""Follow-up 1: was the index_scale crash the free-tier 3-index cap?

1. list_indexes (name, doc_count).
2. Create tiny eval-inf-cap-* filler index(es) until exactly 3 exist.
3. Try a tiny 4th index -> record exact error (code/detail/str).
4. Delete one filler index, retry the 4th -> record result.
5. One moss/fastlane-1 inference call to show credits still work.
6. Clean up every eval-inf-cap-* index created here; list again.
Never touches agent-memory-context or eval-inf-grounding.
"""

import asyncio
import time

from moss import DocumentInfo

from ..common import Run, base_args, call, http_client, main_wrapper, moss_client
from . import SUBDIR, remaining_budget

PROTECTED = {"agent-memory-context", "eval-inf-grounding"}
TINY = [DocumentInfo(id="t1", text="cap test document one"), DocumentInfo(id="t2", text="cap test document two")]


def err_info(e: Exception) -> dict:
    return {"exc_type": f"{type(e).__module__}.{type(e).__name__}", "str": str(e),
            "code": getattr(e, "code", None), "detail": getattr(e, "detail", None), "repr": repr(e)}


def main():
    ap = base_args(__doc__)
    args = ap.parse_args()
    run = Run("index_limit", min(args.budget, remaining_budget()), subdir=SUBDIR)
    loop = asyncio.new_event_loop()
    mc = moss_client()
    created = []
    result = {}

    def aw(coro):
        return loop.run_until_complete(coro)

    def listing(label):
        idx = aw(mc.list_indexes())
        rows = [{"name": i.name, "doc_count": i.doc_count, "status": str(getattr(i.status, "value", i.status))} for i in idx]
        run.write({"kind": "list_indexes", "label": label, "count": len(rows), "indexes": rows})
        print(f"\n[{label}] {len(rows)} index(es):")
        for r in rows:
            print(f"   {r['name']:40} docs={r['doc_count']:<6} {r['status']}")
        return rows

    def try_create(name, label):
        t0 = time.perf_counter()
        try:
            res = aw(mc.create_index(name, TINY))
            created.append(name)
            out = {"ok": True, "job_id": getattr(res, "job_id", None)}
        except Exception as e:
            out = {"ok": False, **err_info(e)}
        out["ms"] = (time.perf_counter() - t0) * 1000
        run.write({"kind": "create_attempt", "label": label, "index": name, **out})
        print(f"create {name!r} [{label}]: " + ("OK" if out["ok"] else
              f"FAILED\n   exc={out['exc_type']} code={out['code']!r}\n   str={out['str']!r}\n   detail={out['detail']!r}"))
        return out

    def body():
        before = listing("start")
        n = len(before)
        if n > 3:
            print("more than 3 indexes already exist: cap hypothesis already contradicted")
        k = 0
        while n < 3:
            k += 1
            r = try_create(f"eval-inf-cap-fill{k}", f"filler {k} (to reach 3)")
            if not r["ok"]:
                print("could not even reach 3 indexes; stopping")
                result["filler_failed"] = r
                return
            n += 1
        listing("with 3")
        r4 = try_create("eval-inf-cap-x", "4th index while 3 exist")
        result["fourth_with_3"] = r4
        fillers = [c for c in created if c.startswith("eval-inf-cap-fill")]
        if not r4["ok"]:
            if not fillers:
                print("no filler of ours to delete (would need to delete a protected index); stopping")
                return
            victim = fillers[-1]
            ok = aw(mc.delete_index(victim))
            created.remove(victim)
            run.write({"kind": "delete", "index": victim, "ok": ok, "label": "free a slot"})
            print(f"deleted {victim}: {ok}")
            listing("after freeing a slot")
            r4b = try_create("eval-inf-cap-x", "4th index retry after delete (now 3rd)")
            result["retry_after_delete"] = r4b

        print("\nfastlane inference call (credits check):")
        with http_client() as hc:
            rec = call(run, endpoint="responses", model="moss/fastlane-1", stream=False, client=hc,
                       body={"input": "Reply with OK.", "max_output_tokens": 8},
                       moss_headers={"X-Moss-Cache": "off"}, extra={"role": "credits_check"})
        result["inference"] = {"status": rec["status"], "error": rec["error"], "text": rec["output_text"],
                               "request_id": rec["x_moss_request_id"]}
        print(f"   status={rec['status']} text={rec['output_text']!r} error={rec['error']} request_id={rec['x_moss_request_id']}")

    def cleanup():
        for name in list(created):
            if name in PROTECTED:
                continue
            try:
                ok = aw(mc.delete_index(name))
            except Exception as e:
                ok = f"FAILED {e!r}"
            run.write({"kind": "delete", "index": name, "ok": ok, "label": "cleanup"})
            print(f"cleanup: deleted {name}: {ok}")
        listing("end")

    def full():
        try:
            body()
        finally:
            cleanup()
            r4, rb = result.get("fourth_with_3"), result.get("retry_after_delete")
            if r4 is not None:
                if not r4["ok"] and rb and rb["ok"]:
                    v = "CONFIRMED: 4th index refused with 3 present; succeeds once one is deleted -> 3-index cap"
                elif r4["ok"]:
                    v = "REJECTED: a 4th index was created while 3 existed -> crash was not a 3-index cap"
                else:
                    v = "INCONCLUSIVE: 4th refused and retry also refused"
                same = (not r4["ok"]) and "usage limit has been reached" in (r4.get("str") or "")
                print(f"\nverdict: {v}\n   error text matches index_scale crash: {same}")
                print(f"   inference still works: {result.get('inference', {}).get('status') == 200}")
                run.write({"kind": "verdict", "verdict": v, "error_matches_index_scale_crash": same, **result})

    main_wrapper(run, full)


if __name__ == "__main__":
    main()
