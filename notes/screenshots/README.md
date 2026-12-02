# Portal screenshots (2026-12-02, IST)

None of these shows an API key, a `moss_` string or a `.env` file. The browser address bar shows the project ID in every image.

| File | What it shows |
|---|---|
| `Screenshot From 2026-12-02 18-37-39.png` | Tasks list: 83 tasks, success rate 99% (81 of 82), median 31 s, spend $1.23; latest rows with status, model, time, cost. |
| `Screenshot From 2026-12-02 18-38-04.png` | Task detail (task_6df6d3cb…): recording at 175% zoom with captions toggle and per-step screenshot list with timestamps. |
| `Screenshot From 2026-12-02 18-38-15.png` | Analytics, Inference tab, last 30 days: 1,175 requests, first token 164 ms, 4.1M tokens, spend $1.32, success 99.9%. |
| `Screenshot From 2026-12-02 18-38-22.png` | Analytics, Retrieval tab: session minutes 0, queries 18, storage 969.2 KB, 2 indexes; chart y-axis labels all "0". |
| `Screenshot From 2026-12-02 18-38-31.png` | Logs & Traces, last 24 hours: 1,180 requests, first token p50 162 ms / p95 517 ms, errors 0.1%, rejected 5, reply cache 0.9%; moss-fast task calls at 18:34. |
| `Screenshot From 2026-12-02 18-38-42.png` | Usage page top: usage trends chart (one axis for MB, minutes, queries, tokens); storage, ingest 10.7 MB $0.32, egress 40 MB. |
| `Screenshot From 2026-12-02 18-40-48.png` | Logs & Traces, request-ID search for ff186ad9…, route "Any": haiku, 86,703 tokens in / 4 out. |
| `Screenshot From 2026-12-02 18-41-11.png` | Same search with route filter "Moss": same row. |
| `Screenshot From 2026-12-02 18-41-21.png` | Same search with route filter "BYOK": same row (search ignores the route filter). |
| `Screenshot From 2026-12-02 18-41-37.png` | Logs & Traces, Index events: "Docs added +1" on eval-inf-grounding, Init/Confirmed/Created/Deleted for eval-inf-scale-5000; relative times only. |
| `Screenshot From 2026-12-02 18-41-53.png` | Usage resource table: per-model inference tokens, retrievals 87 $0.04, browser tasks 83 $1.23 (per-model model tokens, cloud browser 44 min), total $1.69. |
| `Screenshot From 2026-12-02 18-42-03.png` | Usage detail charts: ingest 10.7 MB, egress 40.0 MB, session minutes 0.262, text queries 18, inference tokens 4.1M. |
| `Screenshot From 2026-12-02 18-43-09.png` | Playground, Fastlane 1 + agent-memory-context: "hellooo" used 414 input tokens; retrieval 6 ms, first token 384 ms. |
| `Screenshot From 2026-12-02 18-44-38.png` | Logs & Traces with route "BYOK" and no search: 0 requests. |
| `Screenshot From 2026-12-02 18-45-07.png` | Playground, Fastlane 1 + eval-inf-grounding: billing extension answered 4419; retrieval 17 ms, first token 399 ms, total 510 ms. |
| `Screenshot From 2026-12-02 18-45-30.png` | Usage, browser tasks section zoomed: model tokens per tier, cloud browser time, total $1.69. |
