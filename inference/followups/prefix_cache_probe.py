"""Close-out 3: does the prefix cache ever report cached_tokens?
Fixed ~3,000-token system prompt (instructions) + short varying user question, 5 sequential
calls per model (moss/fastlane-1, anthropic/claude-haiku-5.5), X-Moss-Cache: off, no indexes."""

from ..common import Run, base_args, call, http_client, main_wrapper
from . import SUBDIR

MODELS = ["moss/fastlane-1", "anthropic/claude-haiku-5.5"]
QUESTIONS = ["What is clause 7 about?", "Summarize clause 42 in five words.", "Which clause mentions the number 99?",
             "Is clause 120 about shipping?", "Name one topic from clause 3."]


def system_prompt(n_clauses=150):
    topics = ["shipping", "returns", "warranty", "billing", "privacy", "support", "repairs", "loyalty"]
    lines = [f"Clause {i}: For {topics[i % 8]} matters in region R{i % 17}, procedure P{i * 7 % 101} applies, "
             f"owner team T{i % 11} must respond within {i % 9 + 1} days and log reference REF-{i * 31 % 997:03d}."
             for i in range(1, n_clauses + 1)]
    return "You are a policy assistant. Answer very briefly using only these clauses.\n" + "\n".join(lines)


def main():
    ap = base_args(__doc__)
    ap.add_argument("--clauses", type=int, default=150, help="system prompt size; 150 ~ 6-7.5k tokens, 75 ~ 3-3.7k")
    args = ap.parse_args()
    if args.budget == 1.0:
        args.budget = 0.01
    # separate log per size so both runs are kept
    run = Run("prefix_cache_probe" + ("" if args.clauses == 150 else f"_{args.clauses}"), args.budget, subdir=SUBDIR)
    sysmsg = system_prompt(args.clauses)

    def body():
        print(f"system prompt: {len(sysmsg)} chars (identical on every call)")
        with http_client() as hc:
            for m in MODELS:
                print(f"\n== {m}")
                for i, q in enumerate(QUESTIONS):
                    rec = call(run, endpoint="responses", model=m, stream=False, client=hc,
                               body={"instructions": sysmsg, "input": q, "max_output_tokens": 30},
                               moss_headers={"X-Moss-Cache": "off"}, est_input_tokens=3600, extra={"i": i, "question": q})
                    u = rec["usage"] or {}
                    det = (u.get("raw") or {}).get("input_tokens_details")
                    print(f"   call {i + 1}: HTTP {rec['status']} input_tokens={u.get('input_tokens')} cached_tokens={u.get('cached_tokens')} "
                          f"details={det} total={rec['total_ms']:.0f}ms | {(rec['output_text'] or rec['error'] or '')!s:.50}")

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
