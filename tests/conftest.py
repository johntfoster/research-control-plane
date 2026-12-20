from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from research_control_plane.backends.opencode import OpenCodeBackend
from research_control_plane.config import Config
from research_control_plane.service import Service
from research_control_plane.store import Store

from stub_opencode import StubOpenCode

FIXTURES = Path(__file__).parent / "fixtures"
CORE = FIXTURES / "shared-core"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def manifest(pid: str, **extra) -> dict:
    data = {
        "schema_version": 1, "id": pid, "title": f"Project {pid}", "repository": f"https://example.org/{pid}",
        "default_branch": "main", "status": "active",
        "authority": {"instructions": "AGENTS.md", "profile": "agent-profile.json", "manuscript": "paper/main.tex"},
        "workflow": {"repository": "https://example.org/raw", "path": ".agent/shared",
                     "revision": "0" * 40, "release": "v0.10.0"},
        "maintenance": {"manuscript_edits": True, "protected_paths": ["*.tex"],
                        "local_freeze_config": "research.manuscriptFreeze"},
        "publication": {},
        "verification": {k: "not-run" for k in ("infrastructure", "implementation", "analytical", "convergence",
                                                 "finite_deformation", "physical_validation")},
        "next_milestone": f"{pid} milestone",
    }
    data.update(extra)
    return data


def make_project(parent: Path, dirname: str, pid: str | None = None, instructions: str = "",
                 with_core: bool = True, profile: Path | None = FIXTURES / "agent-profile.rkpm.json",
                 opencode_skills: list[str] | None = None) -> Path:
    root = parent / dirname
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.org")
    git(root, "config", "user.name", "t")
    (root / "research-project.yml").write_text(json.dumps(manifest(pid or dirname), indent=2))
    (root / "AGENTS.md").write_text(instructions or f"# {dirname}\nAssume convention {dirname}.\n")
    (root / "paper").mkdir()
    (root / "paper/main.tex").write_text("\\documentclass{article}\\begin{document}x\\end{document}\n")
    if with_core:
        shutil.copytree(CORE, root / ".agent/shared")
    if profile:
        shutil.copy(profile, root / "agent-profile.json")
    for name in opencode_skills or []:
        shutil.copytree(CORE / "skills" / name, root / ".opencode/skills" / name)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def research_root(tmp_path: Path) -> Path:
    root = tmp_path / "research"
    root.mkdir()
    make_project(root, "alpha", instructions="# alpha\nUse SI units. Stress is positive in tension.\n")
    make_project(root, "beta", instructions="# beta\nUse CGS units. Stress is positive in compression.\n")
    return root


@pytest.fixture
def stub(tmp_path: Path):
    s = StubOpenCode().start()
    yield s
    s.stop()
    assert not s.violations, s.violations


def make_config(tmp_path: Path, research_root: Path, stub: StubOpenCode | None, **over) -> Config:
    service_file = tmp_path / "service.json"
    service_file.write_text(json.dumps({"password": stub.password if stub else "x"}))
    raw = {
        "roots": [str(research_root)],
        "state_dir": str(tmp_path / "state"),
        "worktree_root": str(tmp_path / "worktrees"),
        "shared_core": str(CORE),
        "enable_execution": True,
        "opencode": {"service_file": str(service_file), "base_url": stub.url if stub else "http://127.0.0.1:9",
                     "skill_snapshot_retries": 3, "skill_snapshot_delay_seconds": 0.01},
        "models": {"default": "claude-agent/opus", "fallback": "ollama-local/qwen4:35b-a3b",
                   "allowed_providers": ["claude-agent", "ollama-local", "openai"]},
        "projects": {
            "alpha": {"classification": "unpublished-research", "allow_write": True,
                      "build_profiles": ["latex-pdf", "preprint-site"]},
            "beta": {"classification": "unpublished-research", "allow_write": True},
        },
    }
    raw.update(over)
    return Config.from_dict(raw)


@pytest.fixture
def svc(tmp_path: Path, research_root: Path, stub: StubOpenCode) -> Service:
    config = make_config(tmp_path, research_root, stub)
    service = Service(config, Store(config.db_path), OpenCodeBackend(config["opencode"]))
    yield service
    service.store.close()


def reopen(service: Service) -> Service:
    """Simulate a bridge restart: brand-new store connection, backend client and service."""
    service.store.close()
    return Service(service.config, Store(service.config.db_path), OpenCodeBackend(service.config["opencode"]))
