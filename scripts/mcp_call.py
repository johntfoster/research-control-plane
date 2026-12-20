"""Call one rcp-mcp tool over stdio, exactly as an MCP client (react) would.

    uv run python scripts/mcp_call.py start_project_task '{"project_id": "...", ...}'

Prints the tool's structured content. Honours RCP_CONFIG.
"""

from __future__ import annotations

import json
import os
import sys

import anyio
from mcp import Client, StdioServerParameters


async def call(tool: str, arguments: dict) -> dict:
    params = StdioServerParameters(command=sys.executable, args=["-m", "research_control_plane.mcp_server"],
                                   env=dict(os.environ))
    async with Client(params) as client:
        result = await client.call_tool(tool, arguments)
        return {"is_error": result.is_error, **(result.structured_content or {})}


def main() -> int:
    tool = sys.argv[1]
    arguments = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    out = anyio.run(call, tool, arguments)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 1 if out["is_error"] else 0


if __name__ == "__main__":
    sys.exit(main())
