# Portal reconciliation (2026-12-02)

Compares the numbers the Moss Portal showed on Dec 2 (screenshots taken 18:37–18:45 IST, `notes/screenshots/`) with our own JSONL logs under `results/`. No new API calls were made. Our side is computed by `python scripts/reconcile_portal.py`.

Sources on our side:
- Inference: every request record in `results/inference/*.jsonl` and `results/inference/followups/*.jsonl` (615 requests to `/responses` or `/chat/completions`, plus 1 `/models`).
- Tasks: `results/tasks/requests.jsonl` (every HTTP call), `results/tasks/summary.jsonl` (per-task `usage`), `results/tasks/CONC/*/tasks.json` (21-task burst).
- Local SDK: `results/cold_start_*.txt`.

## Table

| Metric | Portal | Ours | Match? | Explanation |
|---|---|---|---|---|
| Inference requests we sent directly | (not shown separately) | 615 logged; 614 got an HTTP response | n/a | 1 request (haiku, `context_limit`) ended in a client-side connection error after 20 s with no response. 1 more call went to `/models`. |
| Logs & Traces requests | 1,180 | 614 + 562 task model calls = 1,176 | yes, +4 | The Logs page counts task agent model calls too (no "Tasks" route). Our 82 tasks report `usage.model_calls` = 562 in total. The other 4 match the 4 moss-fast rows at 18:34:17–18:34:41 in the Logs screenshot. They belong to the 83rd task (see Tasks row), which is not in our logs. Assumes `/models` and the no-response request are not counted. |
| Analytics requests | 1,175 | 1,180 − 5 rejected | yes | 1,175 = 1,180 minus the 5 rejected requests (next row). Both pages cover all of Dec 2, so the different time windows (24 h vs 30 days) do not explain it. Analytics appears to exclude rejected requests. |
| Rejected (Logs) | 5 | 5 HTTP 400 | yes | 4 from `compat_edges` (previous_response_id, temperature on haiku, web_search tool, stop on gpt-6-luna) and 1 from `context_limit` (68,281 prompt tokens > 64,000 on haiku). |
| Errors (Logs) / success (Analytics) | 0.1% / 99.9% | 0 inference 5xx | not derivable | None of our direct requests got a 5xx. The ~1 error out of ~1,180 may be a task agent call; task model calls are not visible to us one by one. |
| Reply cache (Logs) | 0.9% | 11 hits | yes | 11 responses with 0 prompt tokens (10 in `cache`, 1 in `cache_stale_v2`). 11 / 1,180 = 0.93%. |
| Retrievals (Usage) | 87 | 87 | yes | 111 requests carried `X-Moss-Indexes`. 13 of them also sent `X-Moss-Retrieve: off` and 11 were reply-cache hits. Both groups show `x-moss-retrieve-ms: 0.0`. 111 − 13 − 11 = 87. The 2 Playground messages with an index came after the 18:41 Usage screenshot. |
| Text queries (Usage / Analytics) | 18 | 60 logged local queries | no | `cold_start_*.txt` shows 3 runs × 20 `query()` calls on a locally loaded index. Those calls run in-process. The 18 are probably the browser search demo and onboarding snippet runs, which we did not log. Not derivable. |
| Tokens: anthropic/claude-haiku-5.5 (in / cached / out) | 291K / 45K / 4.5K | 291,089 / 45,012 / 4,491 | yes | Portal "in" excludes cached tokens: 336,101 total in − 45,012 cached = 291,089. |
| Tokens: moss/fastlane-1 | 67K / 33.3K / 4.7K | 66,827 / 33,280 / 4,609 | yes (out ~±0.1K) | Output excludes the 187 tokens of the 11 reply-cache hits; including them gives 4,796. 2 aborted streams (`stream_abort`) produced output we never got usage for. |
| Tokens: deepseek/deepseek-v4.1-flash | 6.8K / 0 / 7.2K | 6,796 / 0 / 7,204 | yes | |
| Tokens: google/gemini-3.5-flash-lite | 2.8K / 0 / 1.9K | 2,816 / 0 / 1,905 | yes | |
| Tokens: openai/gpt-6-luna | 40.4K / 0 / 5 | 40,400 / 0 / 5 | yes | |
| Inference tokens total | 408K / 78.3K / 18.3K | 407,928 / 78,292 / 18,214 (excl. cache hits) | yes | |
| Inference token cost | $0.08 | $0.123 (our estimate) | no | Our estimate uses the per-model prices from the docs (`inference/pricing.py`). It is about 1.5× the Portal charge. The Portal does not show per-token prices, so the gap is not derivable. |
| 4xx we triggered | Rejected 5 (inference only) | 5 inference 400, 11 Tasks API 400, 1 Tasks API 409, 1 SDK index-cap error | partly | Only the 5 inference 400s appear in the Portal (as Rejected). The L4 400s, the C1 `files` 409 and the SDK `UNAUTHORIZED` index-cap error appear on no Portal page we saw. |
| Tasks created | 83 | 82 (all 202) | yes, +1 | Our creates ran 09:57–11:44 UTC (15:27–17:14 IST). The 83rd, "Count 5-star books on books.toscrape.com", was created at 6:34 PM IST, after the harness stopped. It is not in our logs. |
| Tasks success rate | 99% (81 of 82) | 80 completed, 1 failed, 1 cancelled | yes, +1 | Cancelled tasks (L3) are left out of the denominator. 80 + the 83rd task = 81 succeeded. The failure is L2b's first run (`no_answer`). "Succeeded" means finished: the L1 run that answered 9 (truth 10) is counted as a success. |
| Tasks spend | $1.23 | $1.2261 summed `usage.cost.total_usd` | yes | `total_usd` = `model_usd` ($1.1981) + `browser_usd` ($0.0280). `traffic_usd` is null on every task. Adding the 83rd task (Portal lists $0.008) gives about $1.234. |
| Task model tokens cost | $1.21 | $1.1981 | yes, +$0.012 | The difference is about one moss-fast task, which matches the 83rd task. |
| moss-fast (in / cached / out, cost) | 847K / 1.8M / 114K, $0.46 | 835,772 / 1,768,129 / 112,533, $0.4529 model | yes, +1 task | The gap is about 11K in / 1.5K out / $0.008, about one C3-sized task. |
| moss-balanced | 97K / 321K / 3.9K, $0.37 | 96,973 / 321,275 / 3,867, $0.3673 | yes | |
| moss-advanced | 99.4K / 324K / 4.1K, $0.38 | 99,373 / 324,280 / 4,127, $0.3779 | yes | |
| Cloud browser time | 44 min, $0.03 | 43.45 min, $0.0280 | yes | The 83rd task ran for 32 s. |
| Analytics tokens | 4.1M | 4,070,950 | yes | 486,220 inference in (incl. cached) + 18,401 inference out + 3,445,802 task in (incl. cached) + 120,527 task out, plus the 83rd task. |
| Docs ingested / Ingest | 10.7 MB, $0.32 | 6,100 docs written | not derivable | 15 (grounding index) + 6 one-doc upserts + 6,075 (`index_scale`: 75, 1,000, 5,000) + 4 (`index_limit`: 2 indexes × 2 docs). The onboarding sample index (agent-memory-context, 75 docs) was created in the Portal and is not in our logs. We did not log bytes, so MB cannot be checked. |
| Egress | 40 MB, $0.00 | not logged | not derivable | Probably index downloads by `load_index` (12 `index_scale` probes + 3 cold starts + others). We did not log bytes. |
| Session minutes | 0.3 min (0.262), $0.01 | not logged | not derivable | |
| Storage | 969.2 KB, 2 indexes | 2 indexes left (eval-inf-grounding 15 docs, agent-memory-context 75 docs) | yes (count) | Every index created by `index_scale` and `index_limit` was deleted afterwards. |
| First token | Analytics 164 ms; Logs p50 162 ms / p95 517 ms | client TTFT p50 373.8 ms (fastlane, /responses, stream, n=20) | see note | The Portal measures first token on the server. Our TTFT is measured on the client in India. The ~210 ms difference is roughly the network round trip from India. The Portal figure covers all models and task calls, so this is approximate. |

## 1,175 vs 1,180

The difference is derivable. The Logs page counts 1,180 requests and shows "Rejected 5". Our logs contain exactly 5 inference requests that got HTTP 400 (listed in the Rejected row). 1,180 − 5 = 1,175, and both pages cover all of Dec 2. So the Analytics count appears to exclude rejected requests. The Portal does not say so.

## $1.32 vs $1.69

This is derivable from the Portal's own rows, not from our logs. Analytics "Spend" matches the model and browser charges only:
- inference tokens $0.08 + browser tasks $1.23 = $1.31, which is $1.32 within per-row rounding.
- The Usage total also includes ingest $0.32, retrievals $0.04, session minutes $0.01 and text queries $0.01: $1.31 + $0.38 = $1.69.

Our logs confirm the browser task part ($1.2261 + the 83rd task). They do not give the Portal's inference token charge, because our price estimate ($0.123) is higher than the Portal's $0.08. The Portal does not say which rows Analytics "Spend" includes.

## First token: server vs client

Server-side first token p50 is 162 ms (Logs) and the Analytics average is 164 ms. Our client-side TTFT p50 is 373.8 ms for `moss/fastlane-1` on `/responses` with streaming (`results/inference/followups/sanity.jsonl`, n=20). The ~210 ms gap is roughly the network round trip from India to the Moss endpoint plus TLS and stream framing. The Portal figure mixes all models and task agent calls, so this is a rough comparison.
