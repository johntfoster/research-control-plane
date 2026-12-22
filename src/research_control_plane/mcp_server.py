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
    "waiting_for_approval states as they are. Roles: reader (read-only) or writer (own worktree). "
    "Sessions John starts himself are visible via list_project_sessions/read_session and can be "
    "continued with adopt_session, which works on a fork and never changes the original. "
    "Close finished write tasks with close_task; it archives uncommitted and ignored work first and "
    "never commits on the task's behalf."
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
                             "Roles: reader (read-only, project root) or writer (own worktree on branch "
                             "rcp/<task-id>). Legacy names still work: researcher, math-reviewer (read); "
                             "implementer, reproducibility-reviewer, manuscript-editor, publication (write).")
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

    @server.tool(description="Close a finished task's worktree: saves uncommitted edits (as a patch), untracked "
                             "files and ignored non-cache files (e.g. .agent-runtime) to a private archive, "
                             "commits nothing, removes the folder, deletes the branch only if nothing was saved "
                             "and it is merged or empty. discard=true drops everything: only when John "
                             "explicitly asked. A later send_task_message re-opens it and restores the archive.")
    def close_task(task_id: str, discard: bool = False, reason: str | None = None) -> CallToolResult:
        return _result(lambda: svc().close_task(task_id, discard, reason))

    @server.tool(description="Close worktrees of tasks finished more than older_than_days ago (default from "
                             "config); never discards. Lists tasks waiting for review that long. dry_run "
                             "defaults to true.")
    def sweep_worktrees(dry_run: bool = True, older_than_days: float | None = None) -> CallToolResult:
        return _result(lambda: svc().sweep(dry_run, older_than_days))

    @server.tool(description="Read-only inventory of every Git worktree under the research roots "
                             "(control-plane and older), with uncommitted/merged state and a suggestion.")
    def worktree_report() -> CallToolResult:
        return _result(lambda: svc().worktree_report())

    @server.tool(description="Remove a clean worktree that is not an open task's (e.g. older ones), losing "
                             "nothing: ignored non-cache files are archived first, the branch is kept. Refuses "
                             "uncommitted work and detached commits on no branch. Folder-gone records are pruned.")
    def retire_worktree(path: str, reason: str | None = None) -> CallToolResult:
        return _result(lambda: svc().retire_worktree(path, reason))

    @server.tool(description="OpenCode sessions in a project from any origin (human, rcp, fork), newest first.")
    def list_project_sessions(project_id: str, limit: int = 30, include_rcp: bool = True) -> CallToolResult:
        return _result(lambda: svc().list_project_sessions(project_id, limit, include_rcp))

    @server.tool(description="Readable transcript of a session in a research project (user + assistant text; "
                             "reasoning/tool calls omitted). Read-only.")
    def read_session(session_id: str, limit: int = 40, max_chars: int = 20000) -> CallToolResult:
        return _result(lambda: svc().read_session(session_id, limit, max_chars))

    @server.tool(description="Continue an existing session (e.g. one John started) as a task. Works on a FORK; "
                             "the original is never changed. reader: fork stays in place, read-only. writer: "
                             "fork moves to a new worktree from the original checkout's HEAD with its "
                             "uncommitted edits carried over. Idempotent on idempotency_key.")
    def adopt_session(session_id: str, objective: str, role: str, idempotency_key: str,
                      model: str | None = None, deliverables: list[str] | None = None) -> CallToolResult:
        return _result(lambda: svc().adopt_session(session_id, objective, role, idempotency_key, model,
                                                   deliverables, requester="mcp"))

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
