"""Restart persistence. Run in seed mode, let the server
process exit completely, then run in check mode. The second run
is a brand new server process and must still see what the first
one wrote.

Usage: python3 run_restart.py seed <db path>
       python3 run_restart.py check <db path>
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from relay_test_lib import call, server_params, show  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def main():
    mode, db = sys.argv[1], sys.argv[2]
    async with stdio_client(server_params(db)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            if mode == "seed":
                show("seed: task_post by seeder",
                     await call(session, "task_post", {
                         "title": "Survives a restart",
                         "details": "Written by a server process "
                                    "that is about to exit.",
                         "author": "seeder"}))
                show("seed: note_post by seeder",
                     await call(session, "note_post", {
                         "topic": "restart",
                         "body": "If you can read this, the "
                                 "store outlived the process.",
                         "author": "seeder"}))
            else:
                show("check: task_list from a new server process",
                     await call(session, "task_list", {}))
                show("check: note_list topic restart",
                     await call(session, "note_list",
                                {"topic": "restart"}))


if __name__ == "__main__":
    asyncio.run(main())
