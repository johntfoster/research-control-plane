"""Control-plane operations shared by the CLI and the MCP server.

Task lifecycle (handoff §6.1, plus a review pause):

    queued -> starting -> running -> succeeded | failed
                           |  +--> waiting_for_approval -> running
                           |  +--> waiting_for_review (deliverables unverified, 24 h limit,
                           |                           interrupted outside the bridge)
                           +-----> cancelling -> cancelled   (only after backend confirms)
    unavailable / unknown -> reconcile with the backend before any retry; never re-spawn.

All backend writes use client IDs derived from the task's idempotency key, so a retried call
returns the original session/message instead of creating new work.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Protocol

from .artifacts import LINK_KINDS, build_record
from .backends.opencode import derive_message_id, derive_session_id, session_backend_state
from .config import Config
from .errors import RcpError
from .policy import (choose_model, contained, fallback_model, permission_ruleset, project_policy,
                     relative_inside, role_settings)
from .profiles import resolve_profile
from .registry import Project, Registry
from .routing import attachable, route_project
from .status import project_status
from .store import Store
from .worktrees import ensure_worktree

TERMINAL = {"succeeded", "failed", "cancelled"}
PAUSED = {"waiting_for_review"}
# OpenCode 2.6.5 TUI joins the background service (the same server the bridge uses).
ATTACH_HINT = "opencode -s {session}"


class Backend(Protocol):  # the subset of OpenCodeBackend the service relies on
    def identity(self) -> dict[str, Any]: ...
    def create_session(self, **kw: Any) -> dict[str, Any]: ...
    def get_session(self, session_id: str) -> dict[str, Any] | None: ...
    def active_sessions(self) -> set[str]: ...
    def pending_permissions(self, session_id: str) -> list[dict[str, Any]]: ...
    def inbox(self, session_id: str) -> list[dict[str, Any]]: ...
    def prompt(self, session_id: str, **kw: Any) -> dict[str, Any]: ...
    def set_model(self, session_id: str, provider: str, model: str) -> None: ...
    def interrupt(self, session_id: str) -> bool: ...
    def messages(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]: ...
    def list_skills(self, directory: str) -> list[dict[str, Any]]: ...
    def list_models(self) -> list[dict[str, Any]]: ...
    def list_backend_projects(self) -> list[dict[str, Any]]: ...
    def ensure_project(self, directory: str) -> dict[str, Any]: ...


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _check_key(key: str) -> str:
    if not isinstance(key, str) or not key.strip() or len(key) > 200:
        raise RcpError("INVALID_ARGUMENT", "idempotency_key must be a non-empty string of at most 200 chars")
    return key


def short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def same_server(a: dict[str, Any] | None, b: dict[str, Any]) -> bool:
    if not a:
        return True
    return all(a.get(k) == b.get(k) for k in ("pid", "hostname", "version"))


class Service:
    def __init__(self, config: Config, store: Store, backend: Backend | None,
                 registry: Registry | None = None, clock=time.time):
        self.config = config
        self.store = store
        self.backend = backend
        self.registry = registry or Registry(config)
        self.clock = clock

    # projects -------------------------------------------------------------------------------
    def list_projects(self, status: str | None = None, limit: int = 100, cursor: int = 0) -> dict[str, Any]:
        listing = self.registry.list_projects()
        projects = [p for p in listing["projects"] if not status or p["status"] == status]
        page = projects[cursor: cursor + limit]
        nxt = cursor + limit if cursor + limit < len(projects) else None
        return {"projects": page, "next_cursor": nxt, "problems": listing["problems"]}

    def get_project(self, project_id: str) -> dict[str, Any]:
        project = self.registry.get(project_id)
        overlay = self.config.project_overlay(project_id) or {}
        out = project.summary(self.config)
        out.update(
            manifest_path=str(project.manifest_path),
            schema_source=project.schema_source,
            authority=project.manifest.get("authority"),
            workflow=project.manifest.get("workflow"),
            protected_paths=(project.manifest.get("maintenance") or {}).get("protected_paths", []),
            allowed_paths={"read": [str(project.directory)],
                           "write": [str(self.config.worktree_root / project_id)] if overlay.get("allow_write") else []},
            relationships=overlay.get("relationships", []),
            build_profiles=overlay.get("build_profiles", []),
        )
        return out

    def get_project_status(self, project_id: str) -> dict[str, Any]:
        return project_status(self.registry.get(project_id), self.config)

    def sync_backend_projects(self, dry_run: bool = False) -> dict[str, Any]:
        """Make every registered project a project in OpenCode (its project menu).

        OpenCode creates a project the first time a location inside a Git checkout is resolved.
        Registered projects whose directory is not yet known to OpenCode are resolved once.
        Non-Git directories are skipped (OpenCode cannot make them projects). Idempotent.
        """
        backend = self._require_backend()
        known = {p["canonical"] for p in backend.list_backend_projects()}
        results: list[dict[str, Any]] = []
        for project in self.registry.list_projects(with_git=False)["projects"]:
            directory = project["directory"]
            row = {"project_id": project["id"], "directory": directory, "valid": project["valid"]}
            if not (Path(directory) / ".git").exists():
                row["action"] = "skipped_not_git"
            elif directory in known:
                row["action"] = "already_present"
            elif dry_run:
                row["action"] = "would_register"
            else:
                info = backend.ensure_project(directory)
                if info.get("canonical") != directory:
                    raise RcpError("BACKEND_ERROR", "OpenCode resolved the project to a different directory",
                                   directory=directory, canonical=info.get("canonical"))
                row.update(action="registered", backend_project_id=info.get("project_id"))
            results.append(row)
        counts: dict[str, int] = {}
        for row in results:
            counts[row["action"]] = counts.get(row["action"], 0) + 1
        return {"dry_run": dry_run, "counts": counts, "projects": results}

    def layout(self) -> dict[str, Any]:
        return self.registry.layout()

    def route(self, project_id: str, objective: str) -> dict[str, Any]:
        project = self.registry.get(project_id)
        return route_project(project.directory, project.manifest, objective)

    def resolve_build_profile(self, project_id: str, profile: str, task_id: str | None = None) -> dict[str, Any]:
        project = self.registry.get(project_id)
        workdir = Path(self._task(task_id)["directory"]) if task_id else None
        return resolve_profile(self.config, project, profile, workdir)

    # model policy -----------------------------------------------------------------------------
    def model_policy(self) -> dict[str, Any]:
        models = self._require_backend().list_models()
        allowed = set(self.config["models"]["allowed_providers"])
        listed = {f"{m.get('providerID')}/{m.get('id')}": m for m in models}
        def describe(ref: str) -> dict[str, Any]:
            m = listed.get(ref)
            return {"ref": ref, "listed": m is not None, "status": m and m.get("status"),
                    "name": m and m.get("name"), "family": m and m.get("family")}
        return {
            "default": describe(self.config["models"]["default"]),
            "fallback": describe(self.config["models"]["fallback"]) if self.config["models"].get("fallback") else None,
            "allowed_providers": sorted(allowed),
            "available_allowed": sorted(r for r, m in listed.items()
                                        if m.get("providerID") in allowed and m.get("status") != "deprecated"),
            "refused_providers": sorted({m.get("providerID") for m in models} - allowed),
        }

    # tasks ------------------------------------------------------------------------------------
    def start_project_task(self, project_id: str, objective: str, role: str, idempotency_key: str,
                           model: str | None = None, deliverables: list[str] | None = None,
                           requester: str | None = None) -> dict[str, Any]:
        _check_key(idempotency_key)
        if not objective or not objective.strip():
            raise RcpError("INVALID_ARGUMENT", "objective is required")
        deliverables = list(deliverables or [])
        request_hash = _sha({"project": project_id, "objective": objective, "role": role,
                             "model": model, "deliverables": deliverables})
        existing = self.store.task_by_key(self.store.db, idempotency_key)
        if existing:
            if existing["request_hash"] != request_hash:
                raise RcpError("IDEMPOTENCY_CONFLICT", "idempotency_key was used for a different request",
                               task_id=existing["task_id"])
            task = self._advance(existing) if existing["state"] in ("queued", "starting") else existing
            return self._view(task, duplicate=True)

        if not self.config["enable_execution"]:
            raise RcpError("EXECUTION_DISABLED", "task execution is disabled in the host config")
        project = self.registry.get(project_id)
        if not project.valid:
            raise RcpError("INVALID_MANIFEST", "project manifest fails schema validation", errors=project.errors)
        overlay = project_policy(self.config, project_id)
        settings = role_settings(self.config, role)
        write = bool(settings.get("write"))
        if write and not overlay.get("allow_write", False):
            raise RcpError("WRITE_NOT_ALLOWED", "write roles are not enabled for this project", role=role)
        provider, model_id = choose_model(self.config, overlay, model)
        for item in deliverables:
            relative_inside(project.directory, item)  # validates shape; existence is checked later
        routed = route_project(project.directory, project.manifest, objective)

        task_id = "t-" + hashlib.sha256(("task\0" + idempotency_key).encode()).hexdigest()[:16]
        now = self.clock()
        task = {
            "task_id": task_id, "idempotency_key": idempotency_key, "request_hash": request_hash,
            "project_id": project_id, "requester": requester, "objective": objective, "role": role,
            "agent": settings.get("agent", "build"), "write": int(write),
            "model_provider": provider, "model_id": model_id, "deliverables": deliverables,
            "routed_skills": routed["skills"], "profiles": routed["profiles"],
            "project_dir": str(project.directory), "directory": str(project.directory),
            "session_id": derive_session_id(idempotency_key),
            "first_message_id": derive_message_id(task_id, "initial"),
            "title": f"[rcp] {project_id}: {short(objective)}",
            "state": "queued", "created_at": now, "updated_at": now,
        }
        with self.store.tx() as db:
            raced = self.store.task_by_key(db, idempotency_key)
            if raced is None:
                self.store.insert_task(db, task)
        if raced is not None:
            return self.start_project_task(project_id, objective, role, idempotency_key, model, deliverables,
                                           requester)
        self.store.event(task_id, "created", role=role, model=f"{provider}/{model_id}", write=write)
        return self._view(self._advance(self.store.get_task(task_id)))

    def _advance(self, task: dict[str, Any]) -> dict[str, Any]:
        """Finish an interrupted start. Every step is idempotent and safe to repeat."""
        backend = self._require_backend()
        task_id = task["task_id"]
        try:
            if task["write"] and not task["worktree"]:
                wt = ensure_worktree(Path(task["project_dir"]), self.config.worktree_root,
                                     task["project_id"], task_id)
                task = self.store.update_task(task_id, worktree=wt["worktree"], branch=wt["branch"],
                                              base_commit=wt["base_commit"], directory=wt["worktree"])
                self.store.event(task_id, "worktree", **wt)
            task = self.store.update_task(task_id, state="starting")
            identity = self._checked_identity(task)
            settings = role_settings(self.config, task["role"])
            permissions = permission_ruleset(task["directory"], bool(task["write"]), settings.get("shell", "deny"))
            info = backend.create_session(
                session_id=task["session_id"], title=task["title"], directory=task["directory"],
                agent=task["agent"], provider=task["model_provider"], model=task["model_id"],
                metadata={"rcp_task_id": task_id, "project_id": task["project_id"], "role": task["role"]},
                permissions=permissions)
            if info.get("id") != task["session_id"]:
                raise RcpError("BACKEND_ERROR", "backend returned a different session id",
                               expected=task["session_id"], got=info.get("id"))
            loaded = backend.list_skills(task["directory"])
            attach, text_only = attachable(task["routed_skills"], loaded)
            text = self._initial_prompt(task, text_only)
            self._send(task, "initial", task["first_message_id"], text, "steer", attach)
            now = self.clock()
            hours = float(self.config["task_wall_clock_hours"])
            task = self.store.update_task(task_id, state="running", state_reason=None, error=None,
                                          attached_skills=attach, backend_identity=identity,
                                          started_at=task["started_at"] or now,
                                          deadline_at=task["deadline_at"] or now + hours * 3600)
            self.store.event(task_id, "started", session_id=task["session_id"],
                             attached=[s["id"] for s in attach], text_only=[s["name"] for s in text_only])
        except RcpError as exc:
            if exc.code in ("BACKEND_UNAVAILABLE", "BACKEND_IDENTITY_MISMATCH"):
                task = self.store.update_task(task_id, error=exc.as_dict(),
                                              state_reason="start incomplete; retry or reconcile resumes it")
                self.store.event(task_id, "start_deferred", error=exc.as_dict())
            else:
                task = self.store.update_task(task_id, state="failed", error=exc.as_dict(),
                                              finished_at=self.clock())
                self.store.event(task_id, "start_failed", error=exc.as_dict())
        return task

    def _initial_prompt(self, task: dict[str, Any], text_only: list[dict[str, str]]) -> str:
        lines = [
            f"[rcp task {task['task_id']}] role: {task['role']} "
            f"({'write, task worktree only' if task['write'] else 'read-only'})",
            f"Project: {task['project_id']}. Work only inside {task['directory']} and follow its AGENTS.md.",
            "",
            "Objective:",
            task["objective"].strip(),
        ]
        if task["deliverables"]:
            lines += ["", "Deliverables (paths relative to the working directory):"]
            lines += [f"- {d}" for d in task["deliverables"]]
        if text_only:
            lines += ["", "Routed project skills not registered in this session; read each SKILL.md before use:"]
            lines += [f"- {s['name']}: {s['path']}" for s in text_only]
        if task["write"]:
            lines += ["", f"Commit your changes on branch {task['branch']} in this worktree. Do not push, merge or "
                          "touch the primary checkout."]
        else:
            lines += ["", "Do not modify any file. Report findings in your reply."]
        lines += ["Report tests run, assumptions, evidence and limitations. A finished turn is not proof of "
                  "scientific success; say what remains unverified."]
        return "\n".join(lines)

    def _send(self, task: dict[str, Any], kind: str, message_id: str, text: str, delivery: str,
              skills: list[dict[str, str]] | None = None, key: str | None = None,
              model: str | None = None) -> dict[str, Any]:
        turn = self.store.add_turn({
            "message_id": message_id, "task_id": task["task_id"], "idempotency_key": key or kind,
            "kind": kind, "delivery": delivery,
            "requested_model": model or f"{task['model_provider']}/{task['model_id']}",
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(), "accepted": 0,
        })
        if turn["message_id"] != message_id:
            raise RcpError("IDEMPOTENCY_CONFLICT", "turn key already used with another message id")
        # Timestamp BEFORE sending: a fast turn may finish (time.idle) before the POST returns.
        sent_at = self.clock() - 0.001
        result = self._require_backend().prompt(task["session_id"], message_id=message_id, text=text,
                                                delivery=delivery, skills=skills,
                                                metadata={"rcp_task_id": task["task_id"], "kind": kind})
        if not turn["accepted"]:
            self.store.mark_turn(message_id, accepted=1, sent_at=sent_at)
            self.store.update_task(task["task_id"], last_sent_at=sent_at)
        return result

    def get_task_status(self, task_id: str, refresh: bool = True) -> dict[str, Any]:
        task = self._task(task_id)
        if refresh:
            task = self.reconcile_task(task)
        return self._view(task, detail=True)

    def get_task_output(self, task_id: str, max_chars: int = 8000) -> dict[str, Any]:
        """Text of the task session's most recent assistant reply (read-only).

        Returns the final text parts of the newest assistant message that has text, plus its
        message ID and model. Tool calls and reasoning are omitted. The state is reported as
        stored; call get_task_status first for a reconciled state.
        """
        if max_chars < 1 or max_chars > 64000:
            raise RcpError("INVALID_ARGUMENT", "max_chars must be between 1 and 64000")
        task = self._task(task_id)
        result: dict[str, Any] = {"task_id": task["task_id"], "session_id": task.get("session_id"),
                                  "state": task["state"], "message_id": None, "model": None,
                                  "text": "", "truncated": False}
        if not task.get("session_id"):
            return result
        messages = self._require_backend().messages(task["session_id"])
        newest = sorted(messages, key=lambda m: (m.get("time") or {}).get("created") or 0, reverse=True)
        for m in newest:
            if m.get("type") != "assistant":
                continue
            text = "".join(c.get("text", "") for c in (m.get("content") or []) if c.get("type") == "text").strip()
            if not text:
                continue
            model = m.get("model") or {}
            result.update(message_id=m.get("id"), text=text[:max_chars], truncated=len(text) > max_chars,
                          model=f"{model.get('providerID')}/{model.get('id')}" if model else None)
            break
        return result

    def list_tasks(self, project_id: str | None = None, state: str | None = None,
                   limit: int = 50, cursor: int = 0) -> dict[str, Any]:
        rows = self.store.list_tasks(project_id, state, limit + 1, cursor)
        nxt = cursor + limit if len(rows) > limit else None
        return {"tasks": [self._view(t) for t in rows[:limit]], "next_cursor": nxt}

    def send_task_message(self, task_id: str, message: str, idempotency_key: str,
                          mode: str = "queue") -> dict[str, Any]:
        _check_key(idempotency_key)
        if mode not in ("steer", "queue"):
            raise RcpError("INVALID_ARGUMENT", "mode must be steer or queue")
        if not message.strip():
            raise RcpError("INVALID_ARGUMENT", "message is required")
        task = self._task(task_id)
        if task["state"] in ("cancelling", "cancelled", "queued", "starting"):
            raise RcpError("TASK_NOT_ACTIVE", "task cannot accept messages in this state", state=task["state"])
        self._checked_identity(task)
        message_id = derive_message_id(task_id, "followup\0" + idempotency_key)
        prior = [t for t in self.store.turns(task_id) if t["message_id"] == message_id and t["accepted"]]
        result = self._send(task, "followup", message_id, message, mode, key="followup:" + idempotency_key)
        updates: dict[str, Any] = {"state": "running", "state_reason": None}
        if task["state"] in TERMINAL | PAUSED:
            # An explicit follow-up resumes the task; a new wall-clock window starts.
            updates.update(finished_at=None, deadline_at=self.clock() + float(self.config["task_wall_clock_hours"]) * 3600)
        if not prior:
            self.store.update_task(task_id, **updates)
            self.store.event(task_id, "message", message_id=message_id, delivery=mode)
        return {"task_id": task_id, "session_id": task["session_id"], "message_id": message_id,
                "disposition": "duplicate" if prior else ("steered" if result.get("delivery") == "steer" else "queued"),
                "delivery": result.get("delivery")}

    def cancel_task(self, task_id: str, reason: str | None = None) -> dict[str, Any]:
        task = self._task(task_id)
        if task["state"] in TERMINAL:
            return self._view(task) | {"acknowledged": False, "note": f"task already {task['state']}"}
        task = self.store.update_task(task_id, state="cancelling", state_reason=reason or "cancel requested")
        self.store.event(task_id, "cancel_requested", reason=reason)
        return self._view(self._confirm_cancel(task)) | {"acknowledged": True}

    def _confirm_cancel(self, task: dict[str, Any]) -> dict[str, Any]:
        backend = self._require_backend()
        try:
            self._checked_identity(task)
            if self.store.turns(task["task_id"]):
                backend.interrupt(task["session_id"])
            info = backend.get_session(task["session_id"])
            still_running = info is not None and task["session_id"] in backend.active_sessions()
        except RcpError as exc:
            return self.store.update_task(task["task_id"], error=exc.as_dict(),
                                          state_reason="cancel pending backend confirmation")
        if still_running:
            return self.store.update_task(task["task_id"], state_reason="interrupt sent; session still active")
        self.store.event(task["task_id"], "cancelled", confirmed_by="backend")
        return self.store.update_task(task["task_id"], state="cancelled", finished_at=self.clock(), error=None,
                                      pending_approvals=[], state_reason="cancellation confirmed by backend")

    def reconcile_all(self) -> dict[str, Any]:
        results = []
        for task in self.store.list_tasks(limit=10_000):
            if task["state"] in TERMINAL:
                continue
            before = task["state"]
            after = self.reconcile_task(task)
            results.append({"task_id": task["task_id"], "before": before, "after": after["state"],
                            "reason": after["state_reason"]})
        return {"reconciled": results}

    def reconcile_task(self, task: dict[str, Any]) -> dict[str, Any]:
        if task["state"] in TERMINAL:
            return task
        if task["state"] in ("queued", "starting"):
            return self._advance(task) if self.config["enable_execution"] else task
        if task["state"] == "cancelling":
            return self._confirm_cancel(task)
        backend = self._require_backend()
        tid, sid = task["task_id"], task["session_id"]
        try:
            self._checked_identity(task)
            info = backend.get_session(sid)
            active = sid in backend.active_sessions()
            permissions = backend.pending_permissions(sid) if info else []
            inbox = backend.inbox(sid) if info and not active else []
            messages = backend.messages(sid) if info else []
        except RcpError as exc:
            if exc.code == "BACKEND_UNAVAILABLE":
                self.store.event(tid, "backend_unavailable")
                return self.store.update_task(tid, state="unavailable", error=exc.as_dict(),
                                              state_reason="backend unreachable; last known state retained")
            raise
        usage = self._record_usage(tid, messages)
        last_sent_ms = task["last_sent_at"] * 1000 if task["last_sent_at"] else None
        backend_state, why = session_backend_state(info, active, permissions, last_sent_ms, len(inbox))
        now = self.clock()
        pending = [{"id": p.get("id"), "action": p.get("action"), "resources": p.get("resources", []),
                    "message": p.get("message")} for p in permissions]

        if task["state"] in PAUSED and backend_state not in ("running", "pending", "waiting_for_approval"):
            return task  # paused for review; only an explicit follow-up resumes it
        if backend_state in ("running", "pending", "waiting_for_approval") and task["deadline_at"] and now > task["deadline_at"]:
            backend.interrupt(sid)
            self.store.event(tid, "wall_clock_limit", hours=self.config["task_wall_clock_hours"])
            return self.store.update_task(tid, state="waiting_for_review", pending_approvals=pending,
                                          state_reason="paused: per-task wall-clock limit reached; awaiting John's review")
        if backend_state == "waiting_for_approval":
            return self.store.update_task(tid, state="waiting_for_approval", pending_approvals=pending,
                                          state_reason=why, error=None)
        if backend_state in ("running", "pending"):
            return self.store.update_task(tid, state="running", pending_approvals=[], state_reason=why, error=None)
        if backend_state == "turn_succeeded":
            missing = [d for d in task["deliverables"] if not (Path(task["directory"]) / d).exists()]
            if task["deliverables"] and not missing:
                self.store.event(tid, "succeeded", deliverables=task["deliverables"])
                return self.store.update_task(tid, state="succeeded", pending_approvals=[], finished_at=now,
                                              state_reason="backend turn succeeded and deliverables present",
                                              error=None)
            reason = (f"turn finished but deliverables missing: {', '.join(missing)}" if missing
                      else "turn finished; no deliverables declared, awaiting review")
            return self.store.update_task(tid, state="waiting_for_review", pending_approvals=[],
                                          state_reason=reason, error=None)
        if backend_state == "turn_failed":
            return self._handle_failure(task, usage, messages, info)
        if backend_state == "interrupted":
            return self.store.update_task(tid, state="waiting_for_review", pending_approvals=[],
                                          state_reason="execution interrupted outside the control plane")
        if backend_state == "idle":
            return self.store.update_task(tid, state="waiting_for_review", state_reason="session idle without outcome")
        # missing / archived: never re-create; leave for a human to resolve.
        self.store.event(tid, "unknown", backend_state=backend_state)
        return self.store.update_task(tid, state="unknown", state_reason=why)

    def _record_usage(self, task_id: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = []
        for m in messages:
            if m.get("type") != "assistant":
                continue
            model = m.get("model") or {}
            err = m.get("error") or {}
            rows.append({"id": m.get("id"), "model": f"{model.get('providerID')}/{model.get('id')}",
                         "finish": m.get("finish"), "error_type": err.get("type"),
                         "error_status": err.get("status"),
                         "created": (m.get("time") or {}).get("created")})
        if rows:
            self.store.record_model_usage(task_id, rows)
        return sorted(rows, key=lambda r: r.get("created") or 0)

    @staticmethod
    def _last_failure(messages: list[dict[str, Any]], usage: list[dict[str, Any]],
                      info: dict[str, Any] | None) -> dict[str, Any] | None:
        """Most recent execution failure. OpenCode 2.6.5 reports a provider failure that
        happens before any output (e.g. ``provider.no-route`` / "Model unavailable") only as
        an ``idle`` message with outcome=failed, not as an assistant error (seen live in P2)."""
        current = (info or {}).get("model") or {}
        session_model = f"{current.get('providerID')}/{current.get('id')}" if current else None
        newest = sorted(messages, key=lambda m: (m.get("time") or {}).get("created") or 0, reverse=True)
        for m in newest:
            if m.get("type") == "idle":
                if m.get("outcome") == "failed" and m.get("error"):
                    return {"model": session_model, "error_type": m["error"].get("type"),
                            "message": m["error"].get("message"), "source": "idle"}
                break
        last = usage[-1] if usage else None
        if last and last.get("error_type"):
            return dict(last, source="assistant")
        return None

    def _handle_failure(self, task: dict[str, Any], usage: list[dict[str, Any]],
                        messages: list[dict[str, Any]], info: dict[str, Any] | None) -> dict[str, Any]:
        """Provider failure on a non-fallback model -> switch THIS session to the fallback once."""
        tid = task["task_id"]
        last = self._last_failure(messages, usage, info)
        overlay = self.config.project_overlay(task["project_id"]) or {}
        fb = fallback_model(self.config, overlay)
        on_primary = bool(last and fb and last.get("model") and last["model"] != f"{fb[0]}/{fb[1]}")
        if last and on_primary and fb and not task["fallback_active"]:
            backend = self._require_backend()
            backend.set_model(task["session_id"], fb[0], fb[1])
            self.store.event(tid, "model_fallback", from_model=last["model"], to_model=f"{fb[0]}/{fb[1]}",
                             error_type=last["error_type"])
            task = self.store.update_task(tid, fallback_active=1)
            text = ("[rcp] The previous model failed with a provider error "
                    f"({last['error_type']}). Continue the task from where it stopped.")
            self._send(task, "fallback", derive_message_id(tid, "fallback-1"), text, "steer",
                       model=f"{fb[0]}/{fb[1]}")
            return self.store.update_task(tid, state="running",
                                          state_reason=f"provider error; switched to fallback {fb[0]}/{fb[1]}")
        self.store.event(tid, "failed", last=last)
        return self.store.update_task(tid, state="failed", finished_at=self.clock(),
                                      error={"code": "BACKEND_ERROR", "message": "session execution failed",
                                             "details": {"last_assistant": last}})

    def _checked_identity(self, task: dict[str, Any]) -> dict[str, Any]:
        """Check the backend identity on every call; on change, adopt only if the session
        survived (backend restart) and never re-create anything."""
        backend = self._require_backend()
        current = backend.identity()
        recorded = task.get("backend_identity")
        if recorded and not same_server(recorded, current):
            self.store.event(task["task_id"], "backend_identity_changed", recorded=recorded, current=current)
            info = backend.get_session(task["session_id"])
            if info is None:
                self.store.update_task(task["task_id"], state="unknown",
                                       state_reason="backend identity changed and session is missing")
                raise RcpError("BACKEND_IDENTITY_MISMATCH", "backend changed and the session is gone; not re-spawning",
                               task_id=task["task_id"])
            self.store.update_task(task["task_id"], backend_identity=current,
                                   state_reason="backend restarted; session found; in-flight work may have been interrupted")
        return current

    # artifacts --------------------------------------------------------------------------------
    def register_artifact(self, task_id: str, record: dict[str, Any]) -> dict[str, Any]:
        task = self._task(task_id)
        base = Path(task["directory"])
        allowed = [Path(task["project_dir"])] + ([self.config.worktree_root] if task["worktree"] else [])
        contained(base, allowed)
        overlay = self.config.project_overlay(task["project_id"]) or {}
        art = build_record(base=base, project_id=task["project_id"], task_id=task_id, record=record,
                           classification=overlay.get("classification"))
        saved = self.store.insert_artifact(art)
        links = dict(saved["links"])
        for rel, other_id in (record.get("links") or {}).items():
            other = self.store.get_artifact(other_id)
            if other is None or other["project_id"] != task["project_id"]:
                raise RcpError("ARTIFACT_NOT_FOUND", "linked artifact not found in this project", artifact_id=other_id)
            links[rel] = other_id
            back = dict(other["links"])
            back[LINK_KINDS.get(other["kind"], "related")] = saved["artifact_id"]
            self.store.set_artifact_links(other_id, back)
        self.store.set_artifact_links(saved["artifact_id"], links)
        self.store.event(task_id, "artifact", artifact_id=saved["artifact_id"], artifact_kind=saved["kind"])
        return self.store.get_artifact(saved["artifact_id"])

    def list_artifacts(self, project_id: str | None = None, task_id: str | None = None,
                       limit: int = 50, cursor: int = 0) -> dict[str, Any]:
        rows = self.store.list_artifacts(project_id, task_id, limit + 1, cursor)
        return {"artifacts": rows[:limit], "next_cursor": cursor + limit if len(rows) > limit else None}

    def get_artifact(self, artifact_id: str) -> dict[str, Any]:
        art = self.store.get_artifact(artifact_id)
        if art is None:
            raise RcpError("ARTIFACT_NOT_FOUND", "no such artifact", artifact_id=artifact_id)
        return art

    # deferred (P7) ----------------------------------------------------------------------------
    def search_research(self, **_: Any) -> dict[str, Any]:
        raise RcpError("NOT_IMPLEMENTED", "research knowledge search arrives in P7")

    def submit_knowledge_candidate(self, **_: Any) -> dict[str, Any]:
        raise RcpError("NOT_IMPLEMENTED", "knowledge candidates arrive in P7")

    # helpers ----------------------------------------------------------------------------------
    def _require_backend(self) -> Backend:
        if self.backend is None:
            raise RcpError("BACKEND_UNAVAILABLE", "no execution backend configured")
        return self.backend

    def _task(self, task_id: str | None) -> dict[str, Any]:
        task = self.store.get_task(task_id) if task_id else None
        if task is None:
            raise RcpError("TASK_NOT_FOUND", "no such task", task_id=task_id)
        return task

    def _view(self, task: dict[str, Any], duplicate: bool = False, detail: bool = False) -> dict[str, Any]:
        keys = ("task_id", "project_id", "role", "objective", "state", "state_reason", "review_state",
                "session_id", "title", "directory", "worktree", "branch", "base_commit", "deliverables",
                "pending_approvals", "error", "fallback_active", "created_at", "started_at", "deadline_at",
                "finished_at", "idempotency_key", "requester")
        out = {k: task.get(k) for k in keys}
        out["model"] = f"{task['model_provider']}/{task['model_id']}"
        out["write"] = bool(task["write"])
        out["routed_skills"] = [s["name"] for s in task["routed_skills"]]
        out["attached_skills"] = [s["id"] for s in task["attached_skills"]]
        out["backend"] = {k: (task.get("backend_identity") or {}).get(k) for k in ("version", "pid", "hostname")}
        out["session_ref"] = {"session_id": task["session_id"], "attach": ATTACH_HINT.format(session=task["session_id"])}
        if duplicate:
            out["duplicate"] = True
        if detail:
            out["turns"] = [{k: t[k] for k in ("message_id", "kind", "delivery", "requested_model", "accepted", "sent_at")}
                            for t in self.store.turns(task["task_id"])]
            out["model_usage"] = self.store.model_usage(task["task_id"])
            out["events"] = self.store.events(task["task_id"])
            out["artifacts"] = [a["artifact_id"] for a in self.store.list_artifacts(task_id=task["task_id"], limit=200)]
        return out
