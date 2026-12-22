"""Task lifecycle against the schema-enforcing OpenCode stub (real HTTP, real SQLite, real git)."""

import json
import time
from pathlib import Path

import pytest

from research_control_plane.backends.opencode import (OpenCodeBackend, derive_message_id, derive_session_id,
                                                      session_backend_state)
from research_control_plane.errors import RcpError
from research_control_plane.service import Service
from research_control_plane.store import Store

from conftest import git, make_config, reopen


def start(svc, project="alpha", key="k1", role="researcher", **kw):
    return svc.start_project_task(project, kw.pop("objective", "check every equation in section 3"), role, key, **kw)


def prompts(stub):
    return [c for c in stub.calls if c[0] == "post" and c[1].endswith("/prompt")]


def creates(stub):
    return [c for c in stub.calls if c[0] == "post" and c[1] == "/api/session"]


# §11.1 correct routing / §11.2 project isolation -------------------------------------------------
def test_routes_to_project_directory_and_own_instructions(svc, stub, research_root):
    a = start(svc, "alpha", "ka", objective="review stress sign")
    b = start(svc, "beta", "kb", objective="review stress sign")
    sa, sb = stub.sessions[a["session_id"]], stub.sessions[b["session_id"]]
    assert sa["location"]["directory"] == str(research_root / "alpha")
    assert sb["location"]["directory"] == str(research_root / "beta")
    assert "tension" in (Path(sa["location"]["directory"]) / "AGENTS.md").read_text()
    assert "compression" in (Path(sb["location"]["directory"]) / "AGENTS.md").read_text()
    assert sa["metadata"] == {"rcp_task_id": a["task_id"], "project_id": "alpha", "role": "researcher"}
    assert sa["title"] == "[rcp] alpha: review stress sign"
    assert sa["model"] == {"providerID": "claude-agent", "id": "opus"}


def test_read_only_permissions_deny_edits_and_escape(svc, stub, research_root):
    t = start(svc)
    rules = stub.sessions[t["session_id"]]["permissions"]
    assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}  # fail closed first
    allowed = {r["action"] for r in rules if r["effect"] == "allow"}
    assert allowed == {"read", "glob", "grep", "list", "skill", "question", "webfetch", "websearch",
                       "todowrite", "todoread", "execute"}
    # never re-allowed: edits, other dirs, sub-sessions, the opencode/automation/browse catalog
    for action in ("edit", "external_directory", "subagent", "opencode_session_create", "automation_create"):
        assert action not in allowed
    assert {"action": "shell", "resource": "*", "effect": "deny"} in rules
    assert {"action": "read", "resource": "*.env", "effect": "deny"} in rules
    assert t["write"] is False and t["worktree"] is None


def test_write_task_confined_to_its_worktree(svc, stub, research_root):
    t = start(svc, key="w1", role="implementer", objective="implement the kernel")
    wt = Path(t["worktree"])
    assert wt.is_dir() and t["branch"] == f"rcp/{t['task_id']}"
    assert git(wt, "branch", "--show-current") == t["branch"]
    assert git(research_root / "alpha", "branch", "--show-current") == "main"  # primary untouched
    rules = stub.sessions[t["session_id"]]["permissions"]
    edits = [(r["resource"], r["effect"]) for r in rules if r["action"] == "edit"]
    # edit resources are location-relative; last match wins: deny all, allow all relative,
    # then deny climbing out (../), absolute paths and .git
    assert edits == [("*", "allow"), ("../*", "deny"), ("..", "deny"), ("/*", "deny"),
                     (".git", "deny"), (".git/*", "deny")]
    assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert {"action": "shell", "resource": "*", "effect": "ask"} in rules
    assert stub.sessions[t["session_id"]]["location"]["directory"] == str(wt)


# §11.6 concurrent writers -------------------------------------------------------------------------
def test_two_writers_get_distinct_worktrees(svc, stub):
    a = start(svc, key="w-a", role="implementer", objective="change A")
    b = start(svc, key="w-b", role="implementer", objective="change B")
    assert a["worktree"] != b["worktree"] and a["branch"] != b["branch"]
    (Path(a["worktree"]) / "a.txt").write_text("a")
    assert not (Path(b["worktree"]) / "a.txt").exists()


# idempotency (§11.5) --------------------------------------------------------------------------------
def test_duplicate_start_returns_same_task_without_new_work(svc, stub):
    first = start(svc)
    n_create, n_prompt = len(creates(stub)), len(prompts(stub))
    again = start(svc)
    assert again["task_id"] == first["task_id"] and again["session_id"] == first["session_id"]
    assert again["duplicate"] is True
    assert (len(creates(stub)), len(prompts(stub))) == (n_create, n_prompt)
    assert len(stub.sessions) == 1 and len(stub.inbox) == 1


def test_same_key_different_request_conflicts(svc):
    start(svc)
    with pytest.raises(RcpError) as err:
        start(svc, objective="something else")
    assert err.value.code == "IDEMPOTENCY_CONFLICT"


def test_deterministic_ids_match_live_schema_patterns(svc):
    t = start(svc)
    assert t["session_id"] == derive_session_id("k1") and t["session_id"].startswith("ses")
    assert derive_message_id(t["task_id"], "initial").startswith("msg_")


def test_interrupted_start_resumes_without_duplicates(svc, stub):
    stub.down = True
    t = start(svc)
    assert t["state"] == "starting" and t["error"]["code"] == "BACKEND_UNAVAILABLE"
    stub.down = False
    resumed = start(svc)
    assert resumed["state"] in ("running", "waiting_for_review") and len(stub.sessions) == 1
    assert len(stub.inbox) == 1


def test_retry_after_lost_response_reuses_server_side_ids(svc, stub):
    """Server got the create+prompt but our process died before recording it."""
    t = start(svc)
    svc.store.update_task(t["task_id"], state="starting")
    svc.store.db.execute("DELETE FROM turns")
    again = reopen(svc).start_project_task("alpha", "check every equation in section 3", "researcher", "k1")
    assert len(stub.sessions) == 1 and len(stub.inbox) == 1
    assert again["session_id"] == t["session_id"]


# lifecycle mapping ------------------------------------------------------------------------------
def test_turn_success_without_deliverables_succeeds(svc, stub):
    t = start(svc)
    status = svc.get_task_status(t["task_id"])
    assert status["state"] == "succeeded"
    assert status["state_reason"] == "backend turn succeeded"
    assert status["model_usage"][0]["model"] == "claude-agent/opus"


def test_success_requires_deliverables(svc, stub):
    stub.auto_complete = False
    t = start(svc, key="d", role="implementer", objective="write notes", deliverables=["notes/result.md"])
    assert svc.get_task_status(t["task_id"])["state"] == "running"
    stub.finish(t["session_id"])
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "waiting_for_review" and "deliverables missing" in s["state_reason"]
    (Path(t["worktree"]) / "notes").mkdir()
    (Path(t["worktree"]) / "notes/result.md").write_text("ok")
    stub.sessions[t["session_id"]]["time"]["idle"] += 1
    svc.send_task_message(t["task_id"], "recheck", "m1")
    stub.finish(t["session_id"])
    s = svc.get_task_status(t["task_id"])  # present but not committed yet
    assert s["state"] == "waiting_for_review" and "uncommitted" in s["state_reason"]
    git(Path(t["worktree"]), "add", "-A")
    git(Path(t["worktree"]), "commit", "-q", "-m", "result")
    svc.send_task_message(t["task_id"], "recheck", "m2")
    stub.finish(t["session_id"])
    assert svc.get_task_status(t["task_id"])["state"] == "succeeded"


def test_deliverable_path_escape_rejected(svc):
    with pytest.raises(RcpError) as err:
        start(svc, deliverables=["../beta/AGENTS.md"])
    assert err.value.code == "PATH_ESCAPE"


# §11.11 approvals ---------------------------------------------------------------------------------
def test_pending_permission_reported_as_waiting(svc, stub):
    stub.auto_complete = False
    t = start(svc, key="p", role="implementer", objective="run tests")
    stub.ask_permission(t["session_id"], "shell", "pytest -x")
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "waiting_for_approval"
    assert s["pending_approvals"][0]["action"] == "shell"
    stub.permissions.clear()
    assert svc.get_task_status(t["task_id"])["state"] == "running"
    stub.ask_question(t["session_id"], "Grant write access?")
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "waiting_for_approval"
    assert s["pending_approvals"][0]["action"] == "form:question"


def test_wall_clock_limit_pauses_for_review(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    svc.clock = lambda: time.time() + 25 * 3600
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "waiting_for_review" and "wall-clock" in s["state_reason"]
    assert t["session_id"] not in stub.active  # interrupted on the backend


# follow-ups (§11.3) ---------------------------------------------------------------------------------
def test_follow_up_reaches_same_session_and_is_idempotent(svc, stub):
    t = start(svc)
    r1 = svc.send_task_message(t["task_id"], "also check eq. 7", "f1", mode="queue")
    r2 = svc.send_task_message(t["task_id"], "also check eq. 7", "f1", mode="queue")
    assert r1["session_id"] == t["session_id"] and r1["disposition"] == "queued"
    assert r2["disposition"] == "duplicate" and r2["message_id"] == r1["message_id"]
    assert sum(1 for i in stub.inbox.values() if i["sessionID"] == t["session_id"]) == 2
    steer = svc.send_task_message(t["task_id"], "stop and summarise", "f2", mode="steer")
    assert steer["disposition"] == "steered"


# cancellation --------------------------------------------------------------------------------------
def test_cancel_only_after_backend_confirms(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    out = svc.cancel_task(t["task_id"], "not needed")
    assert out["state"] == "cancelled" and t["session_id"] not in stub.active


def test_cancel_stays_cancelling_when_backend_down(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    stub.down = True
    out = svc.cancel_task(t["task_id"])
    assert out["state"] == "cancelling"  # never a false cancellation
    stub.down = False
    assert svc.get_task_status(t["task_id"])["state"] == "cancelled"


# restart / reconciliation (§11.5) -------------------------------------------------------------------
def test_bridge_restart_keeps_mappings_and_reconciles(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    fresh = reopen(svc)
    assert fresh.list_tasks()["tasks"][0]["session_id"] == t["session_id"]
    stub.finish(t["session_id"])
    out = fresh.reconcile_all()["reconciled"]
    assert out == [{"task_id": t["task_id"], "before": "running", "after": "succeeded",
                    "reason": "backend turn succeeded"}]
    assert len(stub.sessions) == 1


def test_backend_unavailable_keeps_last_state(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    stub.down = True
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "unavailable" and s["session_id"] == t["session_id"]
    stub.down = False
    assert svc.get_task_status(t["task_id"])["state"] == "running"


def test_backend_restart_detected_and_adopted_without_respawn(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    old_pid = stub.pid
    stub.restart()
    s = svc.get_task_status(t["task_id"])
    assert s["backend"]["pid"] == old_pid + 1
    assert any(e["kind"] == "backend_identity_changed" for e in s["events"])
    assert len(creates(stub)) == 1


def test_backend_restart_with_missing_session_goes_unknown(svc, stub):
    stub.auto_complete = False
    t = start(svc)
    stub.restart()
    del stub.sessions[t["session_id"]]
    with pytest.raises(RcpError) as err:
        svc.get_task_status(t["task_id"])
    assert err.value.code == "BACKEND_IDENTITY_MISMATCH"
    assert svc.store.get_task(t["task_id"])["state"] == "unknown"
    assert len(creates(stub)) == 1  # never re-spawned


# model policy (§11.7) ------------------------------------------------------------------------------
def test_provider_allowlist_fail_closed(svc):
    for model in ("opencode/big-pickle", "ollama-laptop/qwen3:30b-a3b"):
        with pytest.raises(RcpError) as err:
            start(svc, key=model, model=model)
        assert err.value.code == "PROVIDER_NOT_ALLOWED"
    assert start(svc, key="oa", model="openai/gpt-6.1-sol")["model"] == "openai/gpt-6.1-sol"


def test_unclassified_project_refused(tmp_path, research_root, stub):
    config = make_config(tmp_path, research_root, stub, projects={})
    svc = Service(config, Store(config.db_path), OpenCodeBackend(config["opencode"]))
    with pytest.raises(RcpError) as err:
        start(svc)
    assert err.value.code == "PROJECT_NOT_ENABLED"


def test_write_role_refused_when_project_read_only(tmp_path, research_root, stub):
    config = make_config(tmp_path, research_root, stub,
                         projects={"alpha": {"classification": "unpublished-research"}})
    svc = Service(config, Store(config.db_path), OpenCodeBackend(config["opencode"]))
    with pytest.raises(RcpError) as err:
        start(svc, role="implementer")
    assert err.value.code == "WRITE_NOT_ALLOWED"


def test_execution_disabled_by_default(tmp_path, research_root, stub):
    config = make_config(tmp_path, research_root, stub, enable_execution=False)
    svc = Service(config, Store(config.db_path), OpenCodeBackend(config["opencode"]))
    with pytest.raises(RcpError) as err:
        start(svc)
    assert err.value.code == "EXECUTION_DISABLED"


def test_provider_error_switches_same_session_to_fallback(svc, stub):
    stub.fail_models.add("claude-agent/opus")
    t = start(svc)
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "running" and s["fallback_active"] == 1
    assert stub.sessions[t["session_id"]]["model"] == {"providerID": "ollama-local", "id": "qwen4:35b-a3b"}
    assert [(x["kind"], x["requested_model"]) for x in s["turns"]] == [
        ("initial", "claude-agent/opus"), ("fallback", "ollama-local/qwen4:35b-a3b")]
    s = svc.get_task_status(t["task_id"])
    models = [u["model"] for u in s["model_usage"]]
    assert models == ["claude-agent/opus", "ollama-local/qwen4:35b-a3b"]
    assert s["model_usage"][0]["error_type"] == "ProviderError"
    assert s["state"] == "succeeded"
    assert len(stub.sessions) == 1


def test_no_route_failure_before_output_also_falls_back(svc, stub):
    """Live 2.6.5 behaviour: 'Model unavailable' arrives only as an idle message error."""
    stub.fail_mode = "idle"
    stub.fail_models.add("claude-agent/opus")
    t = start(svc)
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "running" and s["fallback_active"] == 1
    fb = [e for e in s["events"] if e["kind"] == "model_fallback"][0]["detail"]
    assert fb["from_model"] == "claude-agent/opus" and fb["error_type"] == "ProviderError"
    assert stub.sessions[t["session_id"]]["model"]["providerID"] == "ollama-local"


def test_fallback_failure_is_reported_failed(svc, stub):
    stub.fail_models.update({"claude-agent/opus", "ollama-local/qwen4:35b-a3b"})
    t = start(svc)
    svc.get_task_status(t["task_id"])
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "failed" and s["error"]["code"] == "BACKEND_ERROR"


# skills ---------------------------------------------------------------------------------------------
def test_attaches_only_skills_opencode_loaded(svc, stub, research_root):
    d = str(research_root / "alpha")
    stub.skills[d] = [{"id": "latex-equation-integrity-checker", "name": "latex-equation-integrity-checker",
                       "path": d + "/.opencode/skills/latex-equation-integrity-checker/SKILL.md", "content": ""}]
    t = start(svc)
    s = svc.get_task_status(t["task_id"])
    assert s["routed_skills"] == ["latex-equation-integrity-checker", "latex-equation-resolver"]
    assert s["attached_skills"] == ["latex-equation-integrity-checker"]
    item = stub.inbox[derive_message_id(t["task_id"], "initial")]
    assert [x["id"] for x in item["payload"]["skills"]] == ["latex-equation-integrity-checker"]
    assert "latex-equation-resolver: .agent/shared/skills/latex-equation-resolver/SKILL.md" in item["payload"]["text"]
    assert stub.skill_queries[d] >= 2  # retried past the empty first snapshot


def test_state_mapping_table():
    info = {"time": {"created": 1, "updated": 1, "idle": 10}, "outcome": "succeeded"}
    assert session_backend_state(None, False, [], None)[0] == "missing"
    assert session_backend_state(info, False, [{"id": "p"}], None)[0] == "waiting_for_approval"
    assert session_backend_state(info, True, [], None)[0] == "running"
    assert session_backend_state(info, False, [], 20)[0] == "pending"
    assert session_backend_state(info, False, [], 5, inbox_count=1)[0] == "pending"
    assert session_backend_state(info, False, [], 5)[0] == "turn_succeeded"
    assert session_backend_state(dict(info, outcome="failed"), False, [], 5)[0] == "turn_failed"
    assert session_backend_state(dict(info, outcome="interrupted"), False, [], 5)[0] == "interrupted"
    archived = {"time": {"created": 1, "updated": 1, "archived": 3}}
    assert session_backend_state(archived, False, [], None)[0] == "archived"


def test_password_never_in_outputs(svc, stub):
    t = start(svc)
    blob = json.dumps([svc.get_task_status(t["task_id"]), svc.model_policy(), svc.list_tasks()])
    assert stub.password not in blob
    dump = "\n".join(svc.store.db.iterdump())
    assert stub.password not in dump


def test_non_loopback_base_url_refused(tmp_path, research_root):
    with pytest.raises(RcpError) as err:
        make_config(tmp_path, research_root, None,
                    opencode={"base_url": "https://remote.tunnel.example", "service_file": "x"})
    assert err.value.code == "CONFIG_INVALID"


def test_model_policy_report(svc):
    report = svc.model_policy()
    assert report["default"]["listed"] and report["default"]["status"] == "active"
    assert report["fallback"]["listed"]
    assert "opencode" in report["refused_providers"] and "ollama-laptop" in report["refused_providers"]
    assert "claude-agent/claude-opus-5" not in report["available_allowed"]  # deprecated


# reading the answer back (P3 finding) -------------------------------------------------------------
def test_task_output_returns_latest_assistant_text(svc, stub):
    t = start(svc, key="out-1")
    out = svc.get_task_output(t["task_id"])
    assert out["text"] == "" and out["message_id"] is None  # no text yet: stub reply had none
    svc.send_task_message(t["task_id"], "summarize", "out-1-fu")
    stub.finish(t["session_id"], text="- milestone: freeze candidate\n- pending: GPU verification")
    out = svc.get_task_output(t["task_id"])
    assert out["text"].startswith("- milestone") and out["model"] == "claude-agent/opus"
    assert out["session_id"] == t["session_id"] and out["truncated"] is False
    short = svc.get_task_output(t["task_id"], max_chars=5)
    assert short["text"] == "- mil" and short["truncated"] is True
    assert stub.violations == []


def test_task_output_rejects_bad_limit_and_unknown_task(svc):
    with pytest.raises(RcpError) as e:
        svc.get_task_output("t-missing")
    assert e.value.code == "TASK_NOT_FOUND"
    t = start(svc, key="out-2")
    with pytest.raises(RcpError) as e:
        svc.get_task_output(t["task_id"], max_chars=0)
    assert e.value.code == "INVALID_ARGUMENT"


# OpenCode project menu ------------------------------------------------------------------------
def test_sync_backend_projects_registers_git_projects_once(svc, stub, research_root):
    preview = svc.sync_backend_projects(dry_run=True)
    assert stub.projects == {} and preview["counts"].get("would_register", 0) >= 2
    first = svc.sync_backend_projects()
    registered = {r["directory"] for r in first["projects"] if r["action"] == "registered"}
    assert str(research_root / "alpha") in registered and str(research_root / "beta") in registered
    assert set(stub.projects) == registered
    again = svc.sync_backend_projects()
    assert again["counts"].get("registered", 0) == 0
    assert again["counts"]["already_present"] == len(registered)
    assert stub.violations == []
