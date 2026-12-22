"""Host configuration.

The real file lives outside Git at ``~/.config/research-control-plane/config.yaml``
(override with ``RCP_CONFIG``). ``config.example/config.yaml`` is the tracked template.
Every value has a safe default: execution is disabled and no project is enabled.
"""

from __future__ import annotations

import copy
import ipaddress
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import jsonschema
import yaml

from .errors import RcpError

DEFAULT_CONFIG_PATH = "~/.config/research-control-plane/config.yaml"

# Two roles cover the work: ``reader`` runs at the project root with edits denied; ``writer``
# gets its own worktree. ``shell`` is the effect applied to shell commands, which cannot be
# path-confined: readers deny them, writers must ask unless the host config allows them.
# The six plan-§3.3 names remain accepted as aliases so existing callers keep working.
DEFAULT_ROLES: dict[str, dict[str, Any]] = {
    "reader": {"write": False, "agent": "build", "shell": "deny"},
    "writer": {"write": True, "agent": "build", "shell": "ask"},
    "researcher": {"write": False, "agent": "build", "shell": "deny"},
    "implementer": {"write": True, "agent": "build", "shell": "ask"},
    "math-reviewer": {"write": False, "agent": "build", "shell": "deny"},
    "reproducibility-reviewer": {"write": True, "agent": "build", "shell": "ask"},
    "manuscript-editor": {"write": True, "agent": "build", "shell": "ask"},
    "publication": {"write": True, "agent": "build", "shell": "ask"},
}

DEFAULTS: dict[str, Any] = {
    "roots": ["~/projects/research"],
    "max_depth": 1,
    "skip_dirs": [".git", ".worktrees", ".agent", ".agent-runtime", "node_modules", ".venv", "build"],
    "state_dir": "~/.local/state/research-control-plane",
    "worktree_root": "~/projects/research/.worktrees/rcp",
    "shared_core": "~/projects/research/research-agent-workflows",
    "enable_execution": False,
    # true: any project with a valid manifest may run READ tasks without a host entry.
    # Write tasks always need a host entry with allow_write.
    "default_read_access": False,
    "task_wall_clock_hours": 24,
    "worktrees": {
        "retention_days": 2,   # sweep closes finished tasks' worktrees older than this
        "auto_sweep": False,   # true: every reconcile also sweeps (closing, never discarding)
    },
    "opencode": {
        "service_file": "~/.config/opencode/service.json",
        "username": "opencode",
        "base_url": None,
        "timeout_seconds": 30,
        "skill_snapshot_retries": 5,
        "skill_snapshot_delay_seconds": 0.5,
    },
    "models": {
        # Opus 5.5 through OpenCode's claude-agent provider: in OpenCode 2.6.5 only the
        # ``opus`` alias routes to it (see implementation-status.md). The local fallback is
        # host-specific and set in the untracked host config; no fallback by default.
        "default": "claude-agent/opus",
        "fallback": None,
        "allowed_providers": ["claude-agent", "openai"],
    },
    "roles": DEFAULT_ROLES,
    "projects": {},
    "build_profiles": {},
}


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict) and key not in ("projects",):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def expand(path: str | os.PathLike[str]) -> Path:
    return Path(os.path.expandvars(str(path))).expanduser()


def require_loopback(url: str) -> str:
    """The bridge only ever talks to OpenCode on loopback, never through the remote tunnel."""
    host = urlsplit(url).hostname or ""
    try:
        ok = ipaddress.ip_address(host).is_loopback
    except ValueError:
        ok = host == "localhost"
    if not ok or urlsplit(url).scheme != "http":
        raise RcpError("CONFIG_INVALID", "opencode.base_url must be an http loopback URL")
    return url.rstrip("/")


@dataclass
class Config:
    data: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    source: str | None = None

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> "Config":
        path = path or os.environ.get("RCP_CONFIG") or DEFAULT_CONFIG_PATH
        file = expand(path)
        raw: dict[str, Any] = {}
        if file.exists():
            loaded = yaml.safe_load(file.read_text(encoding="utf-8"))
            if loaded is not None and not isinstance(loaded, dict):
                raise RcpError("CONFIG_INVALID", f"{file} must contain a mapping")
            raw = loaded or {}
        cfg = cls(_merge(DEFAULTS, raw), str(file) if file.exists() else None)
        cfg.validate()
        return cfg

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Config":
        cfg = cls(_merge(DEFAULTS, raw))
        cfg.validate()
        return cfg

    def validate(self) -> None:
        d = self.data
        schema = json.loads((Path(__file__).parent / "schemas" / "config.schema.json").read_text())
        error = jsonschema.exceptions.best_match(jsonschema.Draft202012Validator(schema).iter_errors(d))
        if error is not None:
            where = "/".join(map(str, error.absolute_path)) or "<root>"
            raise RcpError("CONFIG_INVALID", f"{where}: {error.message}")
        if not isinstance(d["roots"], list) or not d["roots"]:
            raise RcpError("CONFIG_INVALID", "roots must be a non-empty list")
        if d["max_depth"] not in (1, 2):
            raise RcpError("CONFIG_INVALID", "max_depth must be 1 (flat root) or 2 (transition)")
        if d["opencode"].get("base_url"):
            require_loopback(d["opencode"]["base_url"])
        for name, role in d["roles"].items():
            if role.get("shell", "deny") not in ("allow", "ask", "deny"):
                raise RcpError("CONFIG_INVALID", f"role {name}: shell must be allow|ask|deny")
        for key in ("default", "fallback"):
            value = d["models"].get(key)
            if (key == "default" or value is not None) and "/" not in str(value):
                raise RcpError("CONFIG_INVALID", f"models.{key} must be provider/model")
        if float(d["worktrees"]["retention_days"]) < 0:
            raise RcpError("CONFIG_INVALID", "worktrees.retention_days must be >= 0")
        if float(d["task_wall_clock_hours"]) <= 0:
            raise RcpError("CONFIG_INVALID", "task_wall_clock_hours must be positive")

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    @property
    def roots(self) -> list[Path]:
        return [expand(r).resolve() for r in self.data["roots"]]

    @property
    def state_dir(self) -> Path:
        return expand(self.data["state_dir"])

    @property
    def db_path(self) -> Path:
        return self.state_dir / "tasks.db"

    @property
    def worktree_root(self) -> Path:
        return expand(self.data["worktree_root"])

    @property
    def shared_core(self) -> Path:
        return expand(self.data["shared_core"])

    def project_overlay(self, project_id: str) -> dict[str, Any] | None:
        return self.data["projects"].get(project_id)
