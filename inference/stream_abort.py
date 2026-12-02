"""Stream abort: start a long streamed reply, disconnect after 5 text chunks, record usage.

Per streaming.md, usage only arrives in the final event (Responses: response.completed /
response.incomplete; Chat: last chunk before [DONE]), so a client that disconnects early
never receives it. To get indirect evidence of what was consumed, a tiny probe request is
sent right before and ~3 s after each abort, and x-ratelimit-remaining-tokens (fastlane
only) is compared. That window also refills over the minute, so treat it as a rough signal;
billed usage is only authoritative on the portal Usage page.
"""

import time

from .common import Run, base_args, call, http_client, main_wrapper

MODEL = "moss/fastlane-1"
LONG = "Write a detailed 1,500-word short story about a lighthouse keeper who finds a strange map."
MAX_OUT = 2000
CHUNKS = 5


def main():
    ap = base_args(__doc__)
    ap.add_argument("--model", default=MODEL)
    args = ap.parse_args()
    run = Run("stream_abort", args.budget)

    def probe(hc, label):
        rec = call(run, endpoint="responses", model=args.model, stream=False, client=hc,
                   body={"input": "Reply with OK.", "max_output_tokens": 8},
                   moss_headers={"X-Moss-Cache": "off"}, extra={"role": f"probe_{label}"})
        rem = rec["ratelimit"].get("x-ratelimit-remaining-tokens")
        u = rec["usage"] or {}
        return rem, (u.get("input_tokens") or 0) + (u.get("output_tokens") or 0)

    def body():
        with http_client() as hc:
            for ep in ("responses", "chat"):
                b = ({"input": LONG, "max_output_tokens": MAX_OUT} if ep == "responses"
                     else {"messages": [{"role": "user", "content": LONG}], "max_tokens": MAX_OUT})
                before, _ = probe(hc, f"before_{ep}")
                rec = call(run, endpoint=ep, model=args.model, stream=True, client=hc, body=b,
                           moss_headers={"X-Moss-Cache": "off"}, max_text_chunks=CHUNKS,
                           extra={"role": "aborted_stream", "abort_after_chunks": CHUNKS})
                time.sleep(3)
                after, probe_tokens = probe(hc, f"after_{ep}")
                print(f"== {ep}: status={rec['status']} aborted={rec.get('aborted')} chunks={rec.get('text_chunks')} "
                      f"ttft={rec['ttft_ms'] or 0:.0f}ms closed_at={rec['total_ms']:.0f}ms request_id={rec['x_moss_request_id']}")
                print(f"   events seen: {rec.get('events_seen')}")
                print(f"   usage received by client: {rec['usage']}")
                print(f"   text before abort: {rec['output_text']!r}")
                delta = None
                if before is not None and after is not None:
                    delta = int(before) - int(after) - probe_tokens
                print(f"   x-ratelimit-remaining-tokens before={before} after={after} "
                      f"(minus after-probe's own {probe_tokens} tokens -> ~{delta} tokens attributed to aborted stream; noisy)")
                print(f"   est cost booked: ${rec['est_cost_usd']:.6f} ({rec['cost_note']})\n")
                run.write({"kind": "abort_result", "endpoint": ep, "usage_received": rec["usage"],
                           "remaining_tokens_before": before, "remaining_tokens_after": after,
                           "approx_tokens_consumed_by_aborted": delta,
                           "x_moss_request_id": rec["x_moss_request_id"]})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
