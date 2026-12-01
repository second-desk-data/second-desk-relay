"""Shared helpers for the Relay evidence runs.

Every run talks to the real server as a subprocess over stdio,
using the official MCP client. Nothing is stubbed: the JSON
printed by the test scripts is the JSON the server answered.
"""

import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = str(Path(__file__).resolve().parent.parent / "mcp_server.py")


def server_params(db_path):
    env = dict(os.environ)
    env["RELAY_DB"] = str(db_path)
    return StdioServerParameters(
        command=sys.executable, args=[SERVER], env=env)


async def call(session, name, args):
    result = await session.call_tool(name, args)
    if result.structuredContent is not None:
        return result.structuredContent
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"raw_text": text}
    return {"empty_result": True}


def show(label, value):
    print(f"--- {label}")
    print(json.dumps(value, indent=2, sort_keys=True))
