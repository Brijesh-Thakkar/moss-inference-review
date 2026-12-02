# Moss Inference: follow-up report (2026-12-02)

All 5 follow-up items are done. Follow-up spend was **$0.0119** (cap $0.10).
Raw logs are in `results/inference/followups/*.jsonl`. The project is back to its original state: 2 indexes, with f02 = 4419.

## Headline findings

1. **The index cap error message is misleading.** A 4th index is refused with `UNAUTHORIZED` and a "billing must be updated" message, even though billing is fine. The real cause is a 3-index cap.
2. **Index updates reach inference retrieval later than the SDK.** The SDK sees an update as soon as the job completes. Inference retrieval saw it 5–48 s later.
3. **Haiku's 64k limit is checked against Moss's own token estimate, not billed tokens.** A call billed at 86,703 input tokens was accepted. A refusal at "about 68,281" tokens was for a prompt that would bill at about 100k.
4. **The deepseek latency numbers are invalid.** All 48 `max_tokens` went to reasoning, so most answers were empty. The stats bug that hid this is fixed.
5. **The rate-limit headers disagree with the docs** for both fastlane and vendor models.
6. **`cached_tokens` was 0 on every one of 468 calls**, across every model. The docs state no minimum length, so the docs don't explain this.

---

## 1. index_limit: confirmed, it's a 3-index cap

| Step | Indexes | Result |
|---|---|---|
| start | 2 (agent-memory-context 75, eval-inf-grounding 15) | — |
| create filler | 2 → 3 | OK |
| create 4th tiny index | 3 | **refused** |
| delete filler, retry | 2 | OK |
| fastlane call | — | 200 `OK` (credits fine) |

The exact error, identical to the one that crashed index_scale:
- `moss_core.MossError`, code `UNAUTHORIZED`
- str: `The project's usage limit has been reached; billing must be updated before it can be used.`
- detail: `The project's usage limit is exceeded.`

The message and the code both point at billing and auth; the real cause is the index count. I couldn't find the cap in the docs.

## 2. index_scale: fixed and rerun

Each index is now deleted before the next size is created, and the script checks the index count before every create.

| docs | create_index | load_index, 3 fresh processes | median |
|---|---|---|---|
| 75 (earlier run) | 9.4 s | 4331, 4297, 10873 ms | 4.3 s |
| 1,000 | 11.2 s | 4632, 4772, 4527 ms | 4.6 s |
| 5,000 | 26.7 s | 5821, 5679, 5948 ms | 5.8 s |

`load_index` is mostly fixed overhead (about 4.3 s even at 75 docs). Going from 75 to 5,000 docs (67×) adds only about 1.5 s. Interpreter import plus client init is about 40 ms.

## 3. propagation: retrieval lags the SDK

All times are seconds from the start of the `add_docs` call. The polling granularity is 5 s.

| phase | job complete | SDK stored doc | SDK fresh load+query | inference retrieval |
|---|---|---|---|---|
| 4419 → 5523 | 8.0 | first round (≤13.4) | first round (≤13.4) | **13.9** (round 0 at 8.0 s still answered 4419) |
| 5523 → 4419 | 7.0 | first round (≤12.8) | first round (≤12.8) | **55.6** (9 rounds answered the old 5523) |

- `add_docs` itself blocks for about 7 s. After it returns, the job is already complete or completes within 0.3–0.5 s.
- The SDK is consistent as soon as the job completes.
- Inference retrieval runs from a separately refreshed copy and lagged by between ~5 s and ~48 s.
- This explains the earlier **cache test verdict of INCONCLUSIVE**. The cache-off control was asked right after the job completed, before retrieval had refreshed. The stale-cache test needs to wait for retrieval to converge first.

## 4. context_limit on haiku and gpt-6-luna

| model | target | result |
|---|---|---|
| claude-haiku-5.5 | ~100k | **400 `context_length_exceeded`**: "This request has about 68281 prompt tokens. The limit is 64000." |
| (earlier compat run) haiku | — | 200, **billed input_tokens = 86,703** |
| gpt-6-luna | "70k" | 200, input_tokens = **40,400** |

- Moss checks the limit with its own token estimator: about 17.8 tokens per filler sentence. Haiku's billed usage counts about 26 per sentence. So the effective haiku cap is around 93k *billed* tokens, not the documented 64k.
- The ramp stopped at the first error, so 128k and 150k were never sent.
- **Caveat:** I sized prompts from haiku's tokenizer, so the luna request was really 40k, not 70k. A true 70k luna test still needs to be run (about $0.007).
- The first 100k attempt failed at the transport level after 20 s, with no HTTP response and no request id. The retry got the clean 400 above. That's worth noting as possible flakiness on large bodies.

## 5. Sanity checks (no new requests)

**(a) deepseek TTFT p50 == p95 == 685 ms.** Of the 20 raw values, only one is a number (685); the other 19 are `None`.
- `reasoning_tokens` was 48 on 19 calls (42 on the other). The model spent the whole `max_tokens=48` on hidden reasoning, so no content arrived.
- Across all 80 deepseek latency calls, 72 answers were empty. Every deepseek latency number measures "time to exhaust 48 reasoning tokens", not time to an answer.
- The bug: the table showed `n=20` while computing percentiles from 1 value.
- Fixed in `inference/latency.py`. The table now shows `ttft_n` and `empty` columns, suppresses percentiles when there are too few samples, and flags rows with empty answers.
- Corrected TTFT p50 / p95 (ms):

  | model | p50 | p95 |
  |---|---|---|
  | fastlane | 374 | 498–1280 |
  | haiku | 627–656 | about 1430 |
  | gemini flash-lite | 743–768 | about 1700 |
  | deepseek | invalid | invalid |

- The retrieval pair shows +1 ms (p50) TTFT for grounded calls, with `X-Moss-Retrieve-Ms` ≈ 10 ms.

**(b) Rate-limit headers vs docs**

| model | header limit req / tok | min remaining req | documented |
|---|---|---|---|
| fastlane-1 | 300 / **2,400,000** | 9 | 120 rpm (burst 10), **600,000** input tok/min |
| vendor (haiku, gemini, deepseek, luna) | 300 / **1,000,000** | 49 | 300 rpm (burst 50), **no token limit; tokens headers fastlane-only** |

- Remaining-requests bottoms out at 9 and 49, which matches the burst sizes (10 and 50). Resets are 0–8 s.
- The *limit* values don't match the documented per-minute figures: 2.4M is 4× the 600k. Vendor models also send tokens headers, which the docs say are fastlane-only.
- In stream_abort, remaining-tokens didn't move even for a 92-token probe, so the header can't be used to meter usage.

**(c) `cached_tokens=0` on a 473-token prompt**
- The docs (pricing, models, streaming, openai-compatibility, errors-and-limits, llms.txt, changelog) state **no minimum length, block size, TTL or cache key** for the prefix cache.
- `cached_tokens` was 0 on all 468 logged calls, including 10 identical cache-off fastlane repeats and 92 haiku calls of up to 86,703 tokens.
- The docs therefore don't explain the 0, and I can't call it "expected". Either the prefix cache needs an undocumented minimum, or it isn't reporting.
- One extra finding: haiku and deepseek usage includes an undocumented `prompt_tokens_details.cache_write_tokens` field, which was always 0.

---

## Earlier results, for context

| test | result |
|---|---|
| models_check | 19/19 served = documented |
| grounding | EN 10/10 with retrieval, 0/10 without. **Hindi 1/3** with retrieval, 0/3 without. Retrieve-Ms p50 10 ms (max 935) |
| cache | Reply-cache hits 9/10 (0 prompt tokens, TTFT about 330 vs about 430 ms). Stale check INCONCLUSIVE (see §3) |
| compat_edges | All 4 refusals return a clean 400 `unsupported_parameter` naming the field. Tool round trip PASS |
| stream_abort | No usage reaches a client that disconnects (expected per docs). Billed amount not observable via headers |

## Open work you could assign

1. **Rerun the cache stale test**, waiting until a cache-off call returns the new fact before running the cache-on check (about $0.01).
2. **Rerun the deepseek latency test** with `reasoning: {"effort": "none"}` or a larger `max_tokens` (about $0.01).
3. **Find the haiku cap precisely** with a binary search on Moss's estimate, and run a true 70k luna request (about $0.03).
4. **Investigate the Hindi grounding misses.** Inspect `local_query_proxy` for q11–q13 to tell retrieval failures from generation failures (free, from the logs).
5. **Probe the prefix cache** with a long fixed system prompt (2k / 8k tokens) repeated, to see if `cached_tokens` ever goes above 0 (about $0.01).
6. **Write up the documentation discrepancies** (index cap and its error, rate-limit values, token-estimate enforcement, retrieval lag, `cache_write_tokens`) as feedback for Moss.
7. **Housekeeping:** decide whether to delete `eval-inf-grounding`, add `results/inference/` to `.gitignore` or commit it, and commit the code changes (nothing is committed yet).
