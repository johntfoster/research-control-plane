"""The published JSON schemas describe what the code actually accepts and returns."""

import json
from pathlib import Path

import jsonschema
import yaml

from research_control_plane.config import Config

ROOT = Path(__file__).parents[1]


def schema(name):
    return json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text())


def test_example_config_valid_and_loadable():
    data = yaml.safe_load((ROOT / "config.example/config.yaml").read_text())
    jsonschema.validate(data, schema("config"))
    Config.from_dict(data)


def test_task_views_and_artifacts_match_schemas(svc, stub):
    read = svc.start_project_task("alpha", "check every equation", "researcher", "s1")
    write = svc.start_project_task("alpha", "draft notes", "implementer", "s2", deliverables=["notes.md"])
    for view in (read, write, svc.get_task_status(read["task_id"]), *svc.list_tasks()["tasks"]):
        jsonschema.validate(view, schema("task-view"))
    (Path(write["worktree"]) / "notes.md").write_text("n")
    art = svc.register_artifact(write["task_id"], {"kind": "markdown_note", "relative_path": "notes.md"})
    jsonschema.validate(art, schema("artifact"))


def test_unknown_config_keys_rejected():
    import pytest
    from research_control_plane.errors import RcpError
    with pytest.raises(RcpError) as err:
        Config.from_dict({"approved_roots": ["~/x"]})  # prototype-era key
    assert err.value.code == "CONFIG_INVALID"
