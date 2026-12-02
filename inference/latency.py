"""Latency: p50/p95 TTFT and total time per model x endpoint x stream, plus
moss/fastlane-1 with X-Moss-Indexes (grounding index) vs no index.

- Configs are interleaved round-robin (one request per config per round) so network
  drift spreads evenly across configs.
- The first 2 rounds are warm-ups: logged (warmup=true) but excluded from stats.
- X-Moss-Cache: off on every request: the prompt is fixed, so the reply cache would
  otherwise answer repeats without calling the model.
- TTFT = time to first text delta; only defined for streaming requests.
"""

import asyncio

from .common import Run, base_args, call, http_client, main_wrapper, moss_client, pct
from .grounding_data import INDEX, ensure_index

MODELS = [
    "moss/fastlane-1",
    "anthropic/claude-haiku-5.5",
    "google/gemini-3.5-flash-lite",
    "deepseek/deepseek-v4.1-flash",
]
PROMPT = "In one short sentence, what is a thermal camera used for?"
MAX_OUT = 48
WARMUP = 2


def build_configs():
    cfgs = []
    for m in MODELS:
        for ep in ("responses", "chat"):
            for st in (True, False):
                cfgs.append({"label": f"{m} | {ep} | {'stream' if st else 'non-stream'}",
                             "model": m, "endpoint": ep, "stream": st, "hdrs": {"X-Moss-Cache": "off"}})
    for idx in (False, True):
        h = {"X-Moss-Cache": "off"}
        if idx:
            h["X-Moss-Indexes"] = INDEX
        cfgs.append({"label": f"moss/fastlane-1 | responses | stream | {'WITH index' if idx else 'no index'} (retrieval pair)",
                     "model": "moss/fastlane-1", "endpoint": "responses", "stream": True, "hdrs": h,
                     "pair": "with_index" if idx else "no_index"})
    return cfgs


def main():
    ap = base_args(__doc__)
    ap.add_argument("-n", type=int, default=20, help="measured requests per config")
    args = ap.parse_args()
    run = Run("latency", args.budget)
    cfgs = build_configs()
    stats = {c["label"]: {"ttft": [], "total": [], "retrieve": [], "err": 0, "empty": 0} for c in cfgs}

    def body():
        print("ensuring grounding index for the retrieval pair ...")
        run.write({"kind": "index", **asyncio.run(ensure_index(moss_client()))})
        rounds = WARMUP + args.n
        print(f"{len(cfgs)} configs x {rounds} rounds ({WARMUP} warm-up) = {len(cfgs) * rounds} requests\n")
        try:
            _loop(rounds)
        finally:
            report()  # partial stats too, if the budget guard stops the run

    def _loop(rounds):
        with http_client() as hc:
            for rnd in range(rounds):
                warm = rnd < WARMUP
                for c in cfgs:
                    b = ({"input": PROMPT, "max_output_tokens": MAX_OUT} if c["endpoint"] == "responses"
                         else {"messages": [{"role": "user", "content": PROMPT}], "max_tokens": MAX_OUT})
                    rec = call(run, endpoint=c["endpoint"], model=c["model"], body=b, stream=c["stream"],
                               moss_headers=c["hdrs"], client=hc,
                               extra={"config": c["label"], "round": rnd, "warmup": warm, "pair": c.get("pair")})
                    if warm:
                        continue
                    s = stats[c["label"]]
                    if rec["status"] != 200 or rec.get("stream_error"):
                        s["err"] += 1
                        continue
                    if not (rec["output_text"] or "").strip():
                        s["empty"] += 1  # e.g. reasoning used the whole max_tokens; no answer text
                    s["total"].append(rec["total_ms"])
                    if rec["ttft_ms"] is not None:
                        s["ttft"].append(rec["ttft_ms"])
                    if rec.get("x_moss_retrieve_ms") not in (None, ""):
                        s["retrieve"].append(float(rec["x_moss_retrieve_ms"]))
                print(f"round {rnd + 1}/{rounds}{' (warm-up)' if warm else ''} done, spend ${run.spent:.4f}")

    def f(x):
        return f"{x:8.0f}" if x is not None else f"{'-':>8}"

    def report():
        # n = successful requests; ttft_n = streams that produced any text (TTFT is only defined
        # for those). Rows with empty answers are flagged: their timings do not measure an answer.
        print(f"\n{'config':78} {'n':>3} {'ttft_n':>6} {'TTFT p50':>8} {'TTFT p95':>8} {'tot p50':>8} {'tot p95':>8} {'err':>3} {'empty':>5}")
        rows = []
        for c in cfgs:
            s = stats[c["label"]]
            row = {"config": c["label"], "n": len(s["total"]), "ttft_p50": pct(s["ttft"], 50),
                   "ttft_p95": pct(s["ttft"], 95), "total_p50": pct(s["total"], 50),
                   "total_p95": pct(s["total"], 95), "errors": s["err"],
                   "retrieve_ms_p50": pct(s["retrieve"], 50), "ttft_n": len(s["ttft"]), "empty": s["empty"]}
            if c["stream"] and len(s["ttft"]) < max(5, len(s["total"]) // 2):
                row["ttft_p50"] = row["ttft_p95"] = None  # too few samples to report percentiles
            rows.append(row)
            print(f"{c['label']:78} {row['n']:>3} {row['ttft_n'] if c['stream'] else '-':>6} {f(row['ttft_p50'])} "
                  f"{f(row['ttft_p95'])} {f(row['total_p50'])} {f(row['total_p95'])} {s['err']:>3} "
                  f"{s['empty']:>5}{'  <- EMPTY ANSWERS' if s['empty'] else ''}")
        pair = {r["config"]: r for r in rows if "retrieval pair" in r["config"]}
        if len(pair) == 2:
            no, yes = [pair[k] for k in sorted(pair, key=lambda k: "WITH" in k)]
            if no["ttft_p50"] and yes["ttft_p50"]:
                print(f"\nretrieval overhead on TTFT (fastlane, stream): p50 {yes['ttft_p50'] - no['ttft_p50']:+.0f} ms, "
                      f"p95 {yes['ttft_p95'] - no['ttft_p95']:+.0f} ms; X-Moss-Retrieve-Ms p50 = "
                      f"{yes['retrieve_ms_p50'] if yes['retrieve_ms_p50'] is not None else 'n/a'}")
        run.write({"kind": "stats", "rows": rows})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
