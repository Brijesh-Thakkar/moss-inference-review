# Portal notes (2026-12-02, Chrome on Linux, network: India)

## Onboarding
- Signed up via portal.usemoss.dev/inference (?next=/inference). 6 steps: use case -> language -> sample index -> own data -> snippet. None mention Inference, LLMs or Tasks; final snippet is retrieval-only (MossClient.query).
- Snippet worked first try. First run 51.5 s: a silent 87 MB model download (moss-minilm) inside load_index. Later runs: load_index ~4.6 s every process start, query p50 ~2.5 ms (results/cold_start_*.txt).

## Search demo (sample index, in browser)
- "how do I add a teammate": scores shown 1.00, 0.30, 0.75 (not in score order).
- "what's the weather": 3 results at 0.00 shown like real answers; no "nothing relevant" state.
- Typo "how do i ad a temate": right docs, scores 0.09 / 0.06 / 0.00.
- Paraphrase "invite my coworker" and "configure SSO": good.

## Tasks
- List shows status, model, time, cost; header: 83 tasks, 99% success, median 31 s, $1.23.
- Task detail: full recording with captions + per-step screenshots with timestamps. Best part of the Portal.
- "Success rate" means finished, not correct: the run that answered 9 (truth 10) counts as succeeded.
- Recording/steps are in the Portal but not in the API (trace_available: true, no route; no list-tasks endpoint).

## Playground
- Fastlane + eval-inf-grounding answered 4419 correctly; shows retrieval 17 ms, first token 399 ms, total 510 ms, tokens, request ID, Get code.
- Does not show which facts were retrieved.
- "hellooo" with an index attached used 414 input tokens: retrieval runs and injects facts even for a greeting.

## Logs & Traces / Analytics / Usage
- Request-ID search found my API call ff186ad9... (haiku, 86,703 tokens in): API-to-Portal tracing works.
- Server first token p50 162 ms vs my client TTFT 374 ms: ~200 ms is network from India.
- No "Tasks" route in the filter, so task agent calls mix with my own calls. A request-ID search ignores the route filter (same row under Moss and BYOK); without search, BYOK correctly shows 0.
- Index events: clear audit trail (Init/Confirmed/Created/Deleted). Upsert of an existing doc shows "Docs added +1" while the count stays 15; only relative times ("3h ago"); no event for "live in inference retrieval" (where the 14-68 s lag sits).
- Usage reconciles: rows sum to $1.69; tasks $1.23 equals my summed usage.cost; 87 retrievals x $0.0005 = $0.04.
- Analytics "Spend $1.32" differs from Usage total $1.69 with no explanation of scope.
- Retrieval analytics: chart y-axis labels all read "0"; "Queries 18" counts SDK text queries only, the 87 inference retrievals don't appear there.
- Usage trend chart stacks MB, minutes, queries and tokens on one axis.
- I couldn't find the remaining credit balance on the Usage page.
- Free plan index cap is 3; hitting it returns "usage limit has been reached; billing must be updated" (code UNAUTHORIZED).

## Top 3 fixes
1. An Inference + Tasks quickstart for ?next=/inference signups.
2. Expose task steps/trace and retrieved facts via the API (the Portal already has them).
3. Honest limits: a real index-cap error, a visible credit balance, and an index event for "live in retrieval".
