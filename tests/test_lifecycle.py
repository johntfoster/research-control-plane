"""Worktree closing/sweeping, session visibility and adoption, default read access, reader/writer roles."""

import json
import time
from pathlib import Path

import pytest

from research_control_plane.backends.opencode import OpenCodeBackend
from research_control_plane.errors import RcpError
from research_control_plane.policy import permission_ruleset
from research_control_plane.service import Service
from research_control_plane.store import Store
from research_control_plane.worktrees import SNAPSHOT_MAX_UNTRACKED_BYTES

from conftest import git, make_config


def writer(svc, key="w", objective="edit the notes", **kw):
    return svc.start_project_task("alpha", objective, "writer", key, **kw)


def forks(stub):
    return [c for c in stub.calls if c[0] == "post" and c[1].endswith("/fork")]


def initial_text(stub, session_id):
    return [i for i in stub.inbox.values() if i["sessionID"] == session_id][0]["payload"]["text"]


# success rule -------------------------------------------------------------------------------------
def test_uncommitted_work_blocks_success(svc, stub):
    stub.auto_complete = False
    t = writer(svc)
    (Path(t["worktree"]) / "notes.md").write_text("draft")
    stub.finish(t["session_id"])
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "waiting_for_review" and "uncommitted changes in the worktree" in s["state_reason"]
    assert "notes.md" in s["state_reason"]


def test_clean_committed_write_task_succeeds(svc, stub):
    stub.auto_complete = False
    t = writer(svc)
    (Path(t["worktree"]) / "notes.md").write_text("draft")
    git(Path(t["worktree"]), "add", "notes.md")
    git(Path(t["worktree"]), "commit", "-q", "-m", "notes")
    stub.finish(t["session_id"])
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "succeeded" and s["state_reason"] == "backend turn succeeded; worktree clean"


# close ----------------------------------------------------------------------------------------------
def test_close_archives_uncommitted_and_ignored_work_without_committing(svc, stub, research_root):
    t = writer(svc)
    wt = Path(t["worktree"])
    (wt / ".gitignore").write_text(".agent-runtime/\nbuild/\n")
    git(wt, "add", ".gitignore")
    git(wt, "commit", "-q", "-m", "ignore")
    (wt / "notes.md").write_text("unsaved idea")
    (wt / "paper/main.tex").write_text("changed\n")
    (wt / ".agent-runtime/private").mkdir(parents=True)
    (wt / ".agent-runtime/private/response.pdf").write_text("private")
    (wt / "build").mkdir()
    (wt / "build/main.aux").write_text("cache")
    repo = research_root / "alpha"
    tip = git(repo, "rev-parse", t["branch"])
    out = svc.close_task(t["task_id"], reason="done")
    c = out["close"]
    assert c["status"] == "closed" and c["worktree_removed"] and c["branch_kept"] and not c["branch_deleted"]
    assert git(repo, "rev-parse", t["branch"]) == tip  # nothing committed on the task's behalf
    assert c["saved_uncommitted"] == ["paper/main.tex"] and c["saved_untracked"] == ["notes.md"]
    assert c["saved_ignored"] == [".agent-runtime/"]
    archive = Path(c["archive"])
    assert "changed" in (archive / "uncommitted.patch").read_text()
    assert (archive / "untracked/notes.md").read_text() == "unsaved idea"
    assert (archive / "ignored/.agent-runtime/private/response.pdf").read_text() == "private"
    assert not (archive / "ignored/build").exists()  # caches are not archived
    assert not wt.exists() and out["closed"] is True
    assert git(repo, "status", "--porcelain") == "" and git(repo, "branch", "--show-current") == "main"
    again = svc.close_task(t["task_id"])  # idempotent
    assert again["close"] == c


def test_close_deletes_merged_or_empty_branches(svc, stub, research_root):
    repo = research_root / "alpha"
    empty = writer(svc, key="e")
    assert svc.close_task(empty["task_id"])["close"]["branch_deleted"] is True
    merged = writer(svc, key="m")
    (Path(merged["worktree"]) / "x.md").write_text("x")
    git(Path(merged["worktree"]), "add", "x.md")
    git(Path(merged["worktree"]), "commit", "-q", "-m", "x")
    git(repo, "merge", "-q", "--ff-only", merged["branch"])
    c = svc.close_task(merged["task_id"])["close"]
    assert c["branch_deleted"] and c["merged_into"] == ["main"]
    assert git(repo, "branch", "--list", "rcp/*") == ""


def test_close_discard_drops_work_and_branch(svc, stub, research_root):
    t = writer(svc)
    (Path(t["worktree"]) / "junk.md").write_text("junk")
    c = svc.close_task(t["task_id"], discard=True)["close"]
    assert c["archive"] is None and c["branch_deleted"] and c["discarded"]
    assert git(research_root / "alpha", "branch", "--list", t["branch"]) == ""


def test_close_refuses_active_task_and_leaves_large_untracked_files(svc, stub):
    stub.auto_complete = False
    t = writer(svc)
    with pytest.raises(RcpError) as err:
        svc.close_task(t["task_id"])
    assert err.value.code == "TASK_ACTIVE"
    stub.finish(t["session_id"])
    svc.get_task_status(t["task_id"])
    big = Path(t["worktree"]) / "big.bin"
    big.write_bytes(b"\0" * (SNAPSHOT_MAX_UNTRACKED_BYTES + 1))
    c = svc.close_task(t["task_id"])["close"]
    assert c["status"] == "needs_attention" and c["large_untracked"] == ["big.bin"]
    assert big.exists() and svc.get_task_status(t["task_id"], refresh=False)["closed"] is False


def test_follow_up_reopens_a_closed_task_from_its_branch(svc, stub):
    t = writer(svc)
    (Path(t["worktree"]) / "notes.md").write_text("keep me")
    (Path(t["worktree"]) / "paper/main.tex").write_text("edited\n")
    svc.close_task(t["task_id"])
    r = svc.send_task_message(t["task_id"], "one more thing", "f1")
    assert r["session_id"] == t["session_id"]
    assert (Path(t["worktree"]) / "notes.md").read_text() == "keep me"
    assert (Path(t["worktree"]) / "paper/main.tex").read_text() == "edited\n"  # patch re-applied
    assert svc.get_task_status(t["task_id"], refresh=False)["closed"] is False


def test_follow_up_to_closed_task_with_deleted_branch_is_refused(svc, stub):
    t = writer(svc)
    svc.close_task(t["task_id"])  # empty branch -> deleted
    with pytest.raises(RcpError) as err:
        svc.send_task_message(t["task_id"], "more", "f1")
    assert err.value.code == "TASK_CLOSED"


# sweep / report -------------------------------------------------------------------------------------
def test_sweep_closes_old_finished_tasks_and_lists_waiting_ones(svc, stub, tmp_path):
    done = writer(svc, key="done")
    assert svc.get_task_status(done["task_id"])["state"] == "succeeded"
    # e.g. a task that succeeded under the old rule but left edits behind: the sweep saves them
    (Path(done["worktree"]) / "a.md").write_text("a")
    stub.auto_complete = False
    waiting = writer(svc, key="wait", objective="something else")
    (Path(waiting["worktree"]) / "b.md").write_text("b")
    stub.finish(waiting["session_id"])
    assert svc.get_task_status(waiting["task_id"])["state"] == "waiting_for_review"
    stray = tmp_path / "worktrees/alpha/t-0000000000000000"
    stray.mkdir(parents=True)

    assert svc.sweep()["would_close"] == []  # too recent
    svc.clock = lambda: time.time() + 3 * 86400
    dry = svc.sweep()
    assert [r["task_id"] for r in dry["would_close"]] == [done["task_id"]] and dry["closed"] == []
    assert Path(done["worktree"]).exists()
    applied = svc.sweep(dry_run=False)
    assert [r["task_id"] for r in applied["closed"]] == [done["task_id"]]
    assert applied["closed"][0]["close"]["saved_untracked"] == ["a.md"] and applied["closed"][0]["close"]["branch_kept"]
    assert [r["task_id"] for r in applied["needs_attention"]] == [waiting["task_id"]]
    assert applied["untracked_folders"] == [str(stray)]
    assert not Path(done["worktree"]).exists() and Path(waiting["worktree"]).exists()


def test_auto_sweep_runs_with_reconcile(tmp_path, research_root, stub):
    config = make_config(tmp_path, research_root, stub, worktrees={"retention_days": 0, "auto_sweep": True})
    svc = Service(config, Store(config.db_path), OpenCodeBackend(config["opencode"]))
    t = writer(svc)
    svc.get_task_status(t["task_id"])
    out = svc.reconcile_all()
    assert [r["task_id"] for r in out["sweep"]["closed"]] == [t["task_id"]]


def test_worktree_report_covers_rcp_and_other_worktrees(svc, stub, research_root, tmp_path):
    t = writer(svc)
    repo = research_root / "alpha"
    other = tmp_path / "elsewhere/feature"
    git(repo, "worktree", "add", "-q", "-b", "feature", str(other))
    (other / "wip.md").write_text("wip")
    report = svc.worktree_report()
    rows = {Path(r["path"]).name: r for r in report["worktrees"]}
    assert rows[t["task_id"]]["owner"] == "rcp" and rows[t["task_id"]]["task_id"] == t["task_id"]
    assert rows[t["task_id"]]["suggest"].startswith("remove: clean")
    assert rows["feature"]["owner"] == "other" and rows["feature"]["suggest"] == "review: uncommitted work"
    assert git(repo, "status", "--porcelain") == ""  # report never writes


def test_retire_worktree_archives_ignored_files_and_keeps_branch(svc, stub, research_root, tmp_path):
    repo = research_root / "alpha"
    old = tmp_path / "elsewhere/old"
    git(repo, "worktree", "add", "-q", "-b", "old-work", str(old))
    (old / ".git/info").mkdir(parents=True, exist_ok=True) if (old / ".git").is_dir() else None
    git(repo, "config", "core.excludesFile", str(tmp_path / "excludes"))
    (tmp_path / "excludes").write_text(".agent-runtime/\n")
    (old / ".agent-runtime").mkdir()
    (old / ".agent-runtime/review.md").write_text("private review")
    (old / "build/sealed").mkdir(parents=True)
    (old / "build/sealed/evidence.csv").write_text("x")
    (old / "build/scratch.o").write_text("cache")
    (tmp_path / "excludes").write_text(".agent-runtime/\nbuild/\n")
    (old / "build/sealed").chmod(0o555)
    out = svc.retire_worktree(str(old), reason="test")
    assert out["action"] == "removed folder" and out["branch_kept"] and not old.exists()
    assert (Path(out["archive"]) / "ignored/.agent-runtime/review.md").read_text() == "private review"
    assert (Path(out["archive"]) / "ignored/build/sealed/evidence.csv").read_text() == "x"  # sealed kept
    assert not (Path(out["archive"]) / "ignored/build/scratch.o").exists()
    assert git(repo, "branch", "--list", "old-work").strip() == "old-work"
    dirty = tmp_path / "elsewhere/dirty"
    git(repo, "worktree", "add", "-q", "-b", "dirty-work", str(dirty))
    (dirty / "wip.md").write_text("wip")
    with pytest.raises(RcpError) as err:
        svc.retire_worktree(str(dirty))
    assert err.value.code == "WORKTREE_ERROR" and dirty.exists()
    t = writer(svc)
    with pytest.raises(RcpError) as err:
        svc.retire_worktree(t["worktree"])
    assert err.value.code == "TASK_ACTIVE"
    gone = tmp_path / "elsewhere/gone"
    git(repo, "worktree", "add", "-q", "-b", "gone-work", str(gone))
    import shutil; shutil.rmtree(gone)
    assert svc.retire_worktree(str(gone))["action"].startswith("pruned")
    assert "gone" not in git(repo, "worktree", "list")


# access / roles -------------------------------------------------------------------------------------
def test_default_read_access_allows_reads_only(tmp_path, research_root, stub):
    config = make_config(tmp_path, research_root, stub, projects={}, default_read_access=True)
    svc = Service(config, Store(config.db_path), OpenCodeBackend(config["opencode"]))
    assert svc.start_project_task("alpha", "summarise", "reader", "r")["write"] is False
    with pytest.raises(RcpError) as err:
        svc.start_project_task("alpha", "edit", "writer", "w")
    assert err.value.code == "PROJECT_NOT_ENABLED"
    assert {p["id"]: p["read_access"] for p in svc.list_projects()["projects"]} == {"alpha": True, "beta": True}


def test_reader_and_writer_roles(svc, stub):
    r = svc.start_project_task("alpha", "look", "reader", "r")
    w = writer(svc)
    assert r["write"] is False and r["worktree"] is None
    assert w["write"] is True and w["branch"] == f"rcp/{w['task_id']}"


# sessions ---------------------------------------------------------------------------------------------
def test_list_and_read_sessions_of_any_origin(svc, stub, research_root):
    human = stub.human_session(str(research_root / "alpha"))
    t = svc.start_project_task("alpha", "look", "reader", "r")
    stub.human_session(str(research_root / "beta"))
    listed = svc.list_project_sessions("alpha")
    origins = {s["session_id"]: s["origin"] for s in listed["sessions"]}
    assert origins == {human: "human", t["session_id"]: "rcp"}
    assert [s["session_id"] for s in svc.list_project_sessions("alpha", include_rcp=False)["sessions"]] == [human]
    tr = svc.read_session(human)
    assert tr["project_id"] == "alpha" and tr["origin"] == "human"
    assert [(m["role"], m["text"]) for m in tr["messages"]] == [("user", "please look at eq. 3"),
                                                                 ("assistant", "eq. 3 is fine")]
    assert svc.read_session(human, max_chars=5)["truncated"] is True


def test_sessions_outside_the_research_roots_are_refused(svc, stub, tmp_path):
    outside = stub.human_session(str(tmp_path))
    for call in (lambda: svc.read_session(outside),
                 lambda: svc.adopt_session(outside, "continue", "reader", "a")):
        with pytest.raises(RcpError) as err:
            call()
        assert err.value.code == "PATH_ESCAPE"


def test_adopt_as_reader_forks_and_never_touches_the_original(svc, stub, research_root):
    alpha = str(research_root / "alpha")
    human = stub.human_session(alpha)
    before = json.dumps(stub.sessions[human], sort_keys=True), json.dumps(stub.messages[human])
    t = svc.adopt_session(human, "double-check the sign of eq. 3", "reader", "a1")
    fork = stub.sessions[t["session_id"]]
    assert t["source_session_id"] == human and t["session_id"] != human and fork["fork"]["sessionID"] == human
    assert fork["location"]["directory"] == alpha and t["worktree"] is None
    assert fork["permissions"] == permission_ruleset(alpha, False, "deny")  # not the source's allow-all
    assert fork["metadata"]["adopted_from"] == human and fork["metadata"]["rcp_task_id"] == t["task_id"]
    assert fork["model"] == {"providerID": "claude-agent", "id": "opus"}
    text = initial_text(stub, t["session_id"])
    assert "copy (fork) of session " + human in text and "double-check the sign" in text
    assert (json.dumps(stub.sessions[human], sort_keys=True), json.dumps(stub.messages[human])) == before
    assert not [c for c in stub.calls if human in c[1] and c[0] != "get" and not c[1].endswith("/fork")]
    again = svc.adopt_session(human, "double-check the sign of eq. 3", "reader", "a1")
    assert again["duplicate"] and again["session_id"] == t["session_id"] and len(forks(stub)) == 1
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "succeeded"
    # only the task's own turn counts; the copied history (the original's reply) does not
    assert [u["model"] for u in s["model_usage"]] == ["claude-agent/opus"]


def test_adopt_as_writer_moves_fork_to_worktree_with_uncommitted_edits(svc, stub, research_root):
    repo = research_root / "alpha"
    (repo / "paper/main.tex").write_text("my unfinished edit\n")
    (repo / "scratch.txt").write_text("untracked")
    human = stub.human_session(str(repo))
    t = svc.adopt_session(human, "finish my edit and commit it", "writer", "a2")
    wt = Path(t["worktree"])
    assert stub.sessions[t["session_id"]]["location"]["directory"] == str(wt)
    assert stub.sessions[human]["location"]["directory"] == str(repo)
    assert (wt / "paper/main.tex").read_text() == "my unfinished edit\n"
    assert git(wt, "status", "--porcelain") == "M paper/main.tex"
    assert not (wt / "scratch.txt").exists()
    text = initial_text(stub, t["session_id"])
    assert "paper/main.tex" in text and "NOT carried over: scratch.txt" in text and str(repo) in text
    # the original checkout is exactly as John left it
    assert git(repo, "status", "--porcelain").splitlines() == ["M paper/main.tex", "?? scratch.txt"]  # strip()ed
    assert git(repo, "branch", "--show-current") == "main"
    s = svc.get_task_status(t["task_id"])
    assert s["state"] == "waiting_for_review" and "uncommitted" in s["state_reason"]


def test_adopt_recovers_an_interrupted_fork_without_forking_twice(svc, stub, research_root):
    human = stub.human_session(str(research_root / "alpha"))
    t = svc.adopt_session(human, "review", "reader", "a3")
    svc.store.update_task(t["task_id"], state="starting", session_id="pending:" + t["task_id"])
    svc.store.db.execute("DELETE FROM turns")
    again = svc.adopt_session(human, "review", "reader", "a3")
    assert again["session_id"] == t["session_id"] and len(forks(stub)) == 1


def test_adopted_writer_task_closes_like_any_other(svc, stub, research_root):
    human = stub.human_session(str(research_root / "alpha"))
    t = svc.adopt_session(human, "write notes", "writer", "a4")
    (Path(t["worktree"]) / "notes.md").write_text("n")
    svc.get_task_status(t["task_id"])
    c = svc.close_task(t["task_id"])["close"]
    assert c["worktree_removed"] and c["branch_kept"] and c["saved_untracked"] == ["notes.md"]
