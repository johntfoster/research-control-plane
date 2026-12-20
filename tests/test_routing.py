"""Routing must match agentctl exactly: differential test against the real agentctl source."""

import json
import shutil
import subprocess

import pytest

from research_control_plane.errors import RcpError
from research_control_plane.routing import attachable, route_project

from conftest import CORE, FIXTURES, make_project, manifest

QUERIES = [
    "commit the changes",
    "check every equation in section 3",
    "verify the citation for the source paper",
    "take it to acceptance",
    "run the convergence and patch test validation",
    "audit the derivation of the consistent tangent",
    "write the preprint companion site",
    "fix the matplotlib pgf figures",
    "summarise the literature on reproducing kernel methods",
    "scientific authority for the superseded formulation",
    "set up moose conda environment",
    "hello world",
    "review response letter to referee 2",
    "notation propagation after renaming sigma",
]


def agentctl_route(root, query):
    out = subprocess.run(["python3", str(root / ".agent/shared/tools/agentctl"), "route", query, "--json"],
                         cwd=root, capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    return [s["name"] for s in data["skills"]], data["profiles"]


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path, "rkpm")


@pytest.mark.parametrize("query", QUERIES)
def test_matches_agentctl(project, query):
    ours = route_project(project, manifest("rkpm"), query)
    assert ([s["name"] for s in ours["skills"]], ours["profiles"]) == agentctl_route(project, query)


def test_local_skill_and_shared_route_fallback(project):
    local = project / "agent_local/skills/local-thing"
    local.mkdir(parents=True)
    local.write_text if False else (local / "SKILL.md").write_text(
        "---\nname: local-thing\ndescription: bespoke phase field crack checker\n---\n")
    for query in ("bespoke phase field crack checker", "commit"):
        ours = route_project(project, manifest("rkpm"), query)
        assert ([s["name"] for s in ours["skills"]], ours["profiles"]) == agentctl_route(project, query)


def test_shadowing_is_an_error_like_agentctl(project):
    shadow = project / "agent_local/skills/commit"
    shadow.mkdir(parents=True)
    (shadow / "SKILL.md").write_text("---\nname: commit\ndescription: x\n---\n")
    with pytest.raises(RcpError) as err:
        route_project(project, manifest("rkpm"), "commit")
    assert "duplicate skill" in err.value.message
    proc = subprocess.run(["python3", str(project / ".agent/shared/tools/agentctl"), "route", "commit"],
                          cwd=project, capture_output=True, text=True)
    assert proc.returncode != 0 and "duplicate skill" in proc.stderr


def test_route_naming_missing_skill_is_error(project):
    profile = json.loads((project / "agent-profile.json").read_text())
    profile["routes"].insert(0, {"any": ["zzz"], "skills": ["no-such-skill"]})
    (project / "agent-profile.json").write_text(json.dumps(profile))
    with pytest.raises(RcpError) as err:
        route_project(project, manifest("rkpm"), "zzz")
    assert err.value.code == "INVALID_PROFILE"


def test_no_profile_routes_nothing(tmp_path):
    root = make_project(tmp_path, "plain", profile=None)
    assert route_project(root, manifest("plain"), "commit")["skills"] == []


def test_attachable_uses_opencode_skill_ids():
    routed = [{"name": "commit", "path": ".agent/shared/skills/commit/SKILL.md", "dir": "commit"},
              {"name": "latex-citation-verifier", "path": "x/SKILL.md", "dir": "latex-citation-verifier"}]
    loaded = [{"id": "commit", "name": "commit", "path": "/p/.opencode/skills/commit/SKILL.md"}]
    attach, text_only = attachable(routed, loaded)
    assert [a["id"] for a in attach] == ["commit"]
    assert [t["name"] for t in text_only] == ["latex-citation-verifier"]
