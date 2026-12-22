"""MCP server over real stdio (subprocess) driven by the official SDK client."""

import json
import os
import sys

import anyio
import yaml

from mcp import Client, StdioServerParameters

from conftest import make_config

EXPECTED_TOOLS = {
    "list_projects", "get_project", "get_project_status", "start_project_task", "get_task_status",
    "get_task_output", "sync_backend_projects",
    "list_tasks", "send_task_message", "cancel_task", "list_artifacts", "get_artifact", "register_artifact",
    "close_task", "sweep_worktrees", "worktree_report", "retire_worktree", "list_project_sessions", "read_session", "adopt_session",
}


def write_config(tmp_path, research_root, stub):
    cfg = make_config(tmp_path, research_root, stub)
    path = tmp_path / "rcp.yaml"
    path.write_text(yaml.safe_dump(cfg.data))
    return path


def test_stdio_tools_and_structured_errors(tmp_path, research_root, stub):
    config_path = write_config(tmp_path, research_root, stub)
    params = StdioServerParameters(command=sys.executable, args=["-m", "research_control_plane.mcp_server"],
                                   env={**os.environ, "RCP_CONFIG": str(config_path)})

    async def scenario():
        async with Client(params) as client:
            tools = await client.list_tools()
            names = {t.name for t in tools.tools}
            assert names == EXPECTED_TOOLS  # no shell / arbitrary command tool

            projects = await client.call_tool("list_projects", {})
            assert projects.is_error is False
            assert [p["id"] for p in projects.structured_content["result"]["projects"]] == ["alpha", "beta"]

            started = await client.call_tool("start_project_task", {
                "project_id": "alpha", "objective": "check every equation", "role": "math-reviewer",
                "idempotency_key": "mcp-1"})
            task = started.structured_content["result"]
            again = await client.call_tool("start_project_task", {
                "project_id": "alpha", "objective": "check every equation", "role": "math-reviewer",
                "idempotency_key": "mcp-1"})
            assert again.structured_content["result"]["session_id"] == task["session_id"]
            assert again.structured_content["result"]["duplicate"] is True

            status = await client.call_tool("get_task_status", {"task_id": task["task_id"]})
            assert status.structured_content["result"]["state"] == "succeeded"

            missing = await client.call_tool("get_project", {"project_id": "nope"})
            assert missing.is_error is True
            assert missing.structured_content["error"]["code"] == "PROJECT_NOT_FOUND"
            refused = await client.call_tool("start_project_task", {
                "project_id": "alpha", "objective": "x", "role": "researcher", "idempotency_key": "mcp-2",
                "model": "opencode/big-pickle"})
            assert refused.structured_content["error"]["code"] == "PROVIDER_NOT_ALLOWED"
            closed = await client.call_tool("close_task", {"task_id": task["task_id"]})
            assert closed.structured_content["result"]["closed"] is True
            sessions = await client.call_tool("list_project_sessions", {"project_id": "alpha"})
            assert [s["session_id"] for s in sessions.structured_content["result"]["sessions"]] == [task["session_id"]]
            return task

    task = anyio.run(scenario)
    assert len(stub.sessions) == 1 and task["session_id"] in stub.sessions


def test_mcp_restart_reconciles_on_startup(tmp_path, research_root, stub):
    stub.auto_complete = False
    config_path = write_config(tmp_path, research_root, stub)
    params = StdioServerParameters(command=sys.executable, args=["-m", "research_control_plane.mcp_server"],
                                   env={**os.environ, "RCP_CONFIG": str(config_path)})

    async def start():
        async with Client(params) as client:
            r = await client.call_tool("start_project_task", {
                "project_id": "beta", "objective": "summarise", "role": "researcher", "idempotency_key": "r1"})
            return r.structured_content["result"]

    async def after():
        async with Client(params) as client:
            r = await client.call_tool("list_tasks", {})
            return r.structured_content["result"]["tasks"]

    task = anyio.run(start)
    assert task["state"] == "running"
    stub.finish(task["session_id"])
    tasks = anyio.run(after)  # new bridge process; startup reconcile already ran
    assert tasks[0]["task_id"] == task["task_id"] and tasks[0]["state"] == "succeeded"
    assert len(stub.sessions) == 1
