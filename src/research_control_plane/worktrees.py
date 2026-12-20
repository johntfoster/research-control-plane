"""Per-task Git worktrees for write tasks. The primary checkout is never written."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .errors import RcpError
from .policy import contained

BRANCH_PREFIX = "rcp/"
TASK_ID_RE = re.compile(r"^t-[0-9a-f]{12,32}$")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)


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
    exists = _git(project_dir, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0
    args = ["worktree", "add", str(path), branch] if exists else ["worktree", "add", "-b", branch, str(path), base_ref]
    proc = _git(project_dir, *args)
    if proc.returncode:
        raise RcpError("WORKTREE_ERROR", "git worktree add failed", stderr=proc.stderr.strip()[-500:])
    return {"worktree": str(path), "branch": branch, "base_commit": base_ref}


def _merge_base(path: Path, base: str | None) -> str | None:
    if not base:
        return None
    return _git(path, "merge-base", "HEAD", base).stdout.strip() or None
