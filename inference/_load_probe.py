"""Subprocess helper for index_scale: time MossClient init + load_index in a fresh process.
Prints one JSON line. Not a test on its own."""

import asyncio
import json
import sys
import time

T_START = time.perf_counter()

from .common import moss_client  # noqa: E402


async def main(name: str):
    t0 = time.perf_counter()
    mc = moss_client()
    t1 = time.perf_counter()
    await mc.load_index(name)
    t2 = time.perf_counter()
    print(json.dumps({"import_ms": (t0 - T_START) * 1000, "client_init_ms": (t1 - t0) * 1000,
                      "load_index_ms": (t2 - t1) * 1000}))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
