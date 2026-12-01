# Second Desk Relay: MCP server
# Builds a self-contained image that runs the server over stdio,
# exactly as the README specifies: python mcp_server.py
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dependencies first, for layer caching. The store is stdlib
# sqlite3; requirements.txt carries only the MCP SDK.
COPY requirements.txt ./
RUN python -m pip install --break-system-packages --no-cache-dir -r requirements.txt

COPY . .

# The shared store lives at RELAY_DB. In this image that is a
# file inside the container; mount a volume at /app if the board
# must outlive the container. Point several server processes at
# the same file and they share one board.
ENV RELAY_DB=/app/relay.db

# stdio is the server's default transport.
CMD ["python", "mcp_server.py"]
