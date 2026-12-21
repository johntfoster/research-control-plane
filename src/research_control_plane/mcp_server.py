"""``rcp-mcp``: stdio MCP server exposing narrow control-plane tools (no shell tool).

Every result carries JSON ``structured_content``: ``{"ok": true, "result": ...}`` or
``{"ok": false, "error": {"code", "message", "details"}}`` with ``is_error`` set.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent

from . import __version__
from .app import build_service
from .config import Config
from .errors import RcpError
from .service import Service

INSTRUCTIONS = (
    "Research control plane. Projects come from research-project.yml under the flat research root. "
    "start_project_task needs an idempotency_key; repeating it returns the same task and session. "
    "A finished OpenCode turn is not scientific success: report waiting_for_review / "
    "waiting_for_approval states as they are."
)


def _result(fn: Callable[[], Any]) -> CallToolResult:
    try:
        payload: dict[str, Any] = {"ok": True, "result": fn()}
        error = False
    except RcpError as exc:
        payload, error = {"ok": False, "error": exc.as_dict()}, True
    text = json.dumps(payload, sort_keys=True, default=str)
    return CallToolResult(content=[TextContent(type="text", text=text)],
                          structured_content=json.loads(text), is_error=error)


def create_server(service_factory: Callable[[], Service]) -> MCPServer:
    server = MCPServer("research-control-plane", version=__version__, instructions=INSTRUCTIONS)
    state: dict[str, Service] = {}

    def svc() -> Service:
        if "s" not in state:
            state["s"] = service_factory()
        return state["s"]

    @server.tool(description="List research projects (manifest-validated) under the approved roots.")
    def list_projects(status: str | None = None, limit: int = 100, cursor: int = 0) -> CallToolResult:
        return _result(lambda: svc().list_projects(status, limit, cursor))

    @server.tool(description="Project metadata, allowed paths, relationships and enabled build profiles.")
    def get_project(project_id: str) -> CallToolResult:
        return _result(lambda: svc().get_project(project_id))

    @server.tool(description="Status composed from manifest verification/next_milestone, GOAL/RESEARCH_PLAN and git.")
    def get_project_status(project_id: str) -> CallToolResult:
        return _result(lambda: svc().get_project_status(project_id))

    @server.tool(description="Start an OpenCode task for a project. Idempotent on idempotency_key. "
                             "Roles: researcher, math-reviewer (read-only); implementer, "
                             "reproducibility-reviewer, manuscript-editor, publication (own worktree).")
    def start_project_task(project_id: str, objective: str, role: str, idempotency_key: str,
                           model: str | None = None, deliverables: list[str] | None = None) -> CallToolResult:
        return _result(lambda: svc().start_project_task(project_id, objective, role, idempotency_key, model,
                                                        deliverables, requester="mcp"))

    @server.tool(description="Reconciled task state, pending approvals, turns, per-turn models, artifacts.")
    def get_task_status(task_id: str) -> CallToolResult:
        return _result(lambda: svc().get_task_status(task_id))

    @server.tool(description="Text of the task session's latest assistant reply (read-only; tool calls omitted).")
    def get_task_output(task_id: str, max_chars: int = 8000) -> CallToolResult:
        return _result(lambda: svc().get_task_output(task_id, max_chars))

    @server.tool(description="Register every project in OpenCode's project menu (idempotent; dry_run to preview).")
    def sync_backend_projects(dry_run: bool = False) -> CallToolResult:
        return _result(lambda: svc().sync_backend_projects(dry_run))

    @server.tool(description="List tasks (no backend calls).")
    def list_tasks(project_id: str | None = None, state: str | None = None, limit: int = 50,
                   cursor: int = 0) -> CallToolResult:
        return _result(lambda: svc().list_tasks(project_id, state, limit, cursor))

    @server.tool(description="Send a follow-up into the task's live session. mode: queue (default) or steer.")
    def send_task_message(task_id: str, message: str, idempotency_key: str, mode: str = "queue") -> CallToolResult:
        return _result(lambda: svc().send_task_message(task_id, message, idempotency_key, mode))

    @server.tool(description="Request cancellation; reported cancelled only after the backend confirms.")
    def cancel_task(task_id: str, reason: str | None = None) -> CallToolResult:
        return _result(lambda: svc().cancel_task(task_id, reason))

    @server.tool(description="List artifact records.")
    def list_artifacts(project_id: str | None = None, task_id: str | None = None, limit: int = 50,
                       cursor: int = 0) -> CallToolResult:
        return _result(lambda: svc().list_artifacts(project_id, task_id, limit, cursor))

    @server.tool(description="Get one artifact record.")
    def get_artifact(artifact_id: str) -> CallToolResult:
        return _result(lambda: svc().get_artifact(artifact_id))

    @server.tool(description="Register a file/directory produced by a task (kind: pdf, preprint_site, "
                             "html_report, markdown_note, figure, data, log). links: {relation: artifact_id}.")
    def register_artifact(task_id: str, kind: str, relative_path: str, title: str | None = None,
                          build_profile: str | None = None, links: dict[str, str] | None = None,
                          delivery_url: str | None = None) -> CallToolResult:
        return _result(lambda: svc().register_artifact(task_id, {
            "kind": kind, "relative_path": relative_path, "title": title, "build_profile": build_profile,
            "links": links or {}, "delivery_url": delivery_url}))

    @server.tool(description="Not implemented until P7.")
    def search_research(query: str, project_ids: list[str] | None = None) -> CallToolResult:
        return _result(lambda: svc().search_research(query=query, project_ids=project_ids))

    @server.tool(description="Not implemented until P7.")
    def submit_knowledge_candidate(project_id: str, claim: str, evidence: str,
                                   classification: str) -> CallToolResult:
        return _result(lambda: svc().submit_knowledge_candidate(project_id=project_id))

    return server


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no per-request URL logging
    config = Config.load(os.environ.get("RCP_CONFIG"))

    def factory() -> Service:
        service = build_service(config)
        try:  # bridge restart: reconcile persisted tasks before serving
            service.reconcile_all()
        except RcpError:
            pass
        return service

    create_server(factory).run("stdio")


if __name__ == "__main__":
    main()
