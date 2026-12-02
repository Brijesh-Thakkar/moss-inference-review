# Moss evaluation

Test harness written with Claude Code; test design, runs and review by me.

## 1. What this is

A work-sample evaluation of Moss Inference (OpenAI-compatible LLM API with Moss retrieval), Moss Tasks (browser agent API) and the Moss Portal, run on 2026-12-02 on one free-plan project.
Each finding below links to the log or write-up it comes from; all raw request logs are JSONL under `results/`.

## 2. Results at a glance

| Area | Finding | Evidence |
|---|---|---|
| Inference | A 4th index is refused with `UNAUTHORIZED` and "billing must be updated"; the cause is a 3-index cap on the free plan. | [REPORT.md §1](results/inference/followups/REPORT.md#1-index_limit-confirmed-its-a-3-index-cap) |
| Inference | `index_scale` 75 / 1,000 / 5,000 docs: create and `load_index` times; each index deleted before the next. | [REPORT.md §2](results/inference/followups/REPORT.md#2-index_scale-fixed-and-rerun) |
| Inference | An index update is visible to the SDK when the job completes, and to inference retrieval 5–68 s later. | [REPORT.md §3](results/inference/followups/REPORT.md#3-propagation-retrieval-lags-the-sdk), [§6.1](results/inference/followups/REPORT.md#61-cache_stale_v2-verdict-fresh-the-reply-cache-is-not-stale) |
| Inference | haiku's 64,000-token limit is checked against Moss's token estimate; a request billed at 86,703 input tokens was accepted. | [REPORT.md §4](results/inference/followups/REPORT.md#4-context_limit-on-haiku-and-gpt-6-luna) |
| Inference | Rate-limit headers differ from the documented limits. Latency stats corrected (TTFT sample counts, empty answers). | [REPORT.md §5](results/inference/followups/REPORT.md#5-sanity-checks-no-new-requests) |
| Inference | The reply cache returned the updated fact once retrieval had converged (not stale). | [REPORT.md §6.1](results/inference/followups/REPORT.md#61-cache_stale_v2-verdict-fresh-the-reply-cache-is-not-stale) |
| Inference | deepseek with reasoning off: no empty answers; latency rerun. | [REPORT.md §6.2](results/inference/followups/REPORT.md#62-latency_deepseek_v2-the-empty-answers-are-gone) |
| Inference | Prefix cache: `cached_tokens` 0 on prompts under ~500 tokens; 2,496 (fastlane) and 3,766 (haiku) on a repeated ~3,000-token system prompt. | [REPORT.md §6.3](results/inference/followups/REPORT.md#63-prefix_cache_probe-the-prefix-cache-works-for-long-prompts) |
| Inference | Hindi questions q11 and q13 failed at retrieval. | [REPORT.md §6.4](results/inference/followups/REPORT.md#64-hindi-q11-and-q13-retrieval-failures) |
| SDK | First run 51.5 s (87 MB model download inside `load_index`); later runs `load_index` ~4.6 s per process, query p50 ~2.5 ms. | [cold_start_run1.txt](results/cold_start_run1.txt), [cold_start_run2.txt](results/cold_start_run2.txt), [cold_start_fresh_machine.txt](results/cold_start_fresh_machine.txt), [notes/portal.md](notes/portal.md#onboarding) |
| Tasks | All C (core) and H (hard) cases passed on moss-fast; per-case wall time, cost, steps, screenshots. | [SUMMARY.md §1](results/tasks/SUMMARY.md#1-all-cases) |
| Tasks | Spend by phase; traffic cost is null on every task. | [SUMMARY.md §2](results/tasks/SUMMARY.md#2-spend-by-phase-summed-from-usagecosttotal_usd-traffic-cost-is-still-null-on-every-task-so-totals-exclude-it) |
| Tasks | moss-balanced and moss-advanced cost 10–15× moss-fast on the same cases with the same accuracy. | [SUMMARY.md §3](results/tasks/SUMMARY.md#3-model-comparison-and-variance-phase-e-moss-fast-x3-moss-balanced-x1-moss-advanced-x1) |
| Tasks | 11 invalid requests all rejected with HTTP 400. | [SUMMARY.md §4](results/tasks/SUMMARY.md#4-l4-invalid-input-all-rejected-before-any-task-started) |
| Tasks | When the uploaded script failed, the agent fixed the selector and the script version went from 1 to 2. | [SUMMARY.md §5](results/tasks/SUMMARY.md#5-s2-what-the-agent-did-after-the-script-failed) |
| Tasks | C2 ×10: 10/10 correct. L2b `no_answer` before the time limit: not reproduced in 3 reruns. 21 creates at once: 21 × 202, 0 × 429, all completed. | [SUMMARY.md §6](results/tasks/SUMMARY.md#6-follow-ups-variance-reproducibility-concurrency) |
| Tasks | `budget_exceeded` and `time_limit` not triggered; cancel took 16.9 s; undocumented fields and models. | [SUMMARY.md §7](results/tasks/SUMMARY.md#7-where-the-docs-and-the-behaviour-disagree), [§8](results/tasks/SUMMARY.md#8-limits-of-this-evaluation) |
| Portal | Onboarding, search demo, Tasks pages, Playground, Logs & Traces, Analytics, Usage. | [notes/portal.md](notes/portal.md), [notes/screenshots/](notes/screenshots/README.md) |
| Portal | Portal counts match our logs: 87 retrievals, 5 rejected, 0.9% reply cache, per-model tokens, 83 tasks / $1.23 (82 from our harness). 1,175 vs 1,180 = 5 rejected requests. $1.32 vs $1.69 = Analytics excludes ingest, retrievals, session minutes, text queries. | [portal_reconciliation.md](results/portal_reconciliation.md) |

## 3. Reproduce

Setup (tested with Python 3.14 on Linux):

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # fill in MOSS_PROJECT_ID and MOSS_PROJECT_KEY from the Portal (API keys page)
```

The free plan allows 3 indexes. `inference.grounding` creates `eval-inf-grounding` (15 docs); the onboarding sample index `agent-memory-context` is expected to exist for `search.py` and `scripts/cold_start.py`. Each script stops when its estimated spend exceeds `--budget` (USD). Costs below are the observed cost of our run (inference: our estimate from the docs price table, which is higher than the Portal charge; tasks: `usage.cost.total_usd`). Times are wall-clock for our run.

Inference (`python -m inference.<name>`, logs to `results/inference/`):

| Command | What it does | Cost | Time |
|---|---|---|---|
| `python -m inference.models_check` | `/models` vs documented catalogue | $0 | ~1 s |
| `python -m inference.grounding --budget 1` | creates the grounding index, 26 grounded questions (incl. Hindi) | ~$0.01 | ~15 s (+ index create) |
| `python -m inference.latency --budget 1` | TTFT/total per model and endpoint, with and without retrieval, n=20 | ~$0.03 | ~6 min |
| `python -m inference.cache --budget 1` | reply-cache on/off and index update | ~$0.01 | ~25 s |
| `python -m inference.compat_edges --budget 1` | unsupported parameters and their errors | ~$0.03 | ~10 s |
| `python -m inference.stream_abort --budget 1` | abort a stream, compare rate-limit headers | ~$0.01 | ~10 s |
| `python -m inference.index_scale --sizes 1000 5000 --subdir followups` | create, load, delete indexes of each size | $0 (ingest billed by Moss) | ~1.5 min |
| `python -m inference.followups.index_limit` | 3-index cap probe (creates and deletes 2 tiny indexes) | $0 | ~1 min |
| `python -m inference.followups.propagation --budget 0.1` | time until an index update is visible to retrieval | ~$0.01 | ~1.5 min |
| `python -m inference.followups.context_limit --budget 0.1` | ramp prompt size on haiku, one ~70k request on gpt-6-luna | ~$0.005 | ~30 s |
| `python -m inference.followups.sanity` | re-analysis of existing logs, no requests; appends to `sanity.jsonl` | $0 | <1 s |
| `python -m inference.followups.cache_stale_v2 --budget 0.05` | reply cache after an index update | ~$0.02 | ~2 min |
| `python -m inference.followups.latency_deepseek_v2 --budget 0.05` | deepseek latency with reasoning off | ~$0.002 | ~1.5 min |
| `python -m inference.followups.prefix_cache_probe --clauses 75 --budget 0.05` | repeated ~3,000-token system prompt, `cached_tokens` | ~$0.003 | ~10 s |

SDK:

| Command | What it does | Cost | Time |
|---|---|---|---|
| `python scripts/cold_start.py` | `load_index` + 20 local queries | ~$0 | ~5 s (first run on a new machine 27–52 s, model download) |
| `python search.py` | onboarding snippet, one query | ~$0 | ~5 s |

Tasks (`python -m tasks.run`, logs to `results/tasks/`; `--budget` is a cap on cumulative spend over all runs in `summary.jsonl`):

| Command | What it does | Cost | Time |
|---|---|---|---|
| `python -m tasks.run --case C1,C2,C3,C4,C5,C6,C7,C8 --budget 3` | core cases | ~$0.06 | ~6 min |
| `python -m tasks.run --case L1,L2,L3,L4,L1b,L2b --budget 3` | budget/time limits, cancel, 11 invalid requests | ~$0.04 | ~4 min |
| `python -m tasks.run --case S1,S2 --budget 3` | uploaded script, working and broken | ~$0.013 | ~1 min |
| `python -m tasks.run --case H1,H2,H3,H4,H5,H6,H7,H8 --budget 3` | hard cases | ~$0.06 | ~5 min |
| `python -m tasks.run --case C2,C3,H1,H2,H5 --model moss-balanced --budget 3` (and `--model moss-advanced`) | model comparison | ~$0.37 per model | ~3 min per model |
| `python -m tasks.run --case C2 --repeat 10 --max-cost 0.05 --budget 3` | variance | ~$0.065 | ~6 min |
| `python -m tasks.run --case L2b --repeat 3 --max-cost 0.05 --budget 3` | reproducibility | ~$0.02 | ~2 min |
| `python -m tasks.concurrency --copies 21 --budget 3` | 21 creates at once | ~$0.12 | ~1.5 min |
| `python -m tasks.recheck <case> [run_id]` | re-run a checker on saved task JSON | $0 | <1 s |
| `python -m tasks.make_summary` | regenerate `results/tasks/SUMMARY.md` | $0 | <1 s |
| `python scripts/reconcile_portal.py` | our side of the Portal reconciliation | $0 | <1 s |

Add `--dry-run` to `tasks.run` to print request bodies without sending them. C7 needs `docs/injection.html` served at the GitHub Pages URL in `tasks/suite.yaml`.

## 4. Repo layout

```
inference/            Inference API tests (one module per test); common.py = client, JSONL logging, budget
inference/followups/  follow-up and close-out tests
tasks/                Tasks API runner (run.py), cases (suite.yaml), live ground-truth checkers (checks.py),
                      concurrency.py, recheck.py, make_summary.py
tasks/scripts/        scripts uploaded for S1 (working) and S2 (broken selector)
docs/injection.html   prompt-injection test page (served by GitHub Pages)
scripts/              cold_start.py (SDK timing), reconcile_portal.py
search.py             onboarding snippet from the Portal
results/inference/    inference JSONL logs and .txt summaries; followups/REPORT.md = inference write-up
results/tasks/        summary.jsonl, requests.jsonl, per-case run folders (task JSON, screenshots, files), SUMMARY.md
results/cold_start_*  SDK cold-start timings
results/portal_reconciliation.md   Portal numbers vs our logs
notes/portal.md       Portal notes; notes/screenshots/ = Portal screenshots
requirements.txt      pinned dependencies; .env.example = required variables
```

## 5. Spend by area

From the Portal Usage page (billing period Dec 2, screenshot 18:41 IST):

| Area | Usage | Charge |
|---|---|---|
| Browser tasks: model tokens | moss-fast $0.46, moss-advanced $0.38, moss-balanced $0.37 | $1.21 |
| Browser tasks: cloud browser time | 44 min | $0.03 |
| Monthly ingest | 10.7 MB | $0.32 |
| Inference tokens | 408K in / 78.3K cached / 18.3K out (haiku $0.03, fastlane $0.03, deepseek $0.01, gemini $0.01, luna $0.01) | $0.08 |
| Retrievals | 87 | $0.04 |
| Session minutes | 0.3 min | $0.01 |
| Text queries | 18 | $0.01 |
| Monthly egress | 40 MB | $0.00 |
| Storage | 969.2 KB | $0.00 |
| **Total** | | **$1.69** |

Browser tasks total $1.23 (83 tasks; 82 created by this harness, $1.2261 summed from `usage.cost.total_usd`). Per-row charges are rounded to cents by the Portal.
