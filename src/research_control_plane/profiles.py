"""Named, reviewed build profiles: resolution and validation only (no execution in P2).

Commands come only from the templates below, never from project manifests. A project may
only use profiles its host overlay lists in ``build_profiles``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .config import Config
from .errors import RcpError
from .policy import contained
from .registry import Project

PROFILES = {
    "latex-pdf": "latexmk PDF build of the manuscript in the profile's build directory",
    "preprint-site": "shared-core preprint_site render + anchor check + site build",
    "preprint-preview": "shared-core preprint_site watch.py live preview bound to loopback",
    "env-build": "environment build from the repo's own declaration inside a memory-capped systemd scope",
}


def _git_config(root: Path, key: str) -> str | None:
    proc = subprocess.run(["git", "--no-optional-locks", "-C", str(root), "config", "--get", key],
                          capture_output=True, text=True, check=False)
    return proc.stdout.strip() or None


def resolve_profile(config: Config, project: Project, name: str, workdir: Path | None = None) -> dict[str, Any]:
    if name not in PROFILES:
        raise RcpError("BUILD_PROFILE_INVALID", "unknown build profile", profile=name, known=sorted(PROFILES))
    overlay = config.project_overlay(project.id) or {}
    if name not in overlay.get("build_profiles", []):
        raise RcpError("BUILD_PROFILE_INVALID", "profile not enabled for this project", profile=name)
    settings = (config["build_profiles"] or {}).get(name, {})
    root = Path(workdir or project.directory).resolve()
    contained(root, [project.directory, config.worktree_root])
    manifest = project.manifest
    problems: list[str] = []
    plan: dict[str, Any] = {"profile": name, "description": PROFILES[name], "cwd": str(root),
                            "executable": False, "note": "P2 resolves and validates only"}
    core = root / str((manifest.get("workflow") or {}).get("path", ".agent/shared"))

    if name == "latex-pdf":
        # agent-profile.json: manuscript_root = root .tex file, build_directory = repo-relative.
        tex = (manifest.get("authority") or {}).get("manuscript")
        profile_file = root / str((manifest.get("authority") or {}).get("profile", "agent-profile.json"))
        build_dir = "build"
        if profile_file.is_file():
            agent_profile = json.loads(profile_file.read_text())
            tex = agent_profile.get("manuscript_root", tex)
            build_dir = agent_profile.get("build_directory", build_dir)
        for rel in (tex, build_dir):
            if rel and (Path(rel).is_absolute() or ".." in Path(rel).parts):
                raise RcpError("BUILD_PROFILE_INVALID", "manuscript paths must be repo-relative", path=rel)
        if not tex or not (root / tex).is_file():
            problems.append(f"manuscript not found: {tex}")
        freeze_key = (manifest.get("maintenance") or {}).get("local_freeze_config")
        frozen = bool(freeze_key) and (_git_config(root, freeze_key) or "").lower() in ("1", "true", "yes")
        if frozen and root == project.directory.resolve():
            problems.append("manuscript freeze is set; build only inside a task worktree")
        plan.update(argv=["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error",
                          f"-outdir={root / build_dir}", str(tex)], manuscript=tex, build_directory=build_dir,
                    frozen=frozen, outputs=[f"{build_dir}/{Path(str(tex)).stem}.pdf"])
    elif name in ("preprint-site", "preprint-preview"):
        site = root / "site" / "site.json"
        tools = core / "tools" / "preprint_site"
        if not site.is_file():
            problems.append("site/site.json missing")
        if not tools.is_dir():
            problems.append(f"pinned shared core lacks tools/preprint_site at {core}")
        if name == "preprint-site":
            plan["steps"] = [
                ["python3", str(tools / "render_manuscript.py"), "--site", "site/site.json"],
                ["python3", str(tools / "refresh_anchors.py"), "--check", "--site", "site/site.json"],
                ["python3", str(tools / "build_site.py"), "--site", "site/site.json"],
            ]
        else:
            port = int(settings.get("port", 8765))
            plan["argv"] = ["python3", str(tools / "watch.py"), "--site", "site/site.json",
                            "--host", "127.0.0.1", "--port", str(port)]
            plan["bind"] = f"127.0.0.1:{port}"
    elif name == "env-build":
        decl = [p for p in ("environment.yml", "conda-lock.yml", "moose-stack.yml", "scripts/setup-env.sh")
                if (root / p).is_file()]
        if "scripts/setup-env.sh" not in decl:
            problems.append("scripts/setup-env.sh missing (repo must build itself)")
        memory = str(settings.get("memory_max", "48G"))
        plan.update(declarations=decl, argv=["systemd-run", "--user", "--scope", "-p", f"MemoryMax={memory}",
                                             "bash", "scripts/setup-env.sh"])
    plan["valid"] = not problems
    plan["problems"] = problems
    return plan
