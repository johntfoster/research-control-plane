"""Data-only port of ``research-agent-workflows/tools/agentctl route``.

agentctl is never imported or executed: we read the project's ``agent-profile.json`` and
skill front matter and reproduce its selection rules exactly:

* catalog = pinned shared core ``<workflow.path>/skills`` then ``agent_local/skills``;
  a name present in both is an error (agentctl refuses shadowing);
* the project's explicit routes win (first match; ``all`` terms AND at least one ``any`` term,
  case-insensitive substring); a route naming an unavailable skill is an error;
* otherwise the shared core's routes apply if every profile they name exists locally;
* otherwise lexical scoring over name and description words with cutoff max(2, best-1),
  and profiles matched by trigger substring or exact/trailing-* skill pattern.

``route`` returns skills and profile names only; like ``agentctl route`` it does not expand
profile skill globs (that is ``agentctl activate --profile``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

from .errors import RcpError
from .policy import contained

WORD_RE = re.compile(r"[a-z0-9][a-z0-9+_.-]*")
LOCAL_SKILLS_DIR = Path("agent_local/skills")


def _fail(message: str, **details: Any) -> RcpError:
    return RcpError("INVALID_PROFILE", message, **details)


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise _fail(f"missing configuration: {path}") from exc
    except json.JSONDecodeError as exc:
        raise _fail(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise _fail(f"configuration must be a JSON object: {path}")
    return value


def relative_path(value: str, label: str) -> Path:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise _fail(f"{label} must be a repository-relative path: {value}")
    return path


def load_profile(root: Path, requested: str = "agent-profile.json") -> dict[str, Any]:
    path = contained(root / relative_path(requested, "manifest"), [root])
    manifest = read_json(path)
    if manifest.get("version") != 1 or not isinstance(manifest.get("profiles"), dict):
        raise _fail(f"unsupported dependency manifest schema: {path}")
    return manifest


def scalar_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end < 0:
        return {}
    values: dict[str, str] = {}
    for line in text[4:end].splitlines():
        match = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*?)\s*$", line)
        if not match:
            continue
        value = match.group(2).strip().strip("'\"")
        if value:
            values[match.group(1).lower()] = value
    return values


def skills(root: Path, core_root: Path) -> list[dict[str, str]]:
    bases: list[tuple[Path, str]] = [(core_root / "skills", "shared")]
    local = root / LOCAL_SKILLS_DIR
    if local.is_dir():
        bases.append((local, "local"))
    found: list[dict[str, str]] = []
    names: set[str] = set()
    for base, origin in bases:
        if not base.is_dir():
            continue
        for skill_file in sorted(base.glob("*/SKILL.md")):
            contained(skill_file, [root])
            metadata = scalar_frontmatter(skill_file.read_text(encoding="utf-8"))
            name = metadata.get("name", skill_file.parent.name)
            if name in names:
                raise _fail(f"duplicate skill {name!r}; rename the local skill instead of shadowing shared core")
            names.add(name)
            try:
                path = skill_file.relative_to(root).as_posix()
            except ValueError as exc:
                raise _fail("shared workflow must be installed beneath the paper root") from exc
            found.append({"name": name, "description": metadata.get("description", ""),
                          "path": path, "origin": origin, "dir": skill_file.parent.name})
    return sorted(found, key=lambda item: item["name"])


def words(value: str) -> set[str]:
    return set(WORD_RE.findall(value.lower().replace("_", "-").replace("/", "-")))


def matching_skills(query: str, available: list[dict[str, str]]) -> list[dict[str, str]]:
    query_words = words(query)
    scored: list[tuple[int, str, dict[str, str]]] = []
    for skill in available:
        name_words = words(skill["name"].replace("-", " "))
        description_words = words(skill["description"])
        score = 3 * len(query_words & name_words) + len(query_words & description_words)
        if skill["name"].lower() in query.lower():
            score += 10
        if score:
            scored.append((-score, skill["name"], skill))
    if not scored:
        return []
    best = -min(scored, key=lambda item: (item[0], item[1]))[0]
    cutoff = max(2, best - 1)
    return [item[2] for item in sorted(scored, key=lambda item: (item[0], item[1])) if -item[0] >= cutoff]


def explicit_route(query: str, manifest: dict[str, Any], available: list[dict[str, str]]):
    query_lower = query.lower()
    by_name = {item["name"]: item for item in available}
    for rule in manifest.get("routes", []):
        if not isinstance(rule, dict):
            raise _fail("route rules must be objects")
        all_terms = [str(value).lower() for value in rule.get("all", [])]
        any_terms = [str(value).lower() for value in rule.get("any", [])]
        if all(term in query_lower for term in all_terms) and (
            not any_terms or any(term in query_lower for term in any_terms)
        ):
            names = rule.get("skills", [])
            missing = [name for name in names if name not in by_name]
            if missing:
                raise _fail(f"route names unavailable skills: {', '.join(missing)}")
            return [by_name[name] for name in names], sorted(rule.get("profiles", []))
    return None


def validate_profile(name: str, profile: Any) -> dict[str, Any]:
    if not isinstance(profile, dict):
        raise _fail(f"profile {name!r} must be an object")
    for key in ("triggers", "skills", "checks", "provision"):
        if key in profile and not isinstance(profile[key], list):
            raise _fail(f"profile {name!r} field {key!r} must be a list")
    for section in ("checks", "provision"):
        for index, entry in enumerate(profile.get(section, [])):
            if not isinstance(entry, dict) or not isinstance(entry.get("argv"), list):
                raise _fail(f"profile {name!r} {section}[{index}] needs an argv list")
            if not entry["argv"] or not all(isinstance(arg, str) for arg in entry["argv"]):
                raise _fail(f"profile {name!r} {section}[{index}] has invalid argv")
    return profile


def matching_profiles(query: str, selected: Iterable[dict[str, str]], manifest: dict[str, Any]) -> list[str]:
    query_lower = query.lower()
    selected_names = {item["name"] for item in selected}
    matched: list[str] = []
    for name, raw in manifest["profiles"].items():
        profile = validate_profile(name, raw)
        trigger_match = any(str(t).lower() in query_lower for t in profile.get("triggers", []))
        patterns = [str(p) for p in profile.get("skills", [])]
        skill_match = any(
            candidate == pattern or (pattern.endswith("*") and candidate.startswith(pattern[:-1]))
            for candidate in selected_names for pattern in patterns
        )
        if trigger_match or skill_match:
            matched.append(name)
    return sorted(matched)


def route(query: str, manifest: dict[str, Any], available: list[dict[str, str]],
          core_profile: dict[str, Any] | None):
    explicit = explicit_route(query, manifest, available)
    if explicit is not None:
        return explicit
    if core_profile is not None:
        shared = explicit_route(query, core_profile, available)
        if shared is not None and all(name in manifest["profiles"] for name in shared[1]):
            return shared
    selected = matching_skills(query, available)
    return selected, matching_profiles(query, selected, manifest)


def core_root_for(root: Path, project_manifest: dict[str, Any]) -> Path:
    workflow = project_manifest.get("workflow") if isinstance(project_manifest.get("workflow"), dict) else {}
    rel = relative_path(str(workflow.get("path", ".agent/shared")), "workflow.path")
    return contained(root / rel, [root])


def route_project(root: Path, project_manifest: dict[str, Any], objective: str) -> dict[str, Any]:
    """Route ``objective`` for a project. Projects without agent-profile.json route nothing."""
    authority = project_manifest.get("authority") if isinstance(project_manifest.get("authority"), dict) else {}
    profile_rel = str(authority.get("profile", "agent-profile.json"))
    if not (root / relative_path(profile_rel, "authority.profile")).is_file():
        return {"skills": [], "profiles": [], "catalog_size": 0, "reason": "no agent profile"}
    manifest = load_profile(root, profile_rel)
    core = core_root_for(root, project_manifest)
    available = skills(root, core)
    core_file = core / "agent-profile.json"
    core_profile = read_json(core_file) if core_file.is_file() else None
    selected, profiles = route(objective, manifest, available, core_profile)
    return {"skills": [dict(s) for s in selected], "profiles": profiles, "catalog_size": len(available)}


def attachable(routed: list[dict[str, str]], loaded: list[dict[str, Any]]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Split routed skills into those OpenCode has registered for the location (attach by its
    Skill.ID) and those it cannot load (named in the prompt text with their repo path)."""
    by_key: dict[str, dict[str, Any]] = {}
    for item in loaded:
        by_key.setdefault(str(item.get("name")), item)
        by_key.setdefault(str(item.get("id")), item)
    attach, text_only = [], []
    for skill in routed:
        hit = by_key.get(skill["name"]) or by_key.get(skill.get("dir", ""))
        if hit:
            attach.append({"id": str(hit["id"]), "name": skill["name"], "path": str(hit.get("path", ""))})
        else:
            text_only.append({"name": skill["name"], "path": skill["path"]})
    return attach, text_only
