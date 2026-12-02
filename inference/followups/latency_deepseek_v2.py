"""Close-out 2: deepseek latency re-run. Only the 4 deepseek configs, round-robin,
2 warm-up rounds (logged, excluded) + 20 measured, max tokens 300, reasoning effort as low
as the API accepts (probed: none -> minimal -> low). X-Moss-Cache: off on every request."""

import statistics

from ..common import Run, base_args, call, http_client, main_wrapper, pct
from . import SUBDIR

MODEL = "deepseek/deepseek-v4.1-flash"
PROMPT = "In one short sentence, what is a thermal camera used for?"  # same as the original latency test
MAX_OUT = 300
WARMUP = 2
EFFORTS = ["none", "minimal", "low"]


def body_for(ep, effort):
    if ep == "responses":
        b = {"input": PROMPT, "max_output_tokens": MAX_OUT}
        if effort:
            b["reasoning"] = {"effort": effort}
    else:
        b = {"messages": [{"role": "user", "content": PROMPT}], "max_tokens": MAX_OUT}
        if effort:
            b["reasoning_effort"] = effort
    return b


def main():
    ap = base_args(__doc__)
    ap.add_argument("-n", type=int, default=20)
    args = ap.parse_args()
    if args.budget == 1.0:
        args.budget = 0.02
    run = Run("latency_deepseek_v2", args.budget, subdir=SUBDIR)
    cfgs = [(ep, st) for ep in ("responses", "chat") for st in (True, False)]
    stats = {c: {"ttft": [], "total": [], "empty": 0, "err": 0, "reasoning": [], "out": []} for c in cfgs}

    def body():
        hdrs = {"X-Moss-Cache": "off"}
        effort = {}
        with http_client() as hc:
            print("== probing lowest accepted reasoning effort per endpoint")
            for ep in ("responses", "chat"):
                effort[ep] = None
                for e in EFFORTS:
                    rec = call(run, endpoint=ep, model=MODEL, body=body_for(ep, e), stream=False, moss_headers=hdrs,
                               client=hc, extra={"role": "effort_probe", "effort": e})
                    d = ((rec["usage"] or {}).get("raw") or {})
                    rt = ((d.get("output_tokens_details") or d.get("completion_tokens_details") or {}).get("reasoning_tokens"))
                    err = (rec["error"] or {}).get("error", {}) if isinstance(rec["error"], dict) else {}
                    print(f"   {ep:9} effort={e:8} -> HTTP {rec['status']} reasoning_tokens={rt} "
                          f"text={(rec['output_text'] or '')[:40]!r} {err.get('code') or ''} {err.get('message') or ''}")
                    if rec["status"] == 200:
                        effort[ep] = e
                        break
            print(f"   using: {effort}\n")
            run.write({"kind": "effort_chosen", **effort})
            for rnd in range(WARMUP + args.n):
                warm = rnd < WARMUP
                for ep, st in cfgs:
                    rec = call(run, endpoint=ep, model=MODEL, body=body_for(ep, effort[ep]), stream=st,
                               moss_headers=hdrs, client=hc,
                               extra={"config": f"{ep}|{'stream' if st else 'non-stream'}", "round": rnd, "warmup": warm,
                                      "effort": effort[ep]})
                    if warm:
                        continue
                    s = stats[(ep, st)]
                    if rec["status"] != 200 or rec.get("stream_error"):
                        s["err"] += 1
                        continue
                    s["total"].append(rec["total_ms"])
                    if rec["ttft_ms"] is not None:
                        s["ttft"].append(rec["ttft_ms"])
                    if not (rec["output_text"] or "").strip():
                        s["empty"] += 1
                    d = (rec["usage"] or {}).get("raw") or {}
                    s["reasoning"].append((d.get("output_tokens_details") or d.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
                    s["out"].append((rec["usage"] or {}).get("output_tokens") or 0)
                print(f"round {rnd + 1}/{WARMUP + args.n}{' (warm-up)' if warm else ''} spend ${run.spent:.4f}")
        report(effort)

    def report(effort):
        f = lambda x: f"{x:7.0f}" if x is not None else f"{'-':>7}"
        print(f"\n{'config':26} {'n':>3} {'ttft_n':>6} {'TTFT p50':>8} {'TTFT p95':>8} {'tot p50':>7} {'tot p95':>7} {'empty':>5} {'reason tok p50':>14} {'out tok p50':>11}")
        rows = []
        for (ep, st), s in stats.items():
            row = {"config": f"deepseek | {ep} | {'stream' if st else 'non-stream'}", "effort": effort.get(ep), "n": len(s["total"]),
                   "ttft_n": len(s["ttft"]) if st else None, "ttft_p50": pct(s["ttft"], 50), "ttft_p95": pct(s["ttft"], 95),
                   "total_p50": pct(s["total"], 50), "total_p95": pct(s["total"], 95), "empty": s["empty"], "errors": s["err"],
                   "reasoning_tokens_p50": statistics.median(s["reasoning"]) if s["reasoning"] else None,
                   "output_tokens_p50": statistics.median(s["out"]) if s["out"] else None}
            rows.append(row)
            print(f"{row['config']:26} {row['n']:>3} {row['ttft_n'] if st else '-':>6} {f(row['ttft_p50']):>8} {f(row['ttft_p95']):>8} "
                  f"{f(row['total_p50'])} {f(row['total_p95'])} {row['empty']:>5} {row['reasoning_tokens_p50']!s:>14} {row['output_tokens_p50']!s:>11}")
        run.write({"kind": "stats", "effort": effort, "rows": rows})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
