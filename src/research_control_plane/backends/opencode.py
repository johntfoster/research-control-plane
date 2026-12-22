"""Adapter for the shared OpenCode 2.6.5 server's HTTP API (loopback only).

Credentials come from OpenCode's own ``service.json`` at call time; the password is never
logged, returned, or stored. Every response is unwrapped from OpenCode's ``{"data": ...}``
envelope. Request/response shapes follow the server's ``/openapi.json`` (a copy is pinned in
``tests/contract`` and enforced by the stub server used in tests).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from ..config import expand, require_loopback
from ..errors import RcpError

SESSION_PREFIX = "ses_rcp"  # Session.ID pattern ^ses (live schema)
MESSAGE_PREFIX = "msg_rcp"  # Session.Message.ID pattern ^msg_ (live schema)


def derive_session_id(idempotency_key: str) -> str:
    return SESSION_PREFIX + hashlib.sha256(("session\0" + idempotency_key).encode()).hexdigest()[:23]


def derive_message_id(scope: str, key: str) -> str:
    return MESSAGE_PREFIX + hashlib.sha256(("message\0" + scope + "\0" + key).encode()).hexdigest()[:23]


def discover_loopback_url() -> tuple[str, int]:
    """Find the single OpenCode server listening on loopback that THIS user owns.

    Other local accounts run their own servers on loopback; owner uid filters them out.
    """
    out = subprocess.run(["ss", "-Hltnp"], capture_output=True, text=True, check=False).stdout
    found = []
    for line in out.splitlines():
        match = re.search(r"(127\.0\.0\.1|\[::1\]):(\d+)\s.*\"opencode\",pid=(\d+)", line)
        if not match:
            continue
        try:
            owner = Path(f"/proc/{match[3]}").stat().st_uid
        except OSError:
            continue
        if owner == os.getuid():
            found.append((match[2], int(match[3])))
    if len(found) != 1:
        raise RcpError("BACKEND_UNAVAILABLE",
                       "could not identify exactly one owned loopback OpenCode server; set opencode.base_url",
                       candidates=len(found))
    port, pid = found[0]
    return f"http://127.0.0.1:{port}", pid


class OpenCodeBackend:
    def __init__(self, settings: dict[str, Any], transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self._transport = transport
        self._client: httpx.Client | None = None
        self.base_url: str | None = None
        self.socket_pid: int | None = None

    # connection ----------------------------------------------------------------------------
    def _password(self) -> str:
        file = expand(self.settings.get("service_file", "~/.config/opencode/service.json"))
        try:
            return str(json.loads(file.read_text(encoding="utf-8"))["password"])
        except (OSError, ValueError, KeyError):
            raise RcpError("BACKEND_UNAVAILABLE", "OpenCode service credentials are unreadable") from None

    def client(self) -> httpx.Client:
        if self._client is None:
            if self.settings.get("base_url"):
                self.base_url = require_loopback(self.settings["base_url"])
            else:
                self.base_url, self.socket_pid = discover_loopback_url()
            self._client = httpx.Client(
                base_url=self.base_url,
                auth=(self.settings.get("username", "opencode"), self._password()),
                timeout=float(self.settings.get("timeout_seconds", 30)),
                trust_env=False,  # never route loopback calls through a proxy
                transport=self._transport,
            )
        return self._client

    def reset(self) -> None:
        if self._client is not None:
            self._client.close()
        self._client = None

    def request(self, method: str, path: str, *, json_body: Any = None, params: Any = None,
                unwrap: bool = True) -> Any:
        try:
            response = self.client().request(method, path, json=json_body, params=params)
        except httpx.TransportError:
            self.reset()
            raise RcpError("BACKEND_UNAVAILABLE", "OpenCode server unreachable; reconcile before retry",
                           path=path) from None
        if response.status_code == 401:
            raise RcpError("BACKEND_UNAVAILABLE", "OpenCode rejected the service credentials")
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            tag = body.get("_tag") if isinstance(body, dict) else None
            message = body.get("message") if isinstance(body, dict) else None
            code = "IDEMPOTENCY_CONFLICT" if response.status_code == 409 else "BACKEND_ERROR"
            raise RcpError(code, message or f"OpenCode returned HTTP {response.status_code}",
                           status=response.status_code, tag=tag, path=path)
        if not response.content:
            return None
        data = response.json()
        if unwrap and isinstance(data, dict) and "data" in data:
            return data["data"]
        return data

    # identity --------------------------------------------------------------------------------
    def identity(self) -> dict[str, Any]:
        info = self.request("GET", "/api/info", unwrap=False)
        identity = {"version": info.get("version"), "pid": info.get("pid"), "hostname": info.get("hostname"),
                    "base_url": self.base_url}
        if self.socket_pid is not None and info.get("pid") != self.socket_pid:
            raise RcpError("BACKEND_IDENTITY_MISMATCH", "loopback socket owner differs from /api/info pid")
        return identity

    # sessions --------------------------------------------------------------------------------
    def create_session(self, *, session_id: str, title: str, directory: str, agent: str,
                       provider: str, model: str, metadata: dict[str, Any],
                       permissions: list[dict[str, str]]) -> dict[str, Any]:
        body = {"id": session_id, "title": title, "location": {"directory": directory}, "agent": agent,
                "model": {"providerID": provider, "id": model}, "metadata": metadata,
                "permissions": permissions}
        return self.request("POST", "/api/session", json_body=body)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        try:
            return self.request("GET", f"/api/session/{session_id}")
        except RcpError as exc:
            if exc.details.get("status") == 404:
                return None
            raise

    def list_sessions(self, **params: Any) -> list[dict[str, Any]]:
        return self.request("GET", "/api/session", params={k: str(v) for k, v in params.items()}) or []

    def fork_session(self, session_id: str) -> dict[str, Any]:
        """Copy a session's full history into a new, unlinked session (no parentID, so the
        copy never wakes the original). The copy inherits the original's location, model,
        metadata and permissions; callers must replace the permissions before prompting."""
        return self.request("POST", f"/api/session/{session_id}/fork", json_body={})

    def move_session(self, session_id: str, directory: str) -> None:
        self.request("POST", f"/api/session/{session_id}/move", json_body={"directory": directory})

    def set_agent(self, session_id: str, agent: str) -> None:
        self.request("POST", f"/api/session/{session_id}/agent", json_body={"agent": agent})

    def active_sessions(self) -> set[str]:
        return set((self.request("GET", "/api/session/active") or {}).keys())

    def inbox(self, session_id: str) -> list[dict[str, Any]]:
        """Items accepted but not yet delivered to the agent (e.g. queued follow-ups)."""
        return self.request("GET", f"/api/session/{session_id}/inbox") or []

    def pending_permissions(self, session_id: str) -> list[dict[str, Any]]:
        """Pending permission requests plus pending forms (e.g. the agent's question tool):
        both block the session until a human answers."""
        perms = self.request("GET", f"/api/session/{session_id}/permission") or []
        forms = self.request("GET", f"/api/session/{session_id}/form") or []
        return perms + [{"id": f.get("id"), "action": "form:" + str((f.get("metadata") or {}).get("kind", "form")),
                         "resources": [str(x.get("title")) for x in f.get("fields", [])],
                         "message": f.get("title")} for f in forms]

    def prompt(self, session_id: str, *, message_id: str, text: str, delivery: str = "steer",
               skills: list[dict[str, str]] | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if delivery not in ("steer", "queue"):
            raise RcpError("INVALID_ARGUMENT", "delivery must be steer or queue")
        body: dict[str, Any] = {"id": message_id, "text": text, "delivery": delivery}
        if skills:
            body["skills"] = [{"id": s["id"]} for s in skills]
        if metadata:
            body["metadata"] = metadata
        return self.request("POST", f"/api/session/{session_id}/prompt", json_body=body)

    def set_model(self, session_id: str, provider: str, model: str) -> None:
        self.request("POST", f"/api/session/{session_id}/model",
                     json_body={"model": {"providerID": provider, "id": model}})

    def interrupt(self, session_id: str) -> bool:
        result = self.request("POST", f"/api/session/{session_id}/interrupt")
        return bool((result or {}).get("interrupted"))

    def messages(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return self.request("GET", f"/api/session/{session_id}/message",
                            params={"limit": str(limit), "order": "desc"}) or []

    def update_session(self, session_id: str, **fields: Any) -> None:
        self.request("PATCH", f"/api/session/{session_id}", json_body=fields)

    def delete_session(self, session_id: str) -> None:
        self.request("DELETE", f"/api/session/{session_id}")

    # projects --------------------------------------------------------------------------------
    def list_backend_projects(self) -> list[dict[str, Any]]:
        """Projects OpenCode knows (shown in its project menu); archived ones excluded."""
        data = self.request("GET", "/api/project", unwrap=False) or []
        return [{"id": p.get("id"), "canonical": p.get("canonical")} for p in data]

    def ensure_project(self, directory: str) -> dict[str, Any]:
        """Resolve ``directory`` as a location; OpenCode registers a Git checkout as a project.

        This is the same call its clients make when a folder is opened. It reads only; nothing
        in the checkout changes.
        """
        info = self.request("GET", "/api/location", params={"location[directory]": directory},
                            unwrap=False) or {}
        project = info.get("project") or {}
        return {"directory": info.get("directory"), "project_id": project.get("id"),
                "canonical": project.get("canonical")}

    # catalog ---------------------------------------------------------------------------------
    def list_skills(self, directory: str) -> list[dict[str, Any]]:
        """Skills OpenCode registered for ``directory``.

        The first query for a location returns an empty snapshot while OpenCode initialises
        the location (observed on 2.6.5), so retry briefly before trusting an empty list.
        """
        params = {"location[directory]": directory}
        tries = int(self.settings.get("skill_snapshot_retries", 5))
        delay = float(self.settings.get("skill_snapshot_delay_seconds", 0.5))
        data: list[dict[str, Any]] = []
        for attempt in range(max(1, tries)):
            data = self.request("GET", "/api/skill", params=params) or []
            if data:
                break
            time.sleep(min(delay * (attempt + 1), 2.0))
        return [{"id": s.get("id"), "name": s.get("name"), "path": s.get("path")} for s in data]

    def list_models(self) -> list[dict[str, Any]]:
        # Model.Info may embed provider settings (including API keys): keep descriptive fields only.
        keep = ("id", "providerID", "name", "family", "status", "enabled")
        return [{k: m.get(k) for k in keep} for m in self.request("GET", "/api/model") or []]


def session_backend_state(info: dict[str, Any] | None, active: bool, permissions: list[dict[str, Any]],
                          last_sent_ms: float | None, inbox_count: int = 0) -> tuple[str, str | None]:
    """Map raw OpenCode session facts to a backend state (handoff §6.1 vocabulary).

    Returns one of: missing, waiting_for_approval, running, pending, turn_succeeded,
    turn_failed, interrupted, idle, archived.
    """
    if info is None:
        return "missing", "session not found on the server"
    times = info.get("time") or {}
    if times.get("archived"):
        return "archived", "session archived outside the control plane"
    if permissions:
        return "waiting_for_approval", f"{len(permissions)} pending permission request(s)"
    if active:
        return "running", None
    if inbox_count:
        return "pending", f"{inbox_count} undelivered inbox item(s)"
    idle = times.get("idle")
    if last_sent_ms is not None and (idle is None or idle < last_sent_ms):
        # The latest message is accepted but no execution has finished since it was sent.
        return "pending", "message accepted, execution not finished"
    outcome = info.get("outcome")
    if outcome == "succeeded":
        return "turn_succeeded", None
    if outcome == "failed":
        return "turn_failed", None
    if outcome == "interrupted":
        return "interrupted", None
    return "idle", None
