"""Project status composed from data that already exists in each repo (no STATUS.md needed)."""

from __future__ import annotations

from typing import Any

from .config import Config
from .registry import Project, git_state

PLAN_FILES = ("GOAL.md", "RESEARCH_PLAN.md", "STATUS.md")


def _headline(text: str) -> str | None:
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:200]
    return None


def project_status(project: Project, config: Config) -> dict[str, Any]:
    manifest = project.manifest
    documents = {}
    for name in PLAN_FILES:
        path = project.directory / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            documents[name] = {"present": True, "bytes": len(text.encode()), "headline": _headline(text)}
        else:
            documents[name] = {"present": False}
    git = git_state(project.directory)
    workflow = manifest.get("workflow") if isinstance(manifest.get("workflow"), dict) else {}
    return {
        "id": project.id,
        "title": manifest.get("title"),
        "status": manifest.get("status"),
        "manifest_valid": project.valid,
        "manifest_errors": project.errors,
        "verification": manifest.get("verification", {}),
        "next_milestone": manifest.get("next_milestone"),
        "shared_core": {"release": workflow.get("release"), "revision": workflow.get("revision")},
        "documents": documents,
        "git": git,
        "source_revision": git["head"],
        "summary": project.summary(config, with_git=False),
    }
