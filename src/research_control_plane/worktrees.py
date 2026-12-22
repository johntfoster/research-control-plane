"""Per-task Git worktrees for write tasks. The primary checkout is never written.

Lifecycle: ``ensure_worktree`` creates ``<root>/<project>/<task-id>`` on branch
``rcp/<task-id>``; ``close_worktree`` saves any uncommitted work as a commit on that branch,
removes the folder, and deletes the branch only when another (non-``rcp/``) branch already
contains it. Nothing unmerged is deleted unless the caller explicitly discards it.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .errors import RcpError
from .policy import contained

BRANCH_PREFIX = "rcp/"
TASK_ID_RE = re.compile(r"^t-[0-9a-f]{12,32}$")
# Untracked files above this size are not swept into a snapshot commit (build outputs, data).
SNAPSHOT_MAX_UNTRACKED_BYTES = 5 * 1024 * 1024
SNAPSHOT_IDENTITY = ("research-control-plane", "rcp@localhost")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # --no-optional-locks: read commands never refresh (write) another checkout's index.
    return subprocess.run(["git", "--no-optional-locks", "-C", str(cwd), *args],
                          capture_output=True, text=True, check=False)


def ensure_worktree(project_dir: Path, worktree_root: Path, project_id: str, task_id: str,
                    base: str | None = None) -> dict[str, str]:
    """Create (or adopt, on retry) ``<root>/<project>/<task-id>`` on branch ``rcp/<task-id>``."""
    if not TASK_ID_RE.match(task_id):
        raise RcpError("WORKTREE_ERROR", "invalid task id for a branch name", task_id=task_id)
    worktree_root.mkdir(parents=True, exist_ok=True)
    root = worktree_root.resolve()
    if root.is_relative_to(project_dir.resolve()):
        raise RcpError("WORKTREE_ERROR", "worktree_root must not be inside the primary checkout")
    path = root / project_id / task_id
    contained(path.parent, [root])
    branch = BRANCH_PREFIX + task_id
    if path.exists():
        current = _git(path, "branch", "--show-current").stdout.strip()
        top = _git(path, "rev-parse", "--show-toplevel").stdout.strip()
        if current != branch or Path(top).resolve() != path.resolve():
            raise RcpError("WORKTREE_ERROR", "existing path is not this task's worktree", path=str(path))
        head = _git(path, "rev-parse", "HEAD").stdout.strip()
        return {"worktree": str(path), "branch": branch, "base_commit": _merge_base(path, base) or head}
    base_ref = base or _git(project_dir, "rev-parse", "HEAD").stdout.strip()
    if not base_ref:
        raise RcpError("WORKTREE_ERROR", "project has no commit to branch from", project=str(project_dir))
    exists = branch_exists(project_dir, branch)
    args = ["worktree", "add", str(path), branch] if exists else ["worktree", "add", "-b", branch, str(path), base_ref]
    proc = _git(project_dir, *args)
    if proc.returncode:
        raise RcpError("WORKTREE_ERROR", "git worktree add failed", stderr=proc.stderr.strip()[-500:])
    return {"worktree": str(path), "branch": branch, "base_commit": base_ref}


def _merge_base(path: Path, base: str | None) -> str | None:
    if not base:
        return None
    return _git(path, "merge-base", "HEAD", base).stdout.strip() or None


def branch_exists(repo: Path, branch: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0


def head_commit(repo: Path) -> str | None:
    return _git(repo, "rev-parse", "HEAD").stdout.strip() or None


def dirty_files(path: Path) -> list[str]:
    """Uncommitted changes (tracked edits and untracked, non-ignored files) in a checkout."""
    proc = _git(path, "status", "--porcelain", "--untracked-files=all")
    if proc.returncode:
        raise RcpError("WORKTREE_ERROR", "git status failed", path=str(path), stderr=proc.stderr.strip()[-300:])
    return [line[3:] for line in proc.stdout.splitlines() if line.strip()]


def uncommitted_diff(path: Path) -> tuple[str, list[str]]:
    """Read-only: binary diff of tracked changes against HEAD, plus untracked file names."""
    diff = _git(path, "diff", "--binary", "HEAD").stdout
    untracked = _git(path, "ls-files", "--others", "--exclude-standard").stdout.split()
    return diff, untracked


def apply_diff(path: Path, diff: str) -> None:
    if not diff.strip():
        return
    proc = subprocess.run(["git", "-C", str(path), "apply", "--whitespace=nowarn", "-"], input=diff,
                          capture_output=True, text=True, check=False)
    if proc.returncode:
        raise RcpError("WORKTREE_ERROR", "could not carry uncommitted changes into the task worktree",
                       stderr=proc.stderr.strip()[-500:])


def commits_ahead(repo: Path, branch: str, base: str | None) -> int | None:
    if not base:
        return None
    out = _git(repo, "rev-list", "--count", f"{base}..refs/heads/{branch}").stdout.strip()
    return int(out) if out.isdigit() else None


def contained_in_other_branch(repo: Path, branch: str) -> list[str]:
    """Non-``rcp/`` local branches that already contain ``branch``'s tip (i.e. it is merged)."""
    tip = _git(repo, "rev-parse", f"refs/heads/{branch}").stdout.strip()
    if not tip:
        return []
    out = _git(repo, "for-each-ref", "--format=%(refname:short)", "--contains", tip, "refs/heads/").stdout
    return [b for b in out.split() if b != branch and not b.startswith(BRANCH_PREFIX)]


def snapshot(path: Path, message: str) -> dict[str, Any]:
    """Commit all uncommitted work in a task worktree so removing the folder loses nothing.

    Tracked edits and untracked files up to SNAPSHOT_MAX_UNTRACKED_BYTES are committed (hooks
    skipped: this is a save point on the task branch, not a reviewed commit). Larger untracked
    files are left in place and reported; the caller must not remove the folder then.
    """
    files = dirty_files(path)
    if not files:
        return {"committed": None, "skipped_large": []}
    untracked = _git(path, "ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0")
    small, large = [], []
    for rel in filter(None, untracked):
        size = (path / rel).stat().st_size if (path / rel).is_file() else 0
        (large if size > SNAPSHOT_MAX_UNTRACKED_BYTES else small).append(rel)
    for args in (["add", "-u"], *(["add", "--", *small[i:i + 200]] for i in range(0, len(small), 200))):
        proc = _git(path, *args)
        if proc.returncode:
            raise RcpError("WORKTREE_ERROR", "git add failed during snapshot", stderr=proc.stderr.strip()[-300:])
    if not _git(path, "diff", "--cached", "--quiet").returncode:
        return {"committed": None, "skipped_large": large}
    ident = [] if _git(path, "config", "user.email").stdout.strip() else [
        "-c", f"user.name={SNAPSHOT_IDENTITY[0]}", "-c", f"user.email={SNAPSHOT_IDENTITY[1]}"]
    proc = subprocess.run(["git", "-C", str(path), *ident, "commit", "--no-verify", "-q", "-m", message],
                          capture_output=True, text=True, check=False)
    if proc.returncode:
        raise RcpError("WORKTREE_ERROR", "snapshot commit failed", stderr=proc.stderr.strip()[-300:])
    return {"committed": head_commit(path), "skipped_large": large}


def remove_worktree(project_dir: Path, path: Path) -> None:
    """Remove a task worktree folder. Callers check it is clean first; ``--force`` is needed
    only because Git refuses to remove worktrees that contain submodules."""
    if path.exists():
        proc = _git(project_dir, "worktree", "remove", "--force", str(path))
        if proc.returncode:
            raise RcpError("WORKTREE_ERROR", "git worktree remove failed", stderr=proc.stderr.strip()[-300:])
    _git(project_dir, "worktree", "prune")
    if path.parent.exists() and not any(path.parent.iterdir()):
        path.parent.rmdir()


def delete_branch(repo: Path, branch: str) -> None:
    if not branch.startswith(BRANCH_PREFIX):
        raise RcpError("WORKTREE_ERROR", "refusing to delete a branch the control plane does not own", branch=branch)
    proc = _git(repo, "branch", "-D", branch)
    if proc.returncode:
        raise RcpError("WORKTREE_ERROR", "git branch -D failed", stderr=proc.stderr.strip()[-300:])


def dir_size(path: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def list_worktrees(repo: Path) -> list[dict[str, Any]]:
    """Every linked (non-primary) worktree of ``repo`` with its branch, state and size."""
    out = _git(repo, "worktree", "list", "--porcelain").stdout
    entries, cur = [], {}
    for line in out.splitlines() + [""]:
        if not line:
            if cur:
                entries.append(cur)
            cur = {}
            continue
        key, _, value = line.partition(" ")
        cur[key] = value or True
    primary = repo.resolve()
    rows = []
    for e in entries:
        path = Path(e["worktree"])
        if path.resolve() == primary:
            continue
        branch = str(e.get("branch", "")).removeprefix("refs/heads/") or None
        row: dict[str, Any] = {"path": str(path), "branch": branch, "exists": path.exists(),
                               "prunable": bool(e.get("prunable")), "in_tmp": str(path).startswith("/tmp/")}
        if path.exists():
            try:
                row["dirty_files"] = len(dirty_files(path))
            except RcpError:
                row["dirty_files"] = None
            row["size_bytes"] = dir_size(path)
        if branch:
            row["merged_into"] = contained_in_other_branch(repo, branch)
            row["ahead_of_primary_head"] = commits_ahead(repo, branch, head_commit(repo))
        elif isinstance(e.get("HEAD"), str):  # detached: is its commit on any branch?
            out = _git(repo, "for-each-ref", "--format=%(refname:short)", "--contains", e["HEAD"],
                       "refs/heads/").stdout
            row.update(detached=True, merged_into=out.split())
        rows.append(row)
    return rows


def git_repos_under(roots: list[Path], skip: set[str]) -> list[Path]:
    repos = []
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if child.name in skip or child.name.startswith("."):
                continue
            if (child / ".git").exists():
                repos.append(child)
    return repos
