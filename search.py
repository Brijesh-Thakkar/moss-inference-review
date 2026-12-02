import asyncio
import os
from moss import MossClient, QueryOptions

client = MossClient(
    os.environ["MOSS_PROJECT_ID"],
    os.environ["MOSS_PROJECT_KEY"],
)

async def main():
    # Load once, then recall context on every step.
    await client.load_index("agent-memory-context")
    results = await client.query(
        "agent-memory-context",
        "configure SSO",
        QueryOptions(top_k=3),
    )
    for doc in results.docs:
        print(doc.score, doc.text)

asyncio.run(main())