"""One real call per tool against one server process, plus the
sequential double claim and wrong owner completion answers.

Usage: python3 run_all_tools.py <db path>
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
            tools = await session.list_tools()
            show("tool list", [t.name for t in tools.tools])

            show("presence_beat builder",
                 await call(session, "presence_beat",
                            {"author": "builder"}))
            show("presence_beat reviewer",
                 await call(session, "presence_beat",
                            {"author": "reviewer"}))
            show("presence_list within 15 minutes",
                 await call(session, "presence_list",
                            {"within_minutes": 15}))

            posted = await call(session, "task_post", {
                "title": "Draft the release notes",
                "details": "Cover the claim fix and the new "
                           "README. Two short paragraphs.",
                "author": "builder", "assignee": "reviewer"})
            show("task_post by builder", posted)
            task_id = posted["task_id"]

            show("task_post by reviewer", await call(
                session, "task_post", {
                    "title": "Check the pricing page",
                    "details": "Read every price against the "
                               "pricing sheet and flag mismatches.",
                    "author": "reviewer"}))

            show("task_list open",
                 await call(session, "task_list",
                            {"status": "open"}))

            show("task_claim by reviewer",
                 await call(session, "task_claim",
                            {"task_id": task_id,
                             "author": "reviewer"}))
            show("task_claim same task by builder (must lose)",
                 await call(session, "task_claim",
                            {"task_id": task_id,
                             "author": "builder"}))
            show("task_complete by builder (not the owner)",
                 await call(session, "task_complete", {
                     "task_id": task_id, "author": "builder",
                     "result_note": "Trying to close it early."}))
            show("task_complete by reviewer (the owner)",
                 await call(session, "task_complete", {
                     "task_id": task_id, "author": "reviewer",
                     "result_note": "Release notes drafted and "
                                    "posted for review."}))

            show("task_list done",
                 await call(session, "task_list",
                            {"status": "done"}))
            show("task_list all",
                 await call(session, "task_list", {}))

            show("note_post release by builder",
                 await call(session, "note_post", {
                     "topic": "release",
                     "body": "Build is green on the main branch.",
                     "author": "builder"}))
            show("note_post release by reviewer",
                 await call(session, "note_post", {
                     "topic": "release",
                     "body": "Notes draft is in the shared folder.",
                     "author": "reviewer"}))
            show("note_post ops by builder",
                 await call(session, "note_post", {
                     "topic": "ops",
                     "body": "Disk check moved to the morning run.",
                     "author": "builder"}))
            show("note_list topic release",
                 await call(session, "note_list",
                            {"topic": "release"}))
            show("note_list all topics",
                 await call(session, "note_list", {}))

            show("lock_acquire deploy by builder",
                 await call(session, "lock_acquire", {
                     "name": "deploy", "owner": "builder",
                     "ttl_minutes": 5}))
            show("lock_list with deploy held",
                 await call(session, "lock_list", {}))
            show("lock_release deploy by reviewer (not the owner)",
                 await call(session, "lock_release", {
                     "name": "deploy", "owner": "reviewer"}))
            show("lock_release deploy by builder (the owner)",
                 await call(session, "lock_release", {
                     "name": "deploy", "owner": "builder"}))
            show("lock_list after release",
                 await call(session, "lock_list", {}))

            show("event_log", await call(session, "event_log",
                                         {"limit": 50}))


if __name__ == "__main__":
    asyncio.run(main())
