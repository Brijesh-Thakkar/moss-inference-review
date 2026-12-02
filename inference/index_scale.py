"""Index scale: create indexes of 75 / 1,000 / 5,000 synthetic docs, record creation
time, then time load_index in a FRESH Python process (subprocess) 3x each. One
discarded warm-up subprocess per size runs first so the embedding model is already
cached locally. Each scale index is deleted right after it is measured (before the
next size is created) so the project never exceeds its 3-index cap; a pre-create
check refuses to run if creating would make more than 3. Pre-existing indexes
(e.g. agent-memory-context) are never touched.
No inference requests are made, so --budget is not consumed.
"""

import asyncio
import json
import statistics
import subprocess
import sys
import time

from moss import DocumentInfo

from .common import ROOT, Run, base_args, main_wrapper, moss_client

SIZES = [75, 1_000, 5_000]
RUNS = 3
COLORS = ["amber", "cobalt", "jade", "slate", "crimson", "ivory", "teal"]


def synth_docs(n):
    return [DocumentInfo(id=f"d{i}", text=(
        f"Product SKU-{i:05d} is a {COLORS[i % 7]} widget stocked in warehouse W{i % 13}. "
        f"It ships in {i % 9 + 1} business days and costs {10 + i % 250} dollars."))
        for i in range(n)]


def probe(name):
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, "-m", "inference._load_probe", name], cwd=ROOT,
                       capture_output=True, text=True, timeout=600)
    wall = (time.perf_counter() - t0) * 1000
    if p.returncode != 0:
        return {"error": p.stderr.strip()[-1500:], "process_wall_ms": wall}
    return {**json.loads(p.stdout.strip().splitlines()[-1]), "process_wall_ms": wall}


def main():
    ap = base_args(__doc__)
    ap.add_argument("--sizes", type=int, nargs="+", default=SIZES)
    ap.add_argument("--subdir", default=None, help="write JSONL under results/inference/<subdir>/")
    args = ap.parse_args()
    run = Run("index_scale", args.budget, subdir=args.subdir)
    stamp = time.strftime("%Y%m%d%H%M%S")
    loop = asyncio.new_event_loop()
    mc = moss_client()
    created = []
    rows = []

    def drop(name):
        try:
            ok = loop.run_until_complete(mc.delete_index(name))
            created.remove(name)
            run.write({"kind": "delete", "index": name, "ok": ok})
            print(f"       deleted {name}: {ok}")
        except Exception as e:
            run.write({"kind": "delete", "index": name, "ok": False, "error": repr(e)})
            print(f"!! failed to delete {name}: {e!r}")

    def body():
        try:
            for n in args.sizes:
                name = f"eval-inf-scale-{n}-{stamp}"
                existing = [i.name for i in loop.run_until_complete(mc.list_indexes())]
                run.write({"kind": "precheck", "docs": n, "existing": existing})
                if len(existing) >= 3:
                    print(f"!! {len(existing)} indexes exist {existing}; creating another would exceed the cap. Stopping.")
                    break
                docs = synth_docs(n)
                t0 = time.perf_counter()
                res = loop.run_until_complete(mc.create_index(name, docs))  # wait=True: returns when built
                create_ms = (time.perf_counter() - t0) * 1000
                created.append(name)
                info = loop.run_until_complete(mc.get_index(name))
                run.write({"kind": "create", "index": name, "docs": n, "create_ms": create_ms,
                           "job_id": getattr(res, "job_id", None), "doc_count": info.doc_count,
                           "status": str(getattr(info.status, "value", info.status))})
                print(f"{n:>5} docs: create_index {create_ms:.0f} ms (doc_count={info.doc_count})")
                warm = probe(name)
                run.write({"kind": "load_probe", "index": name, "docs": n, "warmup": True, **warm})
                print(f"       warm-up subprocess (discarded): {warm}")
                loads = []
                for r in range(RUNS):
                    res_p = probe(name)
                    run.write({"kind": "load_probe", "index": name, "docs": n, "warmup": False, "run": r, **res_p})
                    print(f"       run {r + 1}: {res_p}")
                    if "load_index_ms" in res_p:
                        loads.append(res_p["load_index_ms"])
                rows.append({"docs": n, "create_ms": create_ms, "load_ms": loads,
                             "load_median_ms": statistics.median(loads) if loads else None})
                drop(name)  # free the slot before the next size
        finally:
            for name in list(created):
                drop(name)
            print(f"\n{'docs':>6} {'create ms':>10} {'load_index ms (3 fresh procs)':>32} {'median':>8}")
            for r in rows:
                print(f"{r['docs']:>6} {r['create_ms']:>10.0f} {', '.join(f'{x:.0f}' for x in r['load_ms']):>32} "
                      f"{r['load_median_ms'] or 0:>8.0f}")
            run.write({"kind": "result", "rows": rows})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
