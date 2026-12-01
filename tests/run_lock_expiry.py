"""Lock behaviour: a live lock blocks a second owner, and the
same lock frees itself after a short expiry so the second owner
can take it without anyone releasing it.

Usage: python3 run_lock_expiry.py <db path>
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from relay_test_lib import call, server_params, show  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


async def main():
    db = sys.argv[1]
    async with stdio_client(server_params(db)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            show("lock_acquire build-slot by owner-one, "
                 "ttl 0.1 minutes (6 seconds)",
                 await call(session, "lock_acquire", {
                     "name": "build-slot", "owner": "owner-one",
                     "ttl_minutes": 0.1}))
            show("lock_acquire build-slot by owner-two "
                 "(must be blocked)",
                 await call(session, "lock_acquire", {
                     "name": "build-slot", "owner": "owner-two",
                     "ttl_minutes": 5}))
            show("lock_list while owner-one holds it",
                 await call(session, "lock_list", {}))
            print("--- waiting 7 seconds for the lock to expire")
            await asyncio.sleep(7)
            show("lock_acquire build-slot by owner-two "
                 "after expiry (must succeed)",
                 await call(session, "lock_acquire", {
                     "name": "build-slot", "owner": "owner-two",
                     "ttl_minutes": 5}))
            show("lock_list after owner-two takes over",
                 await call(session, "lock_list", {}))


if __name__ == "__main__":
    asyncio.run(main())
