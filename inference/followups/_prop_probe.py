"""Subprocess helper for propagation: fresh MossClient -> load_index -> query, plus get_docs.
Prints one JSON line. argv: index doc_id query"""

import asyncio
import json
import sys
import time

from moss import GetDocumentsOptions, QueryOptions

from ..common import moss_client


async def main(index, doc_id, q):
    out = {}
    mc = moss_client()
    t0 = time.perf_counter()
    await mc.load_index(index)
    out["load_ms"] = (time.perf_counter() - t0) * 1000
    t1 = time.perf_counter()
    r = await mc.query(index, q, QueryOptions(top_k=3))
    out["query_ms"] = (time.perf_counter() - t1) * 1000
    hit = next((d for d in r.docs if d.id == doc_id), None)
    out["query_doc_text"] = hit.text if hit else None
    out["query_top_ids"] = [d.id for d in r.docs]
    try:
        docs = await mc.get_docs(index, GetDocumentsOptions(doc_ids=[doc_id]))
        out["stored_doc_text"] = docs[0].text if docs else None
    except Exception as e:
        out["stored_doc_error"] = repr(e)
    print(json.dumps(out))


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:4]))
