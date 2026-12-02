"""Follow-up 5: sanity checks computed from existing JSONL only (no API requests).

(a) deepseek chat-stream TTFT p50 == p95: raw values + why, and corrected table.
(b) x-ratelimit-* seen per model vs documented limits (errors-and-limits.md).
(c) cached_tokens across all logged calls vs documented prompt caching.
"""

import collections
import glob
import json

from ..common import RESULTS_DIR, Run, pct
from . import SUBDIR

DOC_LIMITS = {"moss/fastlane-1": "120 req/min sustained, burst 10; 600,000 input tokens/min",
              "vendor": "300 req/min sustained, burst 50; no token limit (tokens headers documented on fastlane only)"}


def load(pattern):
    for f in glob.glob(str(RESULTS_DIR / pattern), recursive=True):
        for line in open(f, encoding="utf-8"):
            yield f, json.loads(line)


def main():
    run = Run("sanity", 0.0, subdir=SUBDIR)

    print("== (a) latency: TTFT sample counts and empty answers")
    by = collections.defaultdict(list)
    for _, r in load("latency.jsonl"):
        if r.get("config") and not r.get("warmup"):
            by[r["config"]].append(r)
    ds = by["deepseek/deepseek-v4.1-flash | chat | stream"]
    raw = [None if r["ttft_ms"] is None else round(r["ttft_ms"]) for r in ds]
    print(f"deepseek chat stream raw TTFT (ms), 20 measured: {raw}")
    print(f"  reasoning_tokens per call: {[((r['usage'] or {}).get('raw') or {}).get('completion_tokens_details', {}).get('reasoning_tokens') for r in ds]}")
    print("  cause: max_tokens=48 is fully consumed by reasoning -> no content deltas -> TTFT undefined on 19/20;\n"
          "  the old table printed p50/p95 of a single value while showing n=20 (reporting bug, now fixed in latency.py)")
    rows = []
    print(f"\n{'config':78} {'n':>3} {'ttft_n':>6} {'TTFT p50':>8} {'TTFT p95':>8} {'tot p50':>8} {'empty':>5}")
    for cfg, v in by.items():
        ok = [r for r in v if r["status"] == 200]
        tt = [r["ttft_ms"] for r in ok if r["ttft_ms"] is not None]
        empty = sum(1 for r in ok if not (r["output_text"] or "").strip())
        stream = v[0]["stream"]
        valid = stream and len(tt) >= max(5, len(ok) // 2)
        row = {"config": cfg, "n": len(ok), "ttft_n": len(tt) if stream else None, "empty": empty,
               "ttft_p50": pct(tt, 50) if valid else None, "ttft_p95": pct(tt, 95) if valid else None,
               "total_p50": pct([r["total_ms"] for r in ok], 50)}
        rows.append(row)
        fm = lambda x: f"{x:8.0f}" if x is not None else f"{'-':>8}"
        print(f"{cfg:78} {row['n']:>3} {row['ttft_n'] if stream else '-':>6} {fm(row['ttft_p50'])} {fm(row['ttft_p95'])} "
              f"{fm(row['total_p50'])} {empty:>5}{'  <- EMPTY ANSWERS' if empty else ''}")
    run.write({"kind": "a_latency_fixed", "deepseek_chat_stream_raw_ttft": raw, "rows": rows})

    print("\n== (b) rate-limit headers seen, per model (all logged requests)")
    seen = collections.defaultdict(lambda: {"limits": collections.Counter(), "min_remaining": {}, "resets": set(), "n": 0})
    for _, r in load("**/*.jsonl"):
        rl, m = r.get("ratelimit"), r.get("model")
        if not rl or not m:
            continue
        s = seen[m]
        s["n"] += 1
        s["limits"][f"req={rl.get('x-ratelimit-limit-requests')} tok={rl.get('x-ratelimit-limit-tokens')}"] += 1
        for k, v in rl.items():
            if "remaining" in k and str(v).isdigit():
                s["min_remaining"][k] = min(s["min_remaining"].get(k, int(v)), int(v))
            if "reset" in k:
                s["resets"].add(v)
    out_b = {}
    for m, s in seen.items():
        doc = DOC_LIMITS.get(m, DOC_LIMITS["vendor"])
        print(f"{m:30} n={s['n']:<4} limits={dict(s['limits'])} min_remaining={s['min_remaining']} resets={sorted(s['resets'])}")
        print(f"{'':30} documented: {doc}")
        out_b[m] = {"n": s["n"], "limits": dict(s["limits"]), "min_remaining": s["min_remaining"],
                    "resets": sorted(s["resets"]), "documented": doc}
    run.write({"kind": "b_ratelimits", "per_model": out_b})

    print("\n== (c) cached_tokens across all logged calls")
    cc = collections.defaultdict(lambda: {"calls": 0, "cached_gt0": 0, "max_input": 0})
    for _, r in load("**/*.jsonl"):
        u, m = r.get("usage"), r.get("model")
        if not u or not m:
            continue
        x = cc[m]
        x["calls"] += 1
        x["cached_gt0"] += (u.get("cached_tokens") or 0) > 0
        x["max_input"] = max(x["max_input"], u.get("input_tokens") or 0)
    for m, x in cc.items():
        print(f"{m:30} calls={x['calls']:<4} cached_tokens>0: {x['cached_gt0']}  largest prompt={x['max_input']}")
    print("docs: no minimum prompt length, block size, TTL or cache key is documented (pricing, models, streaming,\n"
          "openai-compatibility, errors-and-limits, llms.txt, changelog checked). So cached_tokens=0 at 473 tokens is\n"
          "NOT explained by the docs; and it was 0 on every call, incl. 10 identical cache-off fastlane repeats.")
    run.write({"kind": "c_cached_tokens", "per_model": {m: dict(x) for m, x in cc.items()},
               "docs_minimum_length": "not documented"})
    print(run.summary())


if __name__ == "__main__":
    main()
