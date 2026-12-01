"""The race test. Two server processes, one store file. Both
claim the same open task in the same moment. Exactly one may
win.

Usage: python3 run_double_claim.py <db path>
"""

import asyncio
import sys
from contextlib import AsyncExitStack
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from relay_test_lib import call, server_params, show  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def main():
    db = sys.argv[1]
    stack = AsyncExitStack()
    sessions = []
    for _ in range(2):
        read, write = await stack.enter_async_context(
            stdio_client(server_params(db)))
        session = await stack.enter_async_context(
            ClientSession(read, write))
        await session.initialize()
        sessions.append(session)
    first, second = sessions

    posted = await call(first, "task_post", {
        "title": "Race target: refresh the catalog cache",
        "details": "Posted once, claimed by two agents at the "
                   "same time to prove only one claim lands.",
        "author": "coordinator"})
    show("task_post by coordinator (server process 1)", posted)
    task_id = posted["task_id"]

    results = await asyncio.gather(
        call(first, "task_claim",
             {"task_id": task_id, "author": "agent-a"}),
        call(second, "task_claim",
             {"task_id": task_id, "author": "agent-b"}))
    show("task_claim by agent-a (server process 1)", results[0])
    show("task_claim by agent-b (server process 2)", results[1])

    winners = [r for r in results if r.get("claimed")]
    print(f"VERDICT: {len(winners)} winner(s); "
          f"winner is {winners[0]['claimed_by'] if winners else 'none'}")

    show("task_list claimed (read back through process 2)",
         await call(second, "task_list", {"status": "claimed"}))
    await stack.aclose()


if __name__ == "__main__":
    asyncio.run(main())
