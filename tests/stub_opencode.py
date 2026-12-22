"""Schema-enforcing stub of the OpenCode 2.6.5 HTTP API subset used by the control plane.

Every request body and every response body is validated against the pinned OpenAPI document
(``tests/contract/opencode-2.6.5-openapi.json``, fetched from the live server). A contract
violation is returned as HTTP 599 and recorded in ``stub.violations`` so tests fail loudly.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jsonschema

CONTRACT = Path(__file__).parent / "contract"
OPENAPI = json.loads((CONTRACT / "opencode-2.6.5-openapi.json").read_text())
MODELS = json.loads((CONTRACT / "models.json").read_text())


def _schema(fragment: dict[str, Any]) -> dict[str, Any]:
    return {**fragment, "components": OPENAPI["components"]}


def request_schema(method: str, template: str) -> dict[str, Any] | None:
    op = OPENAPI["paths"][template][method]
    body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
    return _schema(body) if body else None


def response_schema(method: str, template: str, status: int) -> dict[str, Any] | None:
    op = OPENAPI["paths"][template][method]
    content = op["responses"].get(str(status), {}).get("content", {}).get("application/json")
    return _schema(content["schema"]) if content else None


ROUTES = [
    ("get", "/api/info"), ("get", "/api/session"), ("post", "/api/session"), ("get", "/api/session/active"),
    ("get", "/api/session/{sessionID}"), ("patch", "/api/session/{sessionID}"),
    ("delete", "/api/session/{sessionID}"), ("post", "/api/session/{sessionID}/prompt"),
    ("post", "/api/session/{sessionID}/model"), ("post", "/api/session/{sessionID}/interrupt"),
    ("get", "/api/session/{sessionID}/permission"), ("get", "/api/session/{sessionID}/message"),
    ("get", "/api/session/{sessionID}/inbox"), ("get", "/api/session/{sessionID}/form"),
    ("get", "/api/skill"), ("get", "/api/model"), ("get", "/api/location"), ("get", "/api/project"),
    ("post", "/api/session/{sessionID}/fork"), ("post", "/api/session/{sessionID}/move"),
    ("post", "/api/session/{sessionID}/agent"),
]


def match(method: str, path: str) -> tuple[str, dict[str, str]] | None:
    parts = path.rstrip("/").split("/")
    for m, template in ROUTES:
        tparts = template.split("/")
        if m != method or len(tparts) != len(parts):
            continue
        params = {}
        for t, p in zip(tparts, parts):
            if t.startswith("{"):
                params[t[1:-1]] = p
            elif t != p:
                break
        else:
            return template, params
    return None


def now_ms() -> float:
    return float(int(time.time() * 1000))


class StubOpenCode:
    def __init__(self, password: str = "stub-password", pid: int = 4242):
        self.password = password
        self.pid = pid
        self.sessions: dict[str, dict[str, Any]] = {}
        self.inbox: dict[str, dict[str, Any]] = {}  # message id -> inbox item
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.active: set[str] = set()
        self.permissions: dict[str, list[dict[str, Any]]] = {}
        self.skills: dict[str, list[dict[str, Any]]] = {}
        self.forms: dict[str, list[dict[str, Any]]] = {}
        self.skill_queries: dict[str, int] = {}
        self.projects: dict[str, dict[str, Any]] = {}  # canonical directory -> Project
        self.auto_complete = True
        self.fail_models: set[str] = set()  # provider/model refs that fail with a provider error
        self.fail_mode = "assistant"  # or "idle": failure before any output (provider.no-route)
        self.calls: list[tuple[str, str, Any]] = []
        self.violations: list[str] = []
        self.down = False
        self._server: ThreadingHTTPServer | None = None
        self.lock = threading.RLock()

    # control ---------------------------------------------------------------------------------
    @property
    def url(self) -> str:
        assert self._server
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self) -> "StubOpenCode":
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _go(self, method: str) -> None:
                stub._handle(self, method)

            def do_GET(self) -> None: self._go("get")
            def do_POST(self) -> None: self._go("post")
            def do_PATCH(self) -> None: self._go("patch")
            def do_DELETE(self) -> None: self._go("delete")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def restart(self) -> None:
        """Simulate a backend restart: new pid, nothing running, sessions persist."""
        self.pid += 1
        self.active.clear()

    def finish(self, session_id: str, outcome: str = "succeeded", error: dict[str, Any] | None = None,
               text: str | None = None) -> None:
        with self.lock:
            s = self.sessions[session_id]
            self.active.discard(session_id)
            s["time"]["idle"] = now_ms() + 1
            s["time"]["updated"] = s["time"]["idle"]
            s["outcome"] = outcome
            msg: dict[str, Any] = {"id": "msg_a" + str(len(self.messages[session_id])) + session_id[-6:],
                                   "time": {"created": now_ms(), "completed": now_ms()}, "type": "assistant",
                                   "agent": s.get("agent", "build"), "model": dict(s["model"]),
                                   "content": [{"type": "text", "text": text}] if text else [],
                                   "finish": "error" if error else "stop"}
            if error:
                msg["error"] = error
            if error and self.fail_mode == "idle":
                self.messages[session_id].append({"id": "msg_i" + str(len(self.messages[session_id])) + session_id[-6:],
                                                  "time": {"created": now_ms()}, "type": "idle",
                                                  "outcome": "failed", "error": error})
                return
            self.messages[session_id].append(msg)

    def human_session(self, directory: str, text: str = "please look at eq. 3", reply: str = "eq. 3 is fine",
                      permissions: list[dict[str, str]] | None = None) -> str:
        """A session John started himself in the TUI (no rcp metadata), with one exchange."""
        with self.lock:
            sid = f"ses_human{len(self.sessions):018d}"
            self.sessions[sid] = {"id": sid, "projectID": "stub-project", "cost": 0,
                                  "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
                                  "time": {"created": now_ms(), "updated": now_ms()}, "title": "my own session",
                                  "agent": "build", "model": {"providerID": "openai", "id": "gpt-6.1-sol"},
                                  "permissions": permissions or [{"action": "*", "resource": "*", "effect": "allow"}],
                                  "location": {"directory": directory}}
            self.messages[sid] = [{"id": f"msg_hu{len(self.messages):020d}", "time": {"created": now_ms()},
                                   "type": "user", "text": text}]
            self.finish(sid, text=reply)
            return sid

    def ask_permission(self, session_id: str, action: str = "shell", resource: str = "rm -rf x") -> None:
        self.permissions.setdefault(session_id, []).append(
            {"id": f"per_{len(self.permissions[session_id])}", "sessionID": session_id, "action": action,
             "resources": [resource]})

    def ask_question(self, session_id: str, title: str = "Which file?") -> None:
        self.forms.setdefault(session_id, []).append(
            {"id": f"frm_{len(self.forms[session_id])}", "sessionID": session_id, "title": "Questions",
             "metadata": {"kind": "question"}, "fields": [{"key": "q0", "title": title, "type": "string"}]})

    # request handling ------------------------------------------------------------------------
    def _reply(self, h: BaseHTTPRequestHandler, method: str, template: str | None, status: int, body: Any) -> None:
        if template and body is not None:
            schema = response_schema(method, template, status)
            if schema:
                try:
                    jsonschema.validate(body, schema, cls=jsonschema.Draft202012Validator)
                except jsonschema.ValidationError as exc:
                    self.violations.append(f"response {method} {template}: {exc.message}")
                    status, body = 599, {"violation": exc.message}
        data = b"" if body is None else json.dumps(body).encode()
        h.send_response(status)
        if data:
            h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _handle(self, h: BaseHTTPRequestHandler, method: str) -> None:
        if self.down:
            h.connection.close()
            return
        url = urlsplit(h.path)
        expected = "Basic " + base64.b64encode(f"opencode:{self.password}".encode()).decode()
        if h.headers.get("Authorization") != expected:
            return self._reply(h, method, None, 401, {"_tag": "UnauthorizedError", "message": "unauthorized"})
        found = match(method, url.path)
        if not found:
            return self._reply(h, method, None, 404, {"message": "no route"})
        template, params = found
        length = int(h.headers.get("Content-Length") or 0)
        body = json.loads(h.rfile.read(length)) if length else None
        schema = request_schema(method, template)
        if schema and body is not None:
            try:
                jsonschema.validate(body, schema, cls=jsonschema.Draft202012Validator)
            except jsonschema.ValidationError as exc:
                self.violations.append(f"request {method} {template}: {exc.message}")
                return self._reply(h, method, None, 400, {"_tag": "InvalidRequestError", "message": exc.message})
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        self.calls.append((method, url.path, body))
        with self.lock:
            status, out = self._dispatch(method, template, params, body, query)
        self._reply(h, method, template, status, out)

    def _session_or_404(self, sid: str):
        if sid not in self.sessions:
            return 404, {"_tag": "SessionNotFoundError", "sessionID": sid, "message": "not found"}
        return None

    def _dispatch(self, method, template, p, body, q):
        sid = p.get("sessionID")
        if template == "/api/info":
            return 200, {"version": "2.6.5", "pid": self.pid, "hostname": "stub", "urls": [], "paths": {"tmp": "/tmp"}}
        if template == "/api/model":
            return 200, {"location": {"directory": "/"}, "data": MODELS}
        if template == "/api/project":
            return 200, list(self.projects.values())
        if template == "/api/location":
            directory = q.get("location[directory]", "/")
            if directory not in self.projects:
                t = int(now_ms())
                self.projects[directory] = {"id": "prj" + str(len(self.projects)), "canonical": directory,
                                            "time": {"created": t, "updated": t, "active": t}, "sandboxes": []}
            proj = self.projects[directory]
            return 200, {"directory": directory, "project": {"id": proj["id"], "directory": directory,
                                                             "canonical": directory}}
        if template == "/api/skill":
            directory = q.get("location[directory]", "/")
            self.skill_queries[directory] = self.skill_queries.get(directory, 0) + 1
            data = [] if self.skill_queries[directory] == 1 else self.skills.get(directory, [])
            return 200, {"location": {"directory": directory}, "data": data}
        if template == "/api/session/active":
            return 200, {"data": {s: {"type": "running"} for s in sorted(self.active)}}
        if template == "/api/session" and method == "get":
            rows = list(self.sessions.values())
            if q.get("directory"):
                rows = [s for s in rows if s["location"]["directory"] == q["directory"]]
            if q.get("project"):
                canon = {p["id"]: c for c, p in self.projects.items()}.get(q["project"])
                rows = [s for s in rows if canon and s["location"]["directory"] == canon]
            return 200, {"data": rows, "cursor": {}}
        if template == "/api/session" and method == "post":
            new_id = body.get("id") or f"ses_stub{len(self.sessions):020d}"
            if new_id in self.sessions:
                return 200, {"data": self.sessions[new_id]}
            info = {"id": new_id, "projectID": "stub-project", "cost": 0,
                    "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
                    "time": {"created": now_ms(), "updated": now_ms()},
                    "location": body.get("location") or {"directory": "/"}}
            for key in ("title", "agent", "model", "metadata", "permissions"):
                if body.get(key) is not None:
                    info[key] = body[key]
            self.sessions[new_id] = info
            self.messages[new_id] = []
            return 200, {"data": info}
        missing = self._session_or_404(sid)
        if missing:
            return missing
        s = self.sessions[sid]
        if template == "/api/session/{sessionID}" and method == "get":
            return 200, {"data": s}
        if template == "/api/session/{sessionID}" and method == "patch":
            for key, value in body.items():
                if key == "archived":
                    s["time"]["archived"] = now_ms() if value else None
                elif value is not None:
                    s[key] = value
            return 204, None
        if template == "/api/session/{sessionID}" and method == "delete":
            del self.sessions[sid]
            return 204, None
        if template == "/api/session/{sessionID}/prompt":
            mid = body.get("id")
            if mid and mid in self.inbox:
                item = self.inbox[mid]
                if item["sessionID"] != sid:
                    return 409, {"_tag": "ConflictError", "message": "id used in another session"}
                return 200, {"data": item}
            mid = mid or f"msg_stub{len(self.inbox):020d}"
            payload = {"text": body["text"]}
            if body.get("skills"):
                payload["skills"] = [{"id": x["id"], "name": x["id"]} for x in body["skills"]]
            if body.get("metadata"):
                payload["metadata"] = body["metadata"]
            item = {"id": mid, "sessionID": sid, "time": {"created": now_ms()}, "type": "user",
                    "payload": payload, "delivery": body.get("delivery") or "steer"}
            self.inbox[mid] = item
            s["time"]["busy"] = now_ms()
            self.active.add(sid)
            model_ref = f"{s['model']['providerID']}/{s['model']['id']}"
            if model_ref in self.fail_models:
                self.finish(sid, "failed", {"type": "ProviderError", "message": "overloaded", "status": 529})
            elif self.auto_complete:
                self.finish(sid, "succeeded")
            return 200, {"data": item}
        if template == "/api/session/{sessionID}/model":
            s["model"] = body["model"]
            return 204, None
        if template == "/api/session/{sessionID}/agent":
            s["agent"] = body["agent"]
            return 204, None
        if template == "/api/session/{sessionID}/move":
            s["location"] = {"directory": body["directory"]}
            return 204, None
        if template == "/api/session/{sessionID}/fork":
            if not self.messages[sid]:
                return 400, {"_tag": "InvalidRequestError", "message": f"Cannot fork empty session: {sid}"}
            new_id = f"ses_fork{len(self.sessions):019d}"
            info = json.loads(json.dumps(s))  # inherits location, model, metadata, permissions
            info.update(id=new_id, time={"created": now_ms(), "updated": now_ms()},
                        title=(s.get("title") or "") + " (fork #1)",
                        fork={"sessionID": sid, "boundary": {"type": "through", "messageID": self.messages[sid][-1]["id"]}})
            info.pop("outcome", None)
            info.pop("parentID", None)
            self.sessions[new_id] = info
            self.messages[new_id] = json.loads(json.dumps(self.messages[sid]))
            return 200, {"data": info}
        if template == "/api/session/{sessionID}/interrupt":
            was = sid in self.active
            if was:
                self.active.discard(sid)
                s["outcome"] = "interrupted"
                s["time"]["idle"] = now_ms() + 1
            return 200, {"interrupted": was}
        if template == "/api/session/{sessionID}/permission":
            return 200, {"data": self.permissions.get(sid, [])}
        if template == "/api/session/{sessionID}/form":
            return 200, {"data": self.forms.get(sid, [])}
        if template == "/api/session/{sessionID}/inbox":
            return 200, {"data": []}
        if template == "/api/session/{sessionID}/message":
            return 200, {"data": list(reversed(self.messages[sid])), "cursor": {}}
        return 404, {"message": "unhandled"}
