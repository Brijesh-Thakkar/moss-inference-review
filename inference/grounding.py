"""Grounding: 10 EN + 3 HI questions over a fictional-FAQ index, retrieval on vs X-Moss-Retrieve: off.

Retrieved facts are not exposed in the response body (api-reference: no documents/
citations field; `moss_tool_steps` only covers MCP/moss_search tool calls). For
tracing, each question also gets a LOCAL MossClient.query top-3 against the same
index, logged as `local_query_proxy` -- a proxy, not what the server retrieved.
"""

import asyncio
import statistics

from moss import QueryOptions

from .common import Run, base_args, call, http_client, main_wrapper, moss_client
from .grounding_data import INDEX, INSTRUCTIONS, QUESTIONS, ensure_index, score


def main():
    ap = base_args(__doc__)
    ap.add_argument("--model", default="moss/fastlane-1")
    args = ap.parse_args()
    run = Run("grounding", args.budget)

    def body():
        mc = moss_client()

        async def setup():
            info = await ensure_index(mc)
            await mc.load_index(INDEX)
            proxies = {}
            for qid, _, q, _ in QUESTIONS:
                r = await mc.query(INDEX, q, QueryOptions(top_k=3))
                proxies[qid] = [{"id": d.id, "score": round(d.score, 4), "text": d.text} for d in r.docs]
            return info, proxies

        info, proxies = asyncio.run(setup())
        run.write({"kind": "index", **info})
        print(f"index {INDEX}: {info}")

        results = {}  # (mode, lang) -> [bool]
        retrieve_ms = []
        body_fields_seen = set()
        with http_client() as hc:
            for qid, lang, q, expected in QUESTIONS:
                for mode in ("retrieval", "retrieve_off"):
                    hdrs = {"X-Moss-Indexes": INDEX, "X-Moss-Cache": "off"}
                    if mode == "retrieve_off":
                        hdrs["X-Moss-Retrieve"] = "off"
                    rec = call(run, endpoint="responses", model=args.model, stream=False, client=hc,
                               body={"instructions": INSTRUCTIONS, "input": q, "max_output_tokens": 120},
                               moss_headers=hdrs,
                               extra={"qid": qid, "lang": lang, "mode": mode, "expected": expected,
                                      "local_query_proxy": proxies[qid],
                                      "retrieved_facts": "not exposed by response body"})
                    ok = rec["status"] == 200 and score(rec["output_text"], expected)
                    run.write({"kind": "score", "qid": qid, "lang": lang, "mode": mode, "correct": ok,
                               "x_moss_request_id": rec["x_moss_request_id"]})
                    results.setdefault((mode, lang), []).append(ok)
                    if rec.get("_body"):
                        body_fields_seen |= set(rec["_body"].keys())
                    if mode == "retrieval" and rec.get("x_moss_retrieve_ms") not in (None, ""):
                        retrieve_ms.append(float(rec["x_moss_retrieve_ms"]))
                    rm = rec.get("x_moss_retrieve_ms")
                    print(f"{qid} {lang} {mode:13} {'OK ' if ok else 'MISS'} retrieve_ms={rm!s:6} "
                          f"top1_proxy={proxies[qid][0]['id'] if proxies[qid] else '-'}  "
                          f"{(rec['output_text'] or rec.get('error') or '')!s:.90}")

        print("\naccuracy (substring match):")
        print(f"{'':14} {'English':>10} {'Hindi':>10}")
        for mode in ("retrieval", "retrieve_off"):
            cells = []
            for lang in ("en", "hi"):
                v = results.get((mode, lang), [])
                cells.append(f"{sum(v)}/{len(v)}")
            print(f"{mode:14} {cells[0]:>10} {cells[1]:>10}")
        if retrieve_ms:
            print(f"X-Moss-Retrieve-Ms (retrieval on): p50={statistics.median(retrieve_ms):.1f} "
                  f"min={min(retrieve_ms):.1f} max={max(retrieve_ms):.1f} n={len(retrieve_ms)}")
        print(f"response body top-level fields seen: {sorted(body_fields_seen)}")
        print("retrieved facts: not exposed in body; local_query_proxy logged per question for tracing")
        run.write({"kind": "result", "accuracy": {f"{m}/{l}": [sum(v), len(v)] for (m, l), v in results.items()},
                   "retrieve_ms": retrieve_ms, "body_fields_seen": sorted(body_fields_seen)})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
