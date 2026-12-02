# Moss Inference: follow-up report (2026-12-02)

All 5 follow-up items and the 3-item close-out (section 6) are done. Follow-up spend was **$0.0119** (cap $0.10); close-out spend was **$0.0263** (cap $0.05).
Raw logs are in `results/inference/followups/*.jsonl`. The project is back to its original state: 2 indexes, with f02 = 4419.

## Headline findings

1. **The index cap error message is misleading.** A 4th index is refused with `UNAUTHORIZED` and a "billing must be updated" message, even though billing is fine. The real cause is a 3-index cap.
2. **Index updates reach inference retrieval later than the SDK.** The SDK sees an update as soon as the job completes. Inference retrieval saw it 5–48 s later in the propagation test, and 57–68 s after the update started in the close-out. The reply cache was **not stale** once retrieval had converged (section 6).
3. **Haiku's 64k limit is checked against Moss's own token estimate, not billed tokens.** A call billed at 86,703 input tokens was accepted. A refusal at "about 68,281" tokens was for a prompt that would bill at about 100k.
4. **The first deepseek latency numbers were invalid.** All 48 `max_tokens` went to reasoning, so most answers were empty. The stats bug that hid this is fixed, and the rerun with reasoning off is in section 6.
5. **The rate-limit headers disagree with the docs** for both fastlane and vendor models.
6. **The prefix cache works, but only for longer prompts.** `cached_tokens` was 0 on every one of the 468 earlier calls, all with prompts under 500 tokens or without repeats. With a repeated 3,000-token system prompt it reports 2,496 cached tokens on fastlane and 3,766 on haiku. The minimum length is undocumented (section 6).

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
- Corrected TTFT p50 / p95 (ms), with the deepseek rows from the section 6 rerun:

  | model | p50 | p95 |
  |---|---|---|
  | fastlane | 374 | 498–1280 |
  | haiku | 627–656 | about 1430 |
  | gemini flash-lite | 743–768 | about 1700 |
  | deepseek (reasoning off, max 300 tokens) | 520–561 | 1464–1560 |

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
- The docs therefore don't explain the 0. The close-out probe (section 6) shows the cache does report once the prompt is long enough, so the 0 on short prompts is consistent with an undocumented minimum between roughly 500 and 3,000 tokens.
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

## 6. Close-out (3 items plus a free log check)

### 6.1 cache_stale_v2: verdict FRESH, the reply cache is not stale

| step | result |
|---|---|
| prime, cache on | call 1 miss (473 input tokens), call 2 **reply-cache hit** (0 input tokens), both answer 4419 |
| update 4419 → 5523 | job complete at 7.5 s |
| cache-off poll every 5 s | 12 polls answered 4419; the 13th answered **5523**, at **68.0 s** after the update started |
| cache-on, asked only after cache-off converged | **5523**, `reply_cache_hit` = False (a real model call, not the cached 4419) |
| cache-off control | 5523 |
| restore 5523 → 4419 | job complete at 6.9 s, cache-off converged at 57.4 s, cache-on then answered 4419 (not a hit) |

- Verdict **FRESH**: the 4419 reply that was cached before the update was not served afterwards. Either an index update invalidates reply-cache entries, or the entry is keyed on the retrieved facts. This test can't tell which.
- The earlier INCONCLUSIVE verdict is explained: the cache-off control ran about 60 s too early.
- The convergence times (68 s and 57 s) are slower than the propagation test (13.9 s and 55.6 s), so inference-side lag varies between runs: expect anything up to about a minute.
- Final state verified through `get_docs`: f02 = 4419.

### 6.2 latency_deepseek_v2: the empty answers are gone

The lowest effort accepted was **`none`** on both endpoints (HTTP 200, 0 reasoning tokens). Settings: max tokens 300, 2 warm-up rounds, 20 measured, round-robin, cache off.

| config | n | TTFT p50 / p95 (ms) | total p50 / p95 (ms) | empty | median output tokens |
|---|---|---|---|---|---|
| responses, stream | 20 | 520 / 1464 | 801 / 1785 | 0 | 34.5 |
| responses, non-stream | 20 | - | 912 / 1726 | 0 | 32 |
| chat, stream | 20 | 561 / 1560 | 815 / 1834 | 0 | 31 |
| chat, non-stream | 20 | - | 979 / 1894 | 0 | 32 |

- Compared with the earlier run, empty answers went from 72 of 80 to 0 of 80, and TTFT is now defined for every stream (ttft_n = 20).
- deepseek TTFT p50 (520–561 ms) sits between fastlane (374 ms) and haiku (627–656 ms). Its p95 is about 1.5 s, similar to the other vendors.

### 6.3 prefix_cache_probe: the prefix cache works for long prompts

Fixed system prompt, 5 different short questions, `X-Moss-Cache: off`, no indexes. The first run was about 6–7.5k tokens because my size estimate was off, so I reran at the requested ~3k.

| prompt | model | call 1 input / cached | calls 2–5 input / cached |
|---|---|---|---|
| ~3k | fastlane-1 | 3,074 / 0 | about 3,077 / **2,496** |
| ~3k | haiku-5.5 | 3,781 / 0 | about 3,784 / **3,766** |
| ~6–7.5k | fastlane-1 | 6,083 / 0 | about 6,085 / **5,824** |
| ~6–7.5k | haiku-5.5 | 7,502 / 0 | about 7,505 / **7,487** |

- Call 1 always writes the cache (cached 0). Every later call hits it, and the cached count is identical across calls 2–5.
- Haiku caches all but about 19 tokens (the varying question). fastlane leaves more uncached (582 tokens at 3k, 263 at 6k), and its cached counts are multiples of 64, so it probably caches in 64-token blocks.
- Together with the earlier zeros on prompts up to 499 tokens, the minimum length for caching lies between about 500 and 3,000 tokens. It's undocumented.
- Latency effect is small at these sizes: fastlane total time is about 450–600 ms on cache hits versus 814 ms on call 1.

### 6.4 Hindi q11 and q13: retrieval failures

The local top-3 is a proxy, because the server's retrieved facts aren't exposed.

| question | needed fact | local top-3 (score) | answer |
|---|---|---|---|
| q11 (QW-T812 battery hours) | f10 "battery lasts 13 hours" | f03 (0.137), f04 (0.081), f15 (0.029) | "I do not know." |
| q13 (repair center days) | f13 "repairs in 9 business days" | f12, f14, f02, all **0.0** | "I do not know." |

- The right fact was **not retrievable** in either case. For q13 every score is 0.0, so the Hindi words found no match against the English facts. q11 matched only through the Latin token "QW-T812", which pulled up the other QW-T812 facts but not the battery one.
- This is a retrieval failure, not a generation failure. The model correctly said "I do not know" when the fact wasn't in the prompt.
- q12 worked because "Brightkeel Rewards" is Latin text that matches the English fact (scores 0.53 and 0.52).
- The default embedding model (`moss-minilm`) appears to have little cross-lingual ability. Hindi only works here when the question contains Latin-script keywords. I didn't test `moss-mediumlm`.

## Open work you could assign

Done in the close-out: stale cache rerun, deepseek rerun, prefix cache probe, Hindi retrieval check. Still open:

1. **Find the haiku cap precisely** with a binary search on Moss's estimate, and run a true 70k luna request (about $0.03).
2. **Find the prefix-cache minimum** by probing 500 / 1,000 / 2,000 token prompts (about $0.01).
3. **Retest Hindi grounding with `moss-mediumlm`**, or with Hindi facts in the index, to see whether cross-lingual retrieval is a model limit (needs a fresh index, which stays within the 3-index cap).
4. **Write up the documentation discrepancies** (index cap and its error, rate-limit values, token-estimate enforcement, retrieval lag, `cache_write_tokens`, undocumented cache minimum) as feedback for Moss.
5. **Housekeeping:** decide whether to delete `eval-inf-grounding` and whether to keep `results/inference/` in git.
