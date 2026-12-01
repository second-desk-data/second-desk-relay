# Test evidence

Every run below was made against the real server, started as a
subprocess and spoken to over stdio with the official MCP client
(the scripts in tests/). Nothing is stubbed and nothing here is
retyped: the JSON blocks are the exact answers the server gave.
Each run used a fresh, empty store file, so ids start at 1.
Timestamps are UTC, exactly as the server recorded them.

Runs were made on Python 3.12.3 with mcp 1.x (mcp>=1.2,<2).

## 1. The race: two server processes claim the same task

tests/run_double_claim.py starts two separate server processes
pointed at one store file. The first posts a task, then both
processes claim it in the same moment through asyncio.gather.
Exactly one claim may land.

```
--- task_post by coordinator (server process 1)
{
  "assignee": null,
  "created_at": "2026-12-01T05:27:42Z",
  "created_by": "coordinator",
  "status": "open",
  "task_id": 1,
  "title": "Race target: refresh the catalog cache"
}
--- task_claim by agent-a (server process 1)
{
  "claimed": true,
  "claimed_at": "2026-12-01T05:27:42Z",
  "claimed_by": "agent-a",
  "task_id": 1
}
--- task_claim by agent-b (server process 2)
{
  "claimed": false,
  "claimed_at": "2026-12-01T05:27:42Z",
  "claimed_by": "agent-a",
  "detail": "Task 1 is already claimed by agent-a.",
  "reason": "already_claimed",
  "task_id": 1
}
VERDICT: 1 winner(s); winner is agent-a
--- task_list claimed (read back through process 2)
{
  "count": 1,
  "status_filter": "claimed",
  "tasks": [
    {
      "assignee": null,
      "claimed_at": "2026-12-01T05:27:42Z",
      "claimed_by": "agent-a",
      "completed_at": null,
      "created_at": "2026-12-01T05:27:42Z",
      "created_by": "coordinator",
      "details": "Posted once, claimed by two agents at the same time to prove only one claim lands.",
      "result_note": null,
      "status": "claimed",
      "task_id": 1,
      "title": "Race target: refresh the catalog cache"
    }
  ]
}
```

Result: one winner (agent-a). The loser was told the task is
already claimed, and by whom. Read back through the second
process, the board shows the task claimed by agent-a.

## 2. A lock blocks a second owner, then frees itself

tests/run_lock_expiry.py takes a lock with a 6 second life
(ttl 0.1 minutes), tries the same lock as a second owner, waits
7 seconds, and tries again. Nobody releases anything.

```
--- lock_acquire build-slot by owner-one, ttl 0.1 minutes (6 seconds)
{
  "acquired": true,
  "acquired_at": "2026-12-01T05:27:44Z",
  "expires_at": "2026-12-01T05:27:50Z",
  "name": "build-slot",
  "owner": "owner-one",
  "renewed": false,
  "ttl_minutes": 0.1
}
--- lock_acquire build-slot by owner-two (must be blocked)
{
  "acquired": false,
  "detail": "Lock build-slot is held by owner-one until 2026-12-01T05:27:50Z.",
  "frees_at": "2026-12-01T05:27:50Z",
  "held_by": "owner-one",
  "name": "build-slot"
}
--- lock_list while owner-one holds it
{
  "count": 1,
  "locks": [
    {
      "acquired_at": "2026-12-01T05:27:44Z",
      "expires_at": "2026-12-01T05:27:50Z",
      "name": "build-slot",
      "owner": "owner-one"
    }
  ]
}
--- waiting 7 seconds for the lock to expire
--- lock_acquire build-slot by owner-two after expiry (must succeed)
{
  "acquired": true,
  "acquired_at": "2026-12-01T05:27:51Z",
  "expires_at": "2026-12-01T05:32:51Z",
  "name": "build-slot",
  "owner": "owner-two",
  "renewed": false,
  "ttl_minutes": 5.0
}
--- lock_list after owner-two takes over
{
  "count": 1,
  "locks": [
    {
      "acquired_at": "2026-12-01T05:27:51Z",
      "expires_at": "2026-12-01T05:32:51Z",
      "name": "build-slot",
      "owner": "owner-two"
    }
  ]
}
```

Result: the second owner was blocked with the holder name and
the free time, and took the lock once it had expired.

## 3. Tasks and notes survive a full restart

tests/run_restart.py runs in two separate invocations. The seed
run starts a server process, writes one task and one note, and
the process exits. The check run starts a brand new server
process against the same store file and reads both back.

Seed run output:

```
--- seed: task_post by seeder
{
  "assignee": null,
  "created_at": "2026-12-01T05:27:53Z",
  "created_by": "seeder",
  "status": "open",
  "task_id": 1,
  "title": "Survives a restart"
}
--- seed: note_post by seeder
{
  "author": "seeder",
  "created_at": "2026-12-01T05:27:53Z",
  "note_id": 1,
  "topic": "restart"
}
```

Check run output, from the new process:

```
--- check: task_list from a new server process
{
  "count": 1,
  "status_filter": null,
  "tasks": [
    {
      "assignee": null,
      "claimed_at": null,
      "claimed_by": null,
      "completed_at": null,
      "created_at": "2026-12-01T05:27:53Z",
      "created_by": "seeder",
      "details": "Written by a server process that is about to exit.",
      "result_note": null,
      "status": "open",
      "task_id": 1,
      "title": "Survives a restart"
    }
  ]
}
--- check: note_list topic restart
{
  "count": 1,
  "notes": [
    {
      "author": "seeder",
      "body": "If you can read this, the store outlived the process.",
      "created_at": "2026-12-01T05:27:53Z",
      "note_id": 1,
      "topic": "restart"
    }
  ],
  "topic_filter": "restart"
}
```

Result: both the task and the note are still there, unchanged.

## 4. Every tool, one real call each

tests/run_all_tools.py drives one server process through the
whole surface: the tool list, presence for two labels, two
tasks, a claim, a second claim on the same task (answered
already_claimed, naming the owner), a completion attempt by
the wrong label (answered claimed_by_other), completion by the
owner, three notes across two topics, a lock taken, listed,
release attempted by the wrong label (answered held_by_other),
released by the owner, and the event log, which recorded 9
events for the run.

```
--- tool list
[
  "task_post",
  "task_list",
  "task_claim",
  "task_complete",
  "note_post",
  "note_list",
  "lock_acquire",
  "lock_release",
  "lock_list",
  "presence_beat",
  "presence_list",
  "event_log"
]
--- presence_beat builder
{
  "author": "builder",
  "last_seen": "2026-12-01T05:27:40Z"
}
--- presence_beat reviewer
{
  "author": "reviewer",
  "last_seen": "2026-12-01T05:27:40Z"
}
--- presence_list within 15 minutes
{
  "active": [
    {
      "author": "reviewer",
      "last_seen": "2026-12-01T05:27:40Z",
      "seconds_ago": 0.0
    },
    {
      "author": "builder",
      "last_seen": "2026-12-01T05:27:40Z",
      "seconds_ago": 0.0
    }
  ],
  "count": 2,
  "within_minutes": 15.0
}
--- task_post by builder
{
  "assignee": "reviewer",
  "created_at": "2026-12-01T05:27:40Z",
  "created_by": "builder",
  "status": "open",
  "task_id": 1,
  "title": "Draft the release notes"
}
--- task_post by reviewer
{
  "assignee": null,
  "created_at": "2026-12-01T05:27:40Z",
  "created_by": "reviewer",
  "status": "open",
  "task_id": 2,
  "title": "Check the pricing page"
}
--- task_list open
{
  "count": 2,
  "status_filter": "open",
  "tasks": [
    {
      "assignee": null,
      "claimed_at": null,
      "claimed_by": null,
      "completed_at": null,
      "created_at": "2026-12-01T05:27:40Z",
      "created_by": "reviewer",
      "details": "Read every price against the pricing sheet and flag mismatches.",
      "result_note": null,
      "status": "open",
      "task_id": 2,
      "title": "Check the pricing page"
    },
    {
      "assignee": "reviewer",
      "claimed_at": null,
      "claimed_by": null,
      "completed_at": null,
      "created_at": "2026-12-01T05:27:40Z",
      "created_by": "builder",
      "details": "Cover the claim fix and the new README. Two short paragraphs.",
      "result_note": null,
      "status": "open",
      "task_id": 1,
      "title": "Draft the release notes"
    }
  ]
}
--- task_claim by reviewer
{
  "claimed": true,
  "claimed_at": "2026-12-01T05:27:40Z",
  "claimed_by": "reviewer",
  "task_id": 1
}
--- task_claim same task by builder (must lose)
{
  "claimed": false,
  "claimed_at": "2026-12-01T05:27:40Z",
  "claimed_by": "reviewer",
  "detail": "Task 1 is already claimed by reviewer.",
  "reason": "already_claimed",
  "task_id": 1
}
--- task_complete by builder (not the owner)
{
  "claimed_by": "reviewer",
  "completed": false,
  "detail": "Task 1 is claimed by reviewer. Only the claim owner can complete it.",
  "reason": "claimed_by_other",
  "task_id": 1
}
--- task_complete by reviewer (the owner)
{
  "completed": true,
  "completed_at": "2026-12-01T05:27:40Z",
  "completed_by": "reviewer",
  "result_note": "Release notes drafted and posted for review.",
  "task_id": 1
}
--- task_list done
{
  "count": 1,
  "status_filter": "done",
  "tasks": [
    {
      "assignee": "reviewer",
      "claimed_at": "2026-12-01T05:27:40Z",
      "claimed_by": "reviewer",
      "completed_at": "2026-12-01T05:27:40Z",
      "created_at": "2026-12-01T05:27:40Z",
      "created_by": "builder",
      "details": "Cover the claim fix and the new README. Two short paragraphs.",
      "result_note": "Release notes drafted and posted for review.",
      "status": "done",
      "task_id": 1,
      "title": "Draft the release notes"
    }
  ]
}
--- task_list all
{
  "count": 2,
  "status_filter": null,
  "tasks": [
    {
      "assignee": null,
      "claimed_at": null,
      "claimed_by": null,
      "completed_at": null,
      "created_at": "2026-12-01T05:27:40Z",
      "created_by": "reviewer",
      "details": "Read every price against the pricing sheet and flag mismatches.",
      "result_note": null,
      "status": "open",
      "task_id": 2,
      "title": "Check the pricing page"
    },
    {
      "assignee": "reviewer",
      "claimed_at": "2026-12-01T05:27:40Z",
      "claimed_by": "reviewer",
      "completed_at": "2026-12-01T05:27:40Z",
      "created_at": "2026-12-01T05:27:40Z",
      "created_by": "builder",
      "details": "Cover the claim fix and the new README. Two short paragraphs.",
      "result_note": "Release notes drafted and posted for review.",
      "status": "done",
      "task_id": 1,
      "title": "Draft the release notes"
    }
  ]
}
--- note_post release by builder
{
  "author": "builder",
  "created_at": "2026-12-01T05:27:40Z",
  "note_id": 1,
  "topic": "release"
}
--- note_post release by reviewer
{
  "author": "reviewer",
  "created_at": "2026-12-01T05:27:40Z",
  "note_id": 2,
  "topic": "release"
}
--- note_post ops by builder
{
  "author": "builder",
  "created_at": "2026-12-01T05:27:40Z",
  "note_id": 3,
  "topic": "ops"
}
--- note_list topic release
{
  "count": 2,
  "notes": [
    {
      "author": "reviewer",
      "body": "Notes draft is in the shared folder.",
      "created_at": "2026-12-01T05:27:40Z",
      "note_id": 2,
      "topic": "release"
    },
    {
      "author": "builder",
      "body": "Build is green on the main branch.",
      "created_at": "2026-12-01T05:27:40Z",
      "note_id": 1,
      "topic": "release"
    }
  ],
  "topic_filter": "release"
}
--- note_list all topics
{
  "count": 3,
  "notes": [
    {
      "author": "builder",
      "body": "Disk check moved to the morning run.",
      "created_at": "2026-12-01T05:27:40Z",
      "note_id": 3,
      "topic": "ops"
    },
    {
      "author": "reviewer",
      "body": "Notes draft is in the shared folder.",
      "created_at": "2026-12-01T05:27:40Z",
      "note_id": 2,
      "topic": "release"
    },
    {
      "author": "builder",
      "body": "Build is green on the main branch.",
      "created_at": "2026-12-01T05:27:40Z",
      "note_id": 1,
      "topic": "release"
    }
  ],
  "topic_filter": null
}
--- lock_acquire deploy by builder
{
  "acquired": true,
  "acquired_at": "2026-12-01T05:27:40Z",
  "expires_at": "2026-12-01T05:32:40Z",
  "name": "deploy",
  "owner": "builder",
  "renewed": false,
  "ttl_minutes": 5.0
}
--- lock_list with deploy held
{
  "count": 1,
  "locks": [
    {
      "acquired_at": "2026-12-01T05:27:40Z",
      "expires_at": "2026-12-01T05:32:40Z",
      "name": "deploy",
      "owner": "builder"
    }
  ]
}
--- lock_release deploy by reviewer (not the owner)
{
  "detail": "Lock deploy is held by builder. Only the owner can release it.",
  "held_by": "builder",
  "name": "deploy",
  "reason": "held_by_other",
  "released": false
}
--- lock_release deploy by builder (the owner)
{
  "name": "deploy",
  "owner": "builder",
  "released": true
}
--- lock_list after release
{
  "count": 0,
  "locks": []
}
--- event_log
{
  "count": 9,
  "events": [
    {
      "actor": "builder",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 9,
      "kind": "lock_released",
      "summary": "Lock deploy released by builder"
    },
    {
      "actor": "builder",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 8,
      "kind": "lock_acquired",
      "summary": "Lock deploy acquired by builder until 2026-12-01T05:32:40Z"
    },
    {
      "actor": "builder",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 7,
      "kind": "note_posted",
      "summary": "Note 3 posted on topic ops"
    },
    {
      "actor": "reviewer",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 6,
      "kind": "note_posted",
      "summary": "Note 2 posted on topic release"
    },
    {
      "actor": "builder",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 5,
      "kind": "note_posted",
      "summary": "Note 1 posted on topic release"
    },
    {
      "actor": "reviewer",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 4,
      "kind": "task_completed",
      "summary": "Task 1 completed by reviewer"
    },
    {
      "actor": "reviewer",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 3,
      "kind": "task_claimed",
      "summary": "Task 1 claimed by reviewer"
    },
    {
      "actor": "reviewer",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 2,
      "kind": "task_posted",
      "summary": "Task 2 posted: Check the pricing page"
    },
    {
      "actor": "builder",
      "created_at": "2026-12-01T05:27:40Z",
      "event_id": 1,
      "kind": "task_posted",
      "summary": "Task 1 posted: Draft the release notes"
    }
  ]
}
```
