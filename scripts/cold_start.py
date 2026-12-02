import asyncio, os, time, statistics
from moss import MossClient, QueryOptions

IDX = "agent-memory-context"

async def main():
    t0 = time.perf_counter()
    client = MossClient(os.environ["MOSS_PROJECT_ID"], os.environ["MOSS_PROJECT_KEY"])
    t1 = time.perf_counter()
    await client.load_index(IDX)
    t2 = time.perf_counter()
    lat = []
    for q in ["configure SSO", "how do I add a teammate", "invite my coworker", "what's the weather"] * 5:
        s = time.perf_counter()
        r = await client.query(IDX, q, QueryOptions(top_k=3))
        lat.append((time.perf_counter() - s) * 1000)
    print(f"client init : {(t1-t0)*1000:.0f} ms")
    print(f"load_index  : {(t2-t1)*1000:.0f} ms")
    print(f"query x20   : p50 {statistics.median(lat):.2f} ms, max {max(lat):.2f} ms")
    print(f"first query : {lat[0]:.2f} ms")

asyncio.run(main())