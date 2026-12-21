"""``rcp`` command line. Output is JSON; errors are ``{"error": {...}}`` with exit code 2."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .app import build_service
from .config import Config
from .errors import RcpError


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, default=str))


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rcp", description="Research control plane")
    p.add_argument("--config", help="host config (default ~/.config/research-control-plane/config.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("projects", help="list projects")
    for name in ("project", "status"):
        sub.add_parser(name).add_argument("project_id")
    sub.add_parser("layout", help="flat-root layout report")
    r = sub.add_parser("route", help="routed skills/profiles for an objective")
    r.add_argument("project_id")
    r.add_argument("objective")
    b = sub.add_parser("profile", help="resolve a named build profile (no execution)")
    b.add_argument("project_id")
    b.add_argument("profile")
    b.add_argument("--task")
    sub.add_parser("models", help="model policy against the live server")
    sub.add_parser("backend", help="backend identity")
    s = sub.add_parser("start", help="start (or idempotently re-attach to) a task")
    s.add_argument("project_id")
    s.add_argument("objective")
    s.add_argument("--role", required=True)
    s.add_argument("--key", required=True, help="idempotency key")
    s.add_argument("--model")
    s.add_argument("--deliverable", action="append", default=[])
    s.add_argument("--requester", default="cli")
    t = sub.add_parser("task")
    t.add_argument("task_id")
    t.add_argument("--no-refresh", action="store_true")
    ts = sub.add_parser("tasks")
    ts.add_argument("--project")
    ts.add_argument("--state")
    m = sub.add_parser("send", help="follow-up message")
    m.add_argument("task_id")
    m.add_argument("message")
    m.add_argument("--key", required=True)
    m.add_argument("--mode", choices=["steer", "queue"], default="queue")
    c = sub.add_parser("cancel")
    c.add_argument("task_id")
    c.add_argument("--reason")
    sub.add_parser("reconcile", help="reconcile every non-terminal task")
    os_ = sub.add_parser("opencode-sync", help="register every project in OpenCode's project menu")
    os_.add_argument("--dry-run", action="store_true")
    a = sub.add_parser("artifacts")
    a.add_argument("--project")
    a.add_argument("--task")
    ra = sub.add_parser("register-artifact")
    ra.add_argument("task_id")
    ra.add_argument("kind")
    ra.add_argument("relative_path")
    ra.add_argument("--title")
    ra.add_argument("--build-profile")
    ra.add_argument("--delivery-url", help="Operator-managed tailnet HTTPS URL")
    ra.add_argument("--link", action="append", default=[], help="relation=artifact_id")
    return p


def run(args: argparse.Namespace) -> Any:
    config = Config.load(args.config)
    svc = build_service(config)
    match args.cmd:
        case "projects": return svc.list_projects()
        case "project": return svc.get_project(args.project_id)
        case "status": return svc.get_project_status(args.project_id)
        case "layout": return svc.layout()
        case "route": return svc.route(args.project_id, args.objective)
        case "profile": return svc.resolve_build_profile(args.project_id, args.profile, args.task)
        case "models": return svc.model_policy()
        case "backend": return svc.backend.identity()
        case "start":
            return svc.start_project_task(args.project_id, args.objective, args.role, args.key, args.model,
                                          args.deliverable, args.requester)
        case "task": return svc.get_task_status(args.task_id, refresh=not args.no_refresh)
        case "tasks": return svc.list_tasks(args.project, args.state)
        case "send": return svc.send_task_message(args.task_id, args.message, args.key, args.mode)
        case "cancel": return svc.cancel_task(args.task_id, args.reason)
        case "reconcile": return svc.reconcile_all()
        case "opencode-sync": return svc.sync_backend_projects(args.dry_run)
        case "artifacts": return svc.list_artifacts(args.project, args.task)
        case "register-artifact":
            links = dict(item.split("=", 1) for item in args.link)
            return svc.register_artifact(args.task_id, {"kind": args.kind, "relative_path": args.relative_path,
                                                        "title": args.title, "build_profile": args.build_profile,
                                                        "links": links, "delivery_url": args.delivery_url})
    raise RcpError("INVALID_ARGUMENT", f"unknown command {args.cmd}")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        _print(run(args))
        return 0
    except RcpError as exc:
        _print({"error": exc.as_dict()})
        return 2


if __name__ == "__main__":
    sys.exit(main())
