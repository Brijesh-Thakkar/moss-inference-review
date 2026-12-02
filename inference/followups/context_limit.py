"""Follow-up 4: where does the prompt limit actually bite?

anthropic/claude-haiku-5.5 (documented 64,000 prompt tokens on the Moss key; the
earlier compat ramp was accepted up to 86,703): ramp ~100k, ~128k, ~150k input
tokens, stop at first error. Then one ~70k request on openai/gpt-6-luna (documented
128,000) for comparison. Sizes calibrated from the earlier run: ~26.0 tokens per
filler sentence. Records actual usage.input_tokens accepted and exact errors.
"""

from ..common import Run, base_args, main_wrapper, openai_client, sdk_call
from . import SUBDIR, remaining_budget

SENT = "The quick brown fox jumps over the lazy dog near the quiet river bank. "
TPS = 26.0  # tokens per sentence, measured in compat_edges ramp


def main():
    args = base_args(__doc__).parse_args()
    run = Run("context_limit", min(args.budget, remaining_budget()), subdir=SUBDIR)
    c = openai_client()
    rows = []

    def one(model, target):
        n = int((target - 15) / TPS)
        prompt = "Ignore the filler text below and reply only with OK.\n\n" + SENT * n
        p = {"model": model, "input": prompt, "max_output_tokens": 16}
        for attempt in range(2):  # one retry on a transport failure (no HTTP response)
            rec = sdk_call(run, endpoint="/responses", model=model, params={"model": model, "max_output_tokens": 16},
                           est_input_tokens=target, fn=lambda: c.responses.with_raw_response.create(**p),
                           extra={"target_tokens": target, "sentences": n, "prompt_chars": len(prompt), "attempt": attempt})
            if rec["status"] is not None:
                break
            print(f"{model:28} target~{target:>7,} -> transport error after {rec['total_ms']:.0f} ms: {rec['error']}; retrying in 10 s")
            import time; time.sleep(10)
        e = (rec["error"] or {}).get("error", {}) if isinstance(rec["error"], dict) else {}
        u = rec["usage"] or {}
        row = {"model": model, "target": target, "status": rec["status"], "input_tokens": u.get("input_tokens"),
               "code": e.get("code"), "type": e.get("type"), "message": e.get("message"),
               "request_id": rec.get("x_moss_request_id"), "est_cost": rec["est_cost_usd"],
               "transport_error": rec["error"] if rec["status"] is None else None}
        rows.append(row)
        run.write({"kind": "row", **row})
        print(f"{model:28} target~{target:>7,} -> HTTP {rec['status']} input_tokens={u.get('input_tokens')} "
              f"code={e.get('code')} cost=${rec['est_cost_usd']:.4f}" + (f"\n{'':30}message: {e.get('message')}" if e else ""))
        return rec["status"] == 200

    def body():
        for t in (100_000, 128_000, 150_000):
            if not one("anthropic/claude-haiku-5.5", t):
                break
        one("openai/gpt-6-luna", 70_000)

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
