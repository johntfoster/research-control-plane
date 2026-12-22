"""Read-only project discovery under the approved research roots.

A project is a directory containing ``research-project.yml`` (a JSON subset of YAML) that
validates against the shared core's ``research-project.schema.json``. Nothing here writes to
a project or executes anything a manifest names.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from .config import Config
from .errors import RcpError
from .policy import contained

MANIFEST = "research-project.yml"
SCHEMA_REL = Path("config/research-project.schema.json")


def git(root: Path, *args: str) -> str | None:
    """Read-only git query. ``--no-optional-locks`` avoids touching the index lock."""
    proc = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args],
                          capture_output=True, text=True, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def git_state(root: Path) -> dict[str, Any]:
    status = git(root, "status", "--porcelain=v1")
    return {
        "is_repo": git(root, "rev-parse", "--is-inside-work-tree") == "true",
        "head": git(root, "rev-parse", "HEAD"),
        "branch": git(root, "branch", "--show-current") or None,
        "dirty_count": len(status.splitlines()) if status else 0,
    }


def read_manifest(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise RcpError("INVALID_MANIFEST", "manifest must be a mapping", path=str(path))
    return data


@lru_cache(maxsize=32)
def _schema(path: str, mtime: float) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_schema(project_dir: Path, manifest: dict[str, Any], shared_core: Path) -> tuple[dict[str, Any], str]:
    """Prefer the project's own pinned shared core; fall back to the host's shared core."""
    candidates = []
    workflow = manifest.get("workflow")
    if isinstance(workflow, dict) and isinstance(workflow.get("path"), str):
        rel = Path(workflow["path"])
        if not rel.is_absolute() and ".." not in rel.parts:
            candidates.append(project_dir / rel / SCHEMA_REL)
    candidates.append(shared_core / SCHEMA_REL)
    for candidate in candidates:
        if candidate.is_file():
            # The pinned core is a submodule inside the project; never follow it outside.
            if candidate.is_relative_to(project_dir):
                contained(candidate, [project_dir])
            return _schema(str(candidate), candidate.stat().st_mtime), str(candidate)
    raise RcpError("CONFIG_INVALID", "research-project schema not found", tried=[str(c) for c in candidates])


def validate_manifest(project_dir: Path, manifest: dict[str, Any], shared_core: Path) -> tuple[list[str], str | None]:
    try:
        schema, source = load_schema(project_dir, manifest, shared_core)
    except RcpError as exc:
        return [exc.message], None
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(manifest), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in errors], source


@dataclass
class Project:
    id: str
    directory: Path
    manifest: dict[str, Any]
    manifest_path: Path
    errors: list[str]
    schema_source: str | None
    depth: int

    @property
    def valid(self) -> bool:
        return not self.errors

    def summary(self, config: Config, with_git: bool = True) -> dict[str, Any]:
        overlay = config.project_overlay(self.id) or {}
        out = {
            "id": self.id,
            "title": self.manifest.get("title"),
            "status": self.manifest.get("status"),
            "directory": str(self.directory),
            "valid": self.valid,
            "errors": self.errors,
            "classification": overlay.get("classification", "unclassified"),
            "enabled": bool(overlay) and overlay.get("classification", "unclassified") != "unclassified",
            "allow_write": bool(overlay.get("allow_write", False)),
            "read_access": self.valid and ((bool(overlay) and overlay.get("classification", "unclassified")
                                             != "unclassified") or (not overlay and config["default_read_access"])),
            "next_milestone": self.manifest.get("next_milestone"),
        }
        if with_git:
            out["git"] = git_state(self.directory)
        return out


@dataclass
class Discovery:
    projects: dict[str, Project] = field(default_factory=dict)
    duplicates: dict[str, list[str]] = field(default_factory=dict)
    problems: list[dict[str, Any]] = field(default_factory=list)


class Registry:
    def __init__(self, config: Config):
        self.config = config
        self.roots = config.roots
        self.skip = set(config["skip_dirs"])

    def _walk(self, max_depth: int):
        """Yield (manifest_path, depth) without following directory symlinks out of the roots."""
        for root in self.roots:
            if not root.is_dir():
                continue
            stack: list[tuple[Path, int]] = [(root, 0)]
            while stack:
                base, depth = stack.pop()
                manifest = base / MANIFEST
                if depth > 0 and manifest.is_file():
                    yield manifest, depth
                    continue  # a project's subdirectories are its own business
                if depth >= max_depth:
                    continue
                try:
                    entries = sorted(os.scandir(base), key=lambda e: e.name, reverse=True)
                except OSError:
                    continue
                for entry in entries:
                    if entry.name in self.skip or entry.name.startswith("."):
                        continue
                    if not entry.is_dir(follow_symlinks=True):
                        continue
                    path = Path(entry.path)
                    if entry.is_symlink():
                        try:
                            contained(path, self.roots)
                        except RcpError:
                            yield ("escape", path), depth + 1
                            continue
                    stack.append((path, depth + 1))

    def discover(self, max_depth: int | None = None) -> Discovery:
        result = Discovery()
        seen_dirs: set[Path] = set()
        for item, depth in self._walk(max_depth or self.config["max_depth"]):
            if isinstance(item, tuple):
                result.problems.append({"code": "PATH_ESCAPE", "path": str(item[1])})
                continue
            directory = item.parent.resolve()
            if directory in seen_dirs:  # same repo reached twice through an in-root symlink
                continue
            seen_dirs.add(directory)
            try:
                manifest = read_manifest(item)
            except (RcpError, yaml.YAMLError, OSError) as exc:
                result.problems.append({"code": "INVALID_MANIFEST", "path": str(item), "message": str(exc)})
                continue
            pid = manifest.get("id")
            if not isinstance(pid, str) or not pid:
                result.problems.append({"code": "INVALID_MANIFEST", "path": str(item), "message": "missing id"})
                continue
            errors, source = validate_manifest(directory, manifest, self.config.shared_core)
            project = Project(pid, directory, manifest, item, errors, source, depth)
            if pid in result.projects or pid in result.duplicates:
                first = result.projects.pop(pid, None)
                paths = result.duplicates.setdefault(pid, [str(first.directory)] if first else [])
                paths.append(str(directory))
                continue
            result.projects[pid] = project
        for pid, paths in result.duplicates.items():
            result.problems.append({"code": "DUPLICATE_ID", "id": pid, "paths": paths})
        return result

    def list_projects(self, with_git: bool = True) -> dict[str, Any]:
        found = self.discover()
        return {
            "projects": [p.summary(self.config, with_git) for p in sorted(found.projects.values(), key=lambda p: p.id)],
            "problems": found.problems,
        }

    def get(self, project_id: str) -> Project:
        found = self.discover()
        if project_id in found.duplicates:
            raise RcpError("DUPLICATE_ID", "project id is declared by more than one directory",
                           project_id=project_id, paths=found.duplicates[project_id])
        if project_id not in found.projects:
            raise RcpError("PROJECT_NOT_FOUND", "no project with this id under the approved roots",
                           project_id=project_id)
        project = found.projects[project_id]
        contained(project.directory, self.roots)
        return project

    def layout(self, scan_depth: int = 3) -> dict[str, Any]:
        """Report for the flat-root migration: nested projects, non-project dirs, collisions."""
        found = self.discover(max_depth=scan_depth)
        nested, by_name = [], {}
        for project in found.projects.values():
            by_name.setdefault(project.directory.name, []).append(str(project.directory))
            if project.depth > 1:
                nested.append({"id": project.id, "directory": str(project.directory), "depth": project.depth,
                               "flat_target_name": project.directory.name})
        non_project = []
        for root in self.roots:
            for entry in sorted(root.iterdir()) if root.is_dir() else []:
                if entry.name.startswith(".") or entry.name in self.skip or not entry.is_dir():
                    continue
                if not (entry / MANIFEST).is_file():
                    inner = sorted(p["id"] for p in nested if Path(p["directory"]).is_relative_to(entry))
                    non_project.append({"directory": str(entry), "is_git_repo": (entry / ".git").exists(),
                                        "contains_projects": inner})
        return {
            "roots": [str(r) for r in self.roots],
            "nested_projects": sorted(nested, key=lambda p: p["directory"]),
            "non_project_directories": non_project,
            "name_collisions": {k: v for k, v in by_name.items() if len(v) > 1},
            "problems": found.problems,
        }
