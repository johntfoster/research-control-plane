"""Artifact records: files or directories with sha256, linked to task, project and commit."""

from __future__ import annotations

import hashlib
import mimetypes
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import RcpError
from .policy import relative_inside

KINDS = {"pdf", "preprint_site", "html_report", "markdown_note", "figure", "data", "log"}
LINK_KINDS = {"pdf": "html_preview", "preprint_site": "pdf", "html_report": "pdf"}
MAX_FILES = 5000


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_tree(root: Path) -> tuple[str, list[dict[str, Any]]]:
    """Per-file sha256 plus an aggregate digest over (relative path, file digest)."""
    files = []
    for item in sorted(p for p in root.rglob("*") if p.is_file() or p.is_symlink()):
        if item.is_symlink():
            raise RcpError("ARTIFACT_INVALID", "symlinks are not allowed inside artifact directories",
                           path=str(item.relative_to(root)))
        files.append({"path": item.relative_to(root).as_posix(), "sha256": sha256_file(item),
                      "bytes": item.stat().st_size})
        if len(files) > MAX_FILES:
            raise RcpError("ARTIFACT_INVALID", "artifact directory has too many files")
    aggregate = hashlib.sha256()
    for entry in files:
        aggregate.update(entry["path"].encode() + b"\0" + entry["sha256"].encode() + b"\n")
    return aggregate.hexdigest(), files


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "--no-optional-locks", "-C", str(cwd), *args],
                          capture_output=True, text=True, check=False).stdout.strip()


def build_record(*, base: Path, project_id: str, task_id: str | None, record: dict[str, Any],
                 classification: str | None) -> dict[str, Any]:
    kind = record.get("kind")
    if kind not in KINDS:
        raise RcpError("ARTIFACT_INVALID", "unknown artifact kind", kind=kind, known=sorted(KINDS))
    url = record.get("delivery_url")
    if url is not None:
        try:
            parsed = urlsplit(url)
            port = parsed.port
            valid = (parsed.scheme == "https" and parsed.hostname
                     and parsed.hostname.endswith(".ts.net") and parsed.username is None
                     and not parsed.query and not parsed.fragment
                     and (port is None or port > 0)
                     and not any(c.isspace() or ord(c) < 32 or c == "\\" for c in url))
        except (ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise RcpError("ARTIFACT_INVALID", "delivery URL must be HTTPS on a tailnet DNS name without credentials, query or fragment")
    rel = str(record.get("relative_path", ""))
    path = relative_inside(base, rel)
    if not path.exists():
        raise RcpError("ARTIFACT_INVALID", "artifact path does not exist", relative_path=rel)
    if path.is_dir():
        if kind not in ("preprint_site", "html_report", "data", "figure"):
            raise RcpError("ARTIFACT_INVALID", f"kind {kind} must be a single file")
        digest, files = hash_tree(path)
        if kind == "preprint_site" and not (path / "index.html").is_file():
            raise RcpError("ARTIFACT_INVALID", "preprint_site directory needs index.html")
        media_type = "inode/directory"
    else:
        digest, files = sha256_file(path), []
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if kind == "pdf" and media_type != "application/pdf":
            raise RcpError("ARTIFACT_INVALID", "pdf artifact must be a .pdf file", media_type=media_type)
    commit = _git(base, "rev-parse", "HEAD") or None
    dirty = bool(_git(base, "status", "--porcelain=v1", "--", rel))
    return {
        "artifact_id": "art-" + uuid.uuid4().hex[:16],
        "task_id": task_id,
        "project_id": project_id,
        "kind": kind,
        "title": record.get("title"),
        "relative_path": Path(rel).as_posix(),
        "root": str(base),
        "media_type": media_type,
        "is_directory": int(path.is_dir()),
        "sha256": digest,
        "files": files,
        "source_commit": commit,
        "source_dirty": int(dirty),
        "build_profile": record.get("build_profile"),
        "links": {},
        "delivery_url": url,
        "classification": classification,
        "review_state": "unreviewed",
        "created_at": time.time(),
    }
