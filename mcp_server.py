#!/usr/bin/env python3
"""
Second Desk Relay: an MCP server (Model Context Protocol). I
built it because I run several AI agents and sessions on one
machine, and I needed them to coordinate through one shared
local store instead of stepping on each other.

What it holds, in one SQLite file on the local disk:

    tasks    a shared task board. Anyone can post a task. A claim
             is atomic, so two agents reaching for the same task
             at the same moment cannot both get it: one wins and
             the other is told who holds it.
    notes    shared notes by topic, so one agent can leave what
             it learned where the next agent will find it.
    locks    named locks with an owner and an expiry, so agents
             take turns around one file, one device or one job.
             Expired locks free themselves on the next check.
    presence a heartbeat per agent label, so the group can see
             who is active right now.
    events   an append only history of everything above, so any
             agent can read back what happened while it was away.

The store path comes from the RELAY_DB environment variable and
defaults to ./relay.db beside where the server is started. Every
server process pointed at the same file shares the same board.
Writes run inside BEGIN IMMEDIATE transactions with a 30 second
busy timeout and the database runs in WAL mode, so concurrent
processes stay safe and readers are not blocked by a writer.

Every write records the author label the caller passes and a UTC
timestamp. Labels are plain text the callers choose for
themselves, like "builder" or "reviewer". The server trusts the
labels it is given; it is a coordination tool for one machine,
not an identity system.

Requirements: the official Python MCP SDK:

    pip install -r requirements.txt        # pins mcp>=1.2,<2

Run:
    python3 mcp_server.py                          # stdio (default)
    python3 mcp_server.py --transport streamable-http --port 8797
"""

import argparse
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

from mcp.server.fastmcp import FastMCP

DB_PATH = os.environ.get("RELAY_DB", "./relay.db")
BUSY_TIMEOUT_MS = 30000

mcp = FastMCP(
    "Second Desk Relay",
    instructions=(
        "Shared coordination for AI agents working on one "
        "machine: a task board with atomic claims, shared notes "
        "by topic, named locks with expiry, presence heartbeats "
        "and an event history, all in one local SQLite store. "
        "Pass a short author label with every write so the group "
        "can see who did what."),
)


# ---------------------------------------------------------------------------
# Time helpers. Every row stores an ISO 8601 UTC string for humans
# and an epoch float for comparisons.
# ---------------------------------------------------------------------------


def _now():
    dt = datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.timestamp()


# ---------------------------------------------------------------------------
# Store. One connection per operation, short lived. Writes run in
# BEGIN IMMEDIATE transactions so a claim or a lock grab is atomic
# across processes.
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    details      TEXT NOT NULL DEFAULT '',
    assignee     TEXT,
    status       TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open', 'claimed', 'done')),
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    claimed_by   TEXT,
    claimed_at   TEXT,
    result_note  TEXT,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    topic      TEXT NOT NULL,
    body       TEXT NOT NULL,
    author     TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS locks (
    name          TEXT PRIMARY KEY,
    owner         TEXT NOT NULL,
    acquired_at   TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    expires_epoch REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS presence (
    author          TEXT PRIMARY KEY,
    last_seen       TEXT NOT NULL,
    last_seen_epoch REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    actor      TEXT NOT NULL,
    summary    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=BUSY_TIMEOUT_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _init_db():
    conn = _connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def _write_txn():
    """A write transaction. BEGIN IMMEDIATE takes the write lock
    up front, so two processes cannot interleave a read, decide,
    write sequence. The busy timeout makes the loser wait its
    turn instead of erroring."""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _read(sql, params=()):
    conn = _connect()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _log_event(conn, kind, actor, summary):
    iso, _ = _now()
    conn.execute(
        "INSERT INTO events (kind, actor, summary, created_at) "
        "VALUES (?, ?, ?, ?)", (kind, actor, summary, iso))


def _prune_expired_locks(conn):
    _, epoch = _now()
    conn.execute("DELETE FROM locks WHERE expires_epoch <= ?", (epoch,))


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _need_text(value, field):
    text = (value or "").strip()
    if not text:
        return None, {"error": f"missing_{field}",
                      "detail": f"{field} is required and must "
                                f"not be empty."}
    return text, None


def _clamp_limit(limit, ceiling=200):
    return min(max(int(limit), 1), ceiling)


# ---------------------------------------------------------------------------
# Task implementations (plain functions; the MCP tools wrap these)
# ---------------------------------------------------------------------------


def task_post_impl(title, details, author, assignee=None):
    title, err = _need_text(title, "title")
    if err:
        return err
    author, err = _need_text(author, "author")
    if err:
        return err
    details = details or ""
    assignee = (assignee or "").strip() or None
    iso, _ = _now()
    with _write_txn() as conn:
        cur = conn.execute(
            "INSERT INTO tasks (title, details, assignee, status, "
            "created_by, created_at) VALUES (?, ?, ?, 'open', ?, ?)",
            (title, details, assignee, author, iso))
        task_id = cur.lastrowid
        _log_event(conn, "task_posted", author,
                   f"Task {task_id} posted: {title}")
    return {"task_id": task_id, "title": title, "status": "open",
            "assignee": assignee, "created_by": author,
            "created_at": iso}


def _task_row(row):
    return {"task_id": row["id"], "title": row["title"],
            "details": row["details"], "assignee": row["assignee"],
            "status": row["status"], "created_by": row["created_by"],
            "created_at": row["created_at"],
            "claimed_by": row["claimed_by"],
            "claimed_at": row["claimed_at"],
            "result_note": row["result_note"],
            "completed_at": row["completed_at"]}


def task_list_impl(status=None, limit=50):
    if status is not None:
        status = str(status).strip().lower()
        if status not in ("open", "claimed", "done"):
            return {"error": "bad_status",
                    "detail": "status must be one of open, "
                              "claimed, done, or omitted for all."}
    limit = _clamp_limit(limit)
    if status:
        rows = _read(
            "SELECT * FROM tasks WHERE status = ? "
            "ORDER BY id DESC LIMIT ?", (status, limit))
    else:
        rows = _read(
            "SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))
    tasks = [_task_row(r) for r in rows]
    return {"count": len(tasks), "status_filter": status,
            "tasks": tasks}


def task_claim_impl(task_id, author):
    author, err = _need_text(author, "author")
    if err:
        return err
    iso, _ = _now()
    with _write_txn() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'claimed', claimed_by = ?, "
            "claimed_at = ? WHERE id = ? AND status = 'open'",
            (author, iso, int(task_id)))
        if cur.rowcount == 1:
            _log_event(conn, "task_claimed", author,
                       f"Task {task_id} claimed by {author}")
            return {"claimed": True, "task_id": int(task_id),
                    "claimed_by": author, "claimed_at": iso}
        row = conn.execute("SELECT * FROM tasks WHERE id = ?",
                           (int(task_id),)).fetchone()
    if row is None:
        return {"claimed": False, "task_id": int(task_id),
                "reason": "not_found",
                "detail": f"No task with id {task_id}."}
    if row["status"] == "claimed":
        return {"claimed": False, "task_id": int(task_id),
                "reason": "already_claimed",
                "claimed_by": row["claimed_by"],
                "claimed_at": row["claimed_at"],
                "detail": f"Task {task_id} is already claimed by "
                          f"{row['claimed_by']}."}
    return {"claimed": False, "task_id": int(task_id),
            "reason": "already_done",
            "claimed_by": row["claimed_by"],
            "completed_at": row["completed_at"],
            "detail": f"Task {task_id} is already done."}


def task_complete_impl(task_id, author, result_note):
    author, err = _need_text(author, "author")
    if err:
        return err
    result_note = result_note or ""
    iso, _ = _now()
    with _write_txn() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'done', result_note = ?, "
            "completed_at = ? WHERE id = ? AND status = 'claimed' "
            "AND claimed_by = ?",
            (result_note, iso, int(task_id), author))
        if cur.rowcount == 1:
            _log_event(conn, "task_completed", author,
                       f"Task {task_id} completed by {author}")
            return {"completed": True, "task_id": int(task_id),
                    "completed_by": author, "completed_at": iso,
                    "result_note": result_note}
        row = conn.execute("SELECT * FROM tasks WHERE id = ?",
                           (int(task_id),)).fetchone()
    if row is None:
        return {"completed": False, "task_id": int(task_id),
                "reason": "not_found",
                "detail": f"No task with id {task_id}."}
    if row["status"] == "open":
        return {"completed": False, "task_id": int(task_id),
                "reason": "not_claimed",
                "detail": f"Task {task_id} is still open. Claim "
                          f"it before completing it."}
    if row["status"] == "done":
        return {"completed": False, "task_id": int(task_id),
                "reason": "already_done",
                "completed_at": row["completed_at"],
                "detail": f"Task {task_id} is already done."}
    return {"completed": False, "task_id": int(task_id),
            "reason": "claimed_by_other",
            "claimed_by": row["claimed_by"],
            "detail": f"Task {task_id} is claimed by "
                      f"{row['claimed_by']}. Only the claim owner "
                      f"can complete it."}


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


def note_post_impl(topic, body, author):
    topic, err = _need_text(topic, "topic")
    if err:
        return err
    body, err = _need_text(body, "body")
    if err:
        return err
    author, err = _need_text(author, "author")
    if err:
        return err
    iso, _ = _now()
    with _write_txn() as conn:
        cur = conn.execute(
            "INSERT INTO notes (topic, body, author, created_at) "
            "VALUES (?, ?, ?, ?)", (topic, body, author, iso))
        note_id = cur.lastrowid
        _log_event(conn, "note_posted", author,
                   f"Note {note_id} posted on topic {topic}")
    return {"note_id": note_id, "topic": topic, "author": author,
            "created_at": iso}


def note_list_impl(topic=None, limit=50):
    limit = _clamp_limit(limit)
    if topic:
        rows = _read(
            "SELECT * FROM notes WHERE topic = ? "
            "ORDER BY id DESC LIMIT ?", (topic, limit))
    else:
        rows = _read(
            "SELECT * FROM notes ORDER BY id DESC LIMIT ?", (limit,))
    notes = [{"note_id": r["id"], "topic": r["topic"],
              "body": r["body"], "author": r["author"],
              "created_at": r["created_at"]} for r in rows]
    return {"count": len(notes), "topic_filter": topic or None,
            "notes": notes}


# ---------------------------------------------------------------------------
# Locks
# ---------------------------------------------------------------------------


def lock_acquire_impl(name, owner, ttl_minutes=15.0):
    name, err = _need_text(name, "name")
    if err:
        return err
    owner, err = _need_text(owner, "owner")
    if err:
        return err
    ttl = min(max(float(ttl_minutes), 0.02), 1440.0)
    iso, epoch = _now()
    expires_epoch = epoch + ttl * 60.0
    expires_iso = datetime.fromtimestamp(
        expires_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _write_txn() as conn:
        _prune_expired_locks(conn)
        row = conn.execute("SELECT * FROM locks WHERE name = ?",
                           (name,)).fetchone()
        if row is not None and row["owner"] != owner:
            return {"acquired": False, "name": name,
                    "held_by": row["owner"],
                    "frees_at": row["expires_at"],
                    "detail": f"Lock {name} is held by "
                              f"{row['owner']} until "
                              f"{row['expires_at']}."}
        conn.execute(
            "INSERT INTO locks (name, owner, acquired_at, "
            "expires_at, expires_epoch) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET owner = excluded.owner, "
            "acquired_at = excluded.acquired_at, "
            "expires_at = excluded.expires_at, "
            "expires_epoch = excluded.expires_epoch",
            (name, owner, iso, expires_iso, expires_epoch))
        renewed = row is not None
        _log_event(conn, "lock_acquired", owner,
                   f"Lock {name} {'renewed' if renewed else 'acquired'} "
                   f"by {owner} until {expires_iso}")
    return {"acquired": True, "name": name, "owner": owner,
            "acquired_at": iso, "expires_at": expires_iso,
            "ttl_minutes": ttl, "renewed": renewed}


def lock_release_impl(name, owner):
    name, err = _need_text(name, "name")
    if err:
        return err
    owner, err = _need_text(owner, "owner")
    if err:
        return err
    with _write_txn() as conn:
        _prune_expired_locks(conn)
        row = conn.execute("SELECT * FROM locks WHERE name = ?",
                           (name,)).fetchone()
        if row is None:
            return {"released": False, "name": name,
                    "reason": "no_live_lock",
                    "detail": f"No live lock named {name}. It may "
                              f"have expired or never been taken."}
        if row["owner"] != owner:
            return {"released": False, "name": name,
                    "reason": "held_by_other",
                    "held_by": row["owner"],
                    "detail": f"Lock {name} is held by "
                              f"{row['owner']}. Only the owner "
                              f"can release it."}
        conn.execute("DELETE FROM locks WHERE name = ?", (name,))
        _log_event(conn, "lock_released", owner,
                   f"Lock {name} released by {owner}")
    return {"released": True, "name": name, "owner": owner}


def lock_list_impl():
    with _write_txn() as conn:
        _prune_expired_locks(conn)
    rows = _read("SELECT * FROM locks ORDER BY name ASC")
    locks = [{"name": r["name"], "owner": r["owner"],
              "acquired_at": r["acquired_at"],
              "expires_at": r["expires_at"]} for r in rows]
    return {"count": len(locks), "locks": locks}


# ---------------------------------------------------------------------------
# Presence
# ---------------------------------------------------------------------------


def presence_beat_impl(author):
    author, err = _need_text(author, "author")
    if err:
        return err
    iso, epoch = _now()
    with _write_txn() as conn:
        conn.execute(
            "INSERT INTO presence (author, last_seen, "
            "last_seen_epoch) VALUES (?, ?, ?) "
            "ON CONFLICT(author) DO UPDATE SET "
            "last_seen = excluded.last_seen, "
            "last_seen_epoch = excluded.last_seen_epoch",
            (author, iso, epoch))
    return {"author": author, "last_seen": iso}


def presence_list_impl(within_minutes=15):
    within = min(max(float(within_minutes), 0.02), 10080.0)
    _, epoch = _now()
    cutoff = epoch - within * 60.0
    rows = _read(
        "SELECT * FROM presence WHERE last_seen_epoch >= ? "
        "ORDER BY last_seen_epoch DESC", (cutoff,))
    active = [{"author": r["author"], "last_seen": r["last_seen"],
               "seconds_ago": round(epoch - r["last_seen_epoch"], 1)}
              for r in rows]
    return {"count": len(active), "within_minutes": within,
            "active": active}


# ---------------------------------------------------------------------------
# Event history
# ---------------------------------------------------------------------------


def event_log_impl(limit=50):
    limit = _clamp_limit(limit)
    rows = _read(
        "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
    events = [{"event_id": r["id"], "kind": r["kind"],
               "actor": r["actor"], "summary": r["summary"],
               "created_at": r["created_at"]} for r in rows]
    return {"count": len(events), "events": events}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def task_post(title: str, details: str, author: str,
              assignee: Optional[str] = None) -> dict:
    """Post a task to the shared board for the agent group. Give
    a title, the details the worker needs, your author label, and
    optionally the label of the agent it is meant for. Returns
    the new task id. The task starts open until someone claims
    it."""
    return task_post_impl(title, details, author, assignee)


@mcp.tool()
def task_list(status: Optional[str] = None, limit: int = 50) -> dict:
    """List tasks on the shared board, newest first. Filter by
    status (open, claimed or done), or omit status to see all of
    them. Each task shows its owner once claimed, and its result
    note once done."""
    return task_list_impl(status, limit)


@mcp.tool()
def task_claim(task_id: int, author: str) -> dict:
    """Claim an open task for your author label. The claim is
    atomic: if another agent claims the same task at the same
    moment, exactly one of you wins. The loser gets an
    already_claimed answer naming the owner, never a second
    claim."""
    return task_claim_impl(task_id, author)


@mcp.tool()
def task_complete(task_id: int, author: str,
                  result_note: str) -> dict:
    """Mark a task you claimed as done and leave a result note
    saying what happened. Only the agent who claimed the task
    can complete it; anyone else gets an answer naming the claim
    owner."""
    return task_complete_impl(task_id, author, result_note)


@mcp.tool()
def note_post(topic: str, body: str, author: str) -> dict:
    """Post a shared note under a topic, with your author label.
    Notes are how one agent leaves what it learned where the
    rest of the group will find it."""
    return note_post_impl(topic, body, author)


@mcp.tool()
def note_list(topic: Optional[str] = None, limit: int = 50) -> dict:
    """List shared notes, newest first. Give a topic to read one
    subject, or omit it to see the latest notes on every topic."""
    return note_list_impl(topic, limit)


@mcp.tool()
def lock_acquire(name: str, owner: str,
                 ttl_minutes: float = 15.0) -> dict:
    """Take a named lock for your owner label, for ttl_minutes.
    Use a lock when agents must take turns around one file, one
    device or one job. If a live lock with that name exists, you
    get an answer naming the holder and the time it frees. A
    lock you already hold is renewed. Expired locks free
    themselves. Fractional minutes are allowed for short locks."""
    return lock_acquire_impl(name, owner, ttl_minutes)


@mcp.tool()
def lock_release(name: str, owner: str) -> dict:
    """Release a named lock you hold. Only the owner can release
    it; anyone else gets an answer naming the holder."""
    return lock_release_impl(name, owner)


@mcp.tool()
def lock_list() -> dict:
    """List every live lock: its name, its owner and when it
    expires. Expired locks are cleared before the list is
    built."""
    return lock_list_impl()


@mcp.tool()
def presence_beat(author: str) -> dict:
    """Record a heartbeat for your author label: you are active
    now. Call it when you start work and now and then while you
    work, so the group can see who is around."""
    return presence_beat_impl(author)


@mcp.tool()
def presence_list(within_minutes: float = 15.0) -> dict:
    """List the author labels active within the last N minutes,
    most recent first, with how long ago each was last seen."""
    return presence_list_impl(within_minutes)


@mcp.tool()
def event_log(limit: int = 50) -> dict:
    """Read the shared history: tasks posted, claimed and
    completed, notes posted, locks taken and released, newest
    first. This is how an agent catches up on what the group did
    while it was away."""
    return event_log_impl(limit)


_init_db()

try:
    from starlette.responses import JSONResponse

    @mcp.custom_route("/health", methods=["GET"])
    async def _health(request):  # hosted health check (HTTP transport)
        return JSONResponse({
            "status": "ok", "service": "second-desk-relay-mcp",
            "db_path": DB_PATH})
except Exception:  # older SDK without custom_route: hosted check
    pass               # falls back to /mcp; stdio is unaffected


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--transport", choices=["stdio", "streamable-http"],
                    default="stdio")
    try:
        default_port = int(os.environ.get("PORT", "8797"))
    except ValueError:
        default_port = 8797
    ap.add_argument("--port", type=int, default=default_port,
                    help="streamable-http listen port "
                         "(default: PORT env var, else 8797)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="streamable-http bind address")
    args = ap.parse_args()
    if args.transport == "streamable-http":
        mcp.settings.host = args.host
        mcp.settings.port = args.port
    print(f"Second Desk Relay MCP server: store at {DB_PATH}, "
          f"transport={args.transport}", file=sys.stderr)
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
