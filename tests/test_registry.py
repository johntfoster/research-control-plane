import json
import os

import pytest

from research_control_plane.config import Config
from research_control_plane.errors import RcpError
from research_control_plane.registry import Registry
from research_control_plane.service import Service
from research_control_plane.store import Store

from conftest import CORE, git, make_config, make_project, manifest


def registry(tmp_path, root, **over):
    return Registry(make_config(tmp_path, root, None, **over))


def test_discovers_flat_projects_with_git_state(tmp_path, research_root):
    listing = registry(tmp_path, research_root).list_projects()
    ids = [p["id"] for p in listing["projects"]]
    assert ids == ["alpha", "beta"]
    alpha = listing["projects"][0]
    assert alpha["valid"] and alpha["enabled"]
    assert alpha["git"]["branch"] == "main" and len(alpha["git"]["head"]) == 40
    assert alpha["git"]["dirty_count"] == 0
    assert listing["problems"] == []


def test_registry_is_read_only(tmp_path, research_root):
    before = {p: git(research_root / p, "status", "--porcelain") for p in ("alpha", "beta")}
    stat = os.stat(research_root / "alpha/.git/index").st_mtime_ns
    registry(tmp_path, research_root).list_projects()
    assert os.stat(research_root / "alpha/.git/index").st_mtime_ns == stat  # --no-optional-locks
    assert before == {p: git(research_root / p, "status", "--porcelain") for p in ("alpha", "beta")}


def test_dirty_count(tmp_path, research_root):
    (research_root / "alpha/notes.md").write_text("x")
    proj = [p for p in registry(tmp_path, research_root).list_projects()["projects"] if p["id"] == "alpha"][0]
    assert proj["git"]["dirty_count"] == 1


def test_schema_validation_reports_errors(tmp_path, research_root):
    bad = manifest("gamma")
    del bad["verification"]
    bad["status"] = "nonsense"
    make_project(research_root, "gamma")
    (research_root / "gamma/research-project.yml").write_text(json.dumps(bad))
    proj = registry(tmp_path, research_root).get("gamma")
    assert not proj.valid
    joined = " ".join(proj.errors)
    assert "verification" in joined and "nonsense" in joined


def test_yaml_manifest_accepted(tmp_path, research_root):
    make_project(research_root, "delta")
    import yaml
    (research_root / "delta/research-project.yml").write_text(yaml.safe_dump(manifest("delta")))
    assert registry(tmp_path, research_root).get("delta").valid


def test_duplicate_ids_detected(tmp_path, research_root):
    make_project(research_root, "alpha-copy", pid="alpha")
    reg = registry(tmp_path, research_root)
    listing = reg.list_projects()
    assert [p["id"] for p in listing["projects"]] == ["beta"]
    dup = [p for p in listing["problems"] if p["code"] == "DUPLICATE_ID"][0]
    assert sorted(os.path.basename(x) for x in dup["paths"]) == ["alpha", "alpha-copy"]
    with pytest.raises(RcpError) as err:
        reg.get("alpha")
    assert err.value.code == "DUPLICATE_ID"


def test_symlink_escape_rejected(tmp_path, research_root):
    outside = tmp_path / "outside"
    outside.mkdir()
    make_project(outside, "evil")
    os.symlink(outside / "evil", research_root / "evil")
    reg = registry(tmp_path, research_root)
    listing = reg.list_projects()
    assert "evil" not in [p["id"] for p in listing["projects"]]
    assert any(p["code"] == "PATH_ESCAPE" for p in listing["problems"])
    with pytest.raises(RcpError) as err:
        reg.get("evil")
    assert err.value.code == "PROJECT_NOT_FOUND"


def test_in_root_symlink_not_double_counted(tmp_path, research_root):
    os.symlink(research_root / "alpha", research_root / "alpha-link")
    ids = [p["id"] for p in registry(tmp_path, research_root).list_projects()["projects"]]
    assert ids == ["alpha", "beta"]


def test_depth_one_vs_transition_depth_two(tmp_path, research_root):
    collection = research_root / "collection"
    collection.mkdir()
    make_project(collection, "nested")
    flat = registry(tmp_path, research_root)
    assert "nested" not in [p["id"] for p in flat.list_projects()["projects"]]
    deep = registry(tmp_path, research_root, max_depth=2)
    assert "nested" in [p["id"] for p in deep.list_projects()["projects"]]


def test_layout_report(tmp_path, research_root):
    collection = research_root / "collection"
    collection.mkdir()
    make_project(collection, "nested")
    make_project(collection, "alpha", pid="alpha-two")
    (research_root / "scratch").mkdir()
    report = registry(tmp_path, research_root).layout()
    nested = {p["id"] for p in report["nested_projects"]}
    assert nested == {"nested", "alpha-two"}
    non = {os.path.basename(p["directory"]): p for p in report["non_project_directories"]}
    assert set(non) == {"collection", "scratch"}
    assert non["collection"]["contains_projects"] == ["alpha-two", "nested"]
    assert "alpha" in report["name_collisions"]


def test_invalid_max_depth_rejected():
    with pytest.raises(RcpError):
        Config.from_dict({"max_depth": 3})


def test_status_composition(tmp_path, research_root):
    (research_root / "alpha/GOAL.md").write_text("# Prove local conservation\nmore\n")
    config = make_config(tmp_path, research_root, None)
    svc = Service(config, Store(config.db_path), None)
    status = svc.get_project_status("alpha")
    assert status["next_milestone"] == "alpha milestone"
    assert status["verification"]["analytical"] == "not-run"
    assert status["documents"]["GOAL.md"] == {"present": True, "bytes": 32, "headline": "Prove local conservation"}
    assert status["documents"]["RESEARCH_PLAN.md"] == {"present": False}
    assert status["source_revision"] == git(research_root / "alpha", "rev-parse", "HEAD")


def test_project_schema_prefers_pinned_core(tmp_path, research_root):
    proj = registry(tmp_path, research_root).get("alpha")
    assert proj.schema_source.startswith(str(research_root / "alpha/.agent/shared"))
    make_project(research_root, "nocore", with_core=False)
    assert registry(tmp_path, research_root).get("nocore").schema_source.startswith(str(CORE))
