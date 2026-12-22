"""Authorization rules: path containment, project enablement, model policy, permissions."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .config import Config
from .errors import RcpError


def contained(path: str | Path, roots: Iterable[str | Path]) -> Path:
    """Resolve ``path`` (following symlinks) and require it to stay under one of ``roots``."""
    resolved = Path(path).expanduser().resolve()
    for root in roots:
        if resolved.is_relative_to(Path(root).expanduser().resolve()):
            return resolved
    raise RcpError("PATH_ESCAPE", "path resolves outside the approved roots", path=str(path))


def relative_inside(base: Path, relative: str) -> Path:
    """Join a caller-supplied relative path to ``base`` and reject escapes."""
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts or not relative.strip():
        raise RcpError("PATH_ESCAPE", "path must be relative and stay inside the task directory",
                       path=relative)
    return contained(base / rel, [base])


def parse_model(model: str) -> tuple[str, str]:
    provider, sep, model_id = model.partition("/")
    if not sep or not provider or not model_id:
        raise RcpError("INVALID_ARGUMENT", "model must be provider/model", model=model)
    return provider, model_id


def project_policy(config: Config, project_id: str, write: bool = False) -> dict[str, Any]:
    """A project without a classified host entry cannot run tasks, except READ tasks when
    ``default_read_access`` is on (the manifest itself must still validate)."""
    overlay = config.project_overlay(project_id)
    if not overlay and not write and config["default_read_access"]:
        return {"classification": "unclassified", "allow_write": False, "default_read_access": True}
    if not overlay or overlay.get("classification", "unclassified") == "unclassified":
        raise RcpError("PROJECT_NOT_ENABLED",
                       "project has no classified entry in the host config", project_id=project_id)
    return overlay


def allowed_providers(config: Config, overlay: dict[str, Any]) -> list[str]:
    """Global allowlist intersected with the project's own list (if it narrows it)."""
    global_allowed = list(config["models"]["allowed_providers"])
    narrowed = overlay.get("allowed_providers")
    if narrowed is None:
        return global_allowed
    return [p for p in global_allowed if p in narrowed]


def choose_model(config: Config, overlay: dict[str, Any], requested: str | None) -> tuple[str, str]:
    model = requested or overlay.get("default_model") or config["models"]["default"]
    provider, model_id = parse_model(model)
    if provider not in allowed_providers(config, overlay):
        raise RcpError("PROVIDER_NOT_ALLOWED", "provider is not approved for this project",
                       provider=provider, project_allowed=allowed_providers(config, overlay))
    return provider, model_id


def fallback_model(config: Config, overlay: dict[str, Any]) -> tuple[str, str] | None:
    if not config["models"].get("fallback"):
        return None
    provider, model_id = parse_model(config["models"]["fallback"])
    if provider not in allowed_providers(config, overlay):
        return None
    return provider, model_id


def role_settings(config: Config, role: str) -> dict[str, Any]:
    roles = config["roles"]
    if role not in roles:
        raise RcpError("ROLE_UNKNOWN", "unknown role", role=role, known=sorted(roles))
    return roles[role]


# Secrets that a session must never read even inside the project tree.
SECRET_GLOBS = ["*.env", "*.env.*", "*/.ssh/*", "*/.config/opencode/*", "*id_rsa*", "*id_ed25519*",
                "*/.netrc", "*/.git-credentials"]


# Tools a research session may use. Everything else (including the code-mode catalog:
# opencode_session_create/prompt/move, worktree_create, automation_*, browse_*, generate_*)
# is denied. A denylist is not enough: denying ``execute`` alone made OpenCode 2.6.5 expose
# the whole catalog as 50 direct tools (seen in the P2 pilot).
ALLOWED_TOOLS = ["read", "glob", "grep", "list", "skill", "question", "webfetch", "websearch",
                 "todowrite", "todoread", "execute"]


def permission_ruleset(directory: str, write: bool, shell: str) -> list[dict[str, str]]:
    """OpenCode Permission.Ruleset layered on top of the agent's own rules (fail closed).

    OpenCode evaluates rules in order and the LAST matching rule wins, and a rule whose
    resource is ``*`` discards earlier matches (2.6.5 source), so the ruleset starts by
    denying every action and then allows the research toolset. Code-mode catalog tools are
    filtered by the same policy, so denied tools disappear from both surfaces.

    ``edit`` resources are paths RELATIVE to the session location (the task worktree) when
    the target is inside the location or the OpenCode project directory; anything else is
    an absolute path that additionally needs ``external_directory`` (2.6.5
    FileAccess.resolve; live: an absolute ``<worktree>/*`` allow never matched). Because a
    worktree's project directory can be the primary checkout, ``../`` paths are denied
    explicitly so edits cannot climb out. ``external_directory`` and ``subagent`` stay
    denied by the initial rule.
    """
    del directory  # the session location itself is the confinement boundary
    rules = [{"action": "*", "resource": "*", "effect": "deny"}]
    rules += [{"action": a, "resource": "*", "effect": "allow"} for a in ALLOWED_TOOLS]
    rules.append({"action": "shell", "resource": "*", "effect": shell})
    if write:
        rules += [
            {"action": "edit", "resource": "*", "effect": "allow"},
            {"action": "edit", "resource": "../*", "effect": "deny"},
            {"action": "edit", "resource": "..", "effect": "deny"},
            {"action": "edit", "resource": "/*", "effect": "deny"},
            {"action": "edit", "resource": ".git", "effect": "deny"},
            {"action": "edit", "resource": ".git/*", "effect": "deny"},
        ]
    rules.extend({"action": "read", "resource": g, "effect": "deny"} for g in SECRET_GLOBS)
    return rules
