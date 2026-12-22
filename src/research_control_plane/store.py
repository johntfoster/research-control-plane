"""SQLite task/artifact store (outside Git). WAL, BEGIN IMMEDIATE writes, versioned migrations."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

MIGRATIONS: list[str] = [
    # 1: tasks, turns, events, artifacts
    """
    CREATE TABLE tasks (
        task_id TEXT PRIMARY KEY,
        idempotency_key TEXT NOT NULL UNIQUE,
        request_hash TEXT NOT NULL,
        project_id TEXT NOT NULL,
        requester TEXT,
        objective TEXT NOT NULL,
        role TEXT NOT NULL,
        agent TEXT NOT NULL,
        write INTEGER NOT NULL,
        model_provider TEXT NOT NULL,
        model_id TEXT NOT NULL,
        deliverables TEXT NOT NULL DEFAULT '[]',
        routed_skills TEXT NOT NULL DEFAULT '[]',
        attached_skills TEXT NOT NULL DEFAULT '[]',
        profiles TEXT NOT NULL DEFAULT '[]',
        project_dir TEXT NOT NULL,
        directory TEXT NOT NULL,
        worktree TEXT,
        branch TEXT,
        base_commit TEXT,
        session_id TEXT NOT NULL UNIQUE,
        first_message_id TEXT NOT NULL,
        title TEXT NOT NULL,
        backend_identity TEXT,
        state TEXT NOT NULL,
        state_reason TEXT,
        review_state TEXT NOT NULL DEFAULT 'unreviewed',
        pending_approvals TEXT NOT NULL DEFAULT '[]',
        error TEXT,
        fallback_active INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        started_at REAL,
        deadline_at REAL,
        last_sent_at REAL,
        finished_at REAL
    );
    CREATE INDEX tasks_project ON tasks(project_id, state);
    CREATE TABLE turns (
        message_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks(task_id),
        idempotency_key TEXT,
        kind TEXT NOT NULL,
        delivery TEXT NOT NULL,
        requested_model TEXT NOT NULL,
        text_sha256 TEXT NOT NULL,
        sent_at REAL,
        accepted INTEGER NOT NULL DEFAULT 0,
        UNIQUE(task_id, idempotency_key)
    );
    CREATE TABLE model_usage (
        assistant_message_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks(task_id),
        model TEXT NOT NULL,
        finish TEXT,
        error_type TEXT,
        created REAL
    );
    CREATE TABLE events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT,
        at REAL NOT NULL,
        kind TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX events_task ON events(task_id, id);
    CREATE TABLE artifacts (
        artifact_id TEXT PRIMARY KEY,
        task_id TEXT REFERENCES tasks(task_id),
        project_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        title TEXT,
        relative_path TEXT NOT NULL,
        root TEXT NOT NULL,
        media_type TEXT NOT NULL,
        is_directory INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        files TEXT NOT NULL DEFAULT '[]',
        source_commit TEXT,
        source_dirty INTEGER NOT NULL DEFAULT 0,
        build_profile TEXT,
        links TEXT NOT NULL DEFAULT '{}',
        classification TEXT,
        review_state TEXT NOT NULL DEFAULT 'unreviewed',
        created_at REAL NOT NULL,
        UNIQUE(task_id, relative_path, sha256)
    );
    """,
    # 2: optional operator-managed delivery address
    "ALTER TABLE artifacts ADD COLUMN delivery_url TEXT;",
    # 3: worktree closing; tasks adopted from an existing (e.g. human) session by forking it
    """
    ALTER TABLE tasks ADD COLUMN closed_at REAL;
    ALTER TABLE tasks ADD COLUMN close_outcome TEXT;
    ALTER TABLE tasks ADD COLUMN source_session_id TEXT;
    """,
]

JSON_FIELDS = {"deliverables", "routed_skills", "attached_skills", "profiles", "backend_identity",
               "pending_approvals", "error", "files", "links", "detail", "close_outcome"}


def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in JSON_FIELDS & out.keys():
        if isinstance(out[key], str):
            out[key] = json.loads(out[key])
    return out


def _encode(values: dict[str, Any]) -> dict[str, Any]:
    return {k: (json.dumps(v, sort_keys=True) if k in JSON_FIELDS and v is not None else v)
            for k, v in values.items()}


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        os.chmod(self.path, 0o600)
        self.db = sqlite3.connect(self.path, isolation_level=None, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=30000")
        for suffix in ("-wal", "-shm"):
            side = self.path.with_name(self.path.name + suffix)
            if side.exists():
                os.chmod(side, 0o600)
        self.migrate()

    def close(self) -> None:
        self.db.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            self.db.execute("COMMIT")

    def migrate(self) -> int:
        with self.tx() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            for index in range(version, len(MIGRATIONS)):
                for statement in filter(str.strip, MIGRATIONS[index].split(";")):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version={index + 1}")
        return len(MIGRATIONS)

    @property
    def schema_version(self) -> int:
        return self.db.execute("PRAGMA user_version").fetchone()[0]

    # tasks ---------------------------------------------------------------------------------
    def insert_task(self, db: sqlite3.Connection, task: dict[str, Any]) -> None:
        values = _encode(task)
        cols = ", ".join(values)
        db.execute(f"INSERT INTO tasks ({cols}) VALUES ({', '.join('?' * len(values))})", list(values.values()))

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any]:
        fields["updated_at"] = time.time()
        values = _encode(fields)
        with self.tx() as db:
            db.execute(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in values)} WHERE task_id = ?",
                       [*values.values(), task_id])
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return _decode(self.db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone())

    def task_by_key(self, db: sqlite3.Connection, key: str) -> dict[str, Any] | None:
        return _decode(db.execute("SELECT * FROM tasks WHERE idempotency_key = ?", (key,)).fetchone())

    def list_tasks(self, project_id: str | None = None, state: str | None = None,
                   limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM tasks WHERE 1=1", []
        if project_id:
            sql, args = sql + " AND project_id = ?", [*args, project_id]
        if state:
            sql, args = sql + " AND state = ?", [*args, state]
        sql += " ORDER BY created_at DESC, task_id LIMIT ? OFFSET ?"
        return [_decode(r) for r in self.db.execute(sql, [*args, limit, offset])]

    # turns / provenance ------------------------------------------------------------------------
    def add_turn(self, turn: dict[str, Any]) -> dict[str, Any]:
        """Insert or return the existing turn for (task, idempotency key)."""
        with self.tx() as db:
            existing = db.execute("SELECT * FROM turns WHERE task_id = ? AND idempotency_key = ?",
                                  (turn["task_id"], turn["idempotency_key"])).fetchone()
            if existing:
                return dict(existing)
            values = _encode(turn)
            db.execute(f"INSERT INTO turns ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                       list(values.values()))
            return dict(db.execute("SELECT * FROM turns WHERE message_id = ?", (turn["message_id"],)).fetchone())

    def mark_turn(self, message_id: str, **fields: Any) -> None:
        with self.tx() as db:
            db.execute(f"UPDATE turns SET {', '.join(f'{k} = ?' for k in fields)} WHERE message_id = ?",
                       [*fields.values(), message_id])

    def turns(self, task_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM turns WHERE task_id = ? ORDER BY sent_at, rowid",
                                                 (task_id,))]

    def record_model_usage(self, task_id: str, rows: list[dict[str, Any]]) -> None:
        with self.tx() as db:
            for row in rows:
                db.execute("INSERT OR REPLACE INTO model_usage VALUES (?, ?, ?, ?, ?, ?)",
                           (row["id"], task_id, row["model"], row.get("finish"), row.get("error_type"),
                            row.get("created")))

    def model_usage(self, task_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM model_usage WHERE task_id = ? ORDER BY created, assistant_message_id", (task_id,))]

    # events -----------------------------------------------------------------------------------
    def event(self, task_id: str | None, kind: str, **detail: Any) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO events (task_id, at, kind, detail) VALUES (?, ?, ?, ?)",
                       (task_id, time.time(), kind, json.dumps(detail, sort_keys=True, default=str)))

    def events(self, task_id: str, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM events WHERE task_id = ? ORDER BY id DESC LIMIT ?", (task_id, limit))
        return [_decode(r) for r in rows][::-1]

    # artifacts --------------------------------------------------------------------------------
    def insert_artifact(self, record: dict[str, Any]) -> dict[str, Any]:
        with self.tx() as db:
            existing = db.execute(
                "SELECT * FROM artifacts WHERE task_id IS ? AND relative_path = ? AND sha256 = ?",
                (record.get("task_id"), record["relative_path"], record["sha256"])).fetchone()
            if existing:
                if record.get("delivery_url") is not None:
                    db.execute("UPDATE artifacts SET delivery_url = ? WHERE artifact_id = ?",
                               (record["delivery_url"], existing["artifact_id"]))
                    return self.get_artifact(existing["artifact_id"])
                return _decode(existing)
            values = _encode(record)
            db.execute(f"INSERT INTO artifacts ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                       list(values.values()))
        return self.get_artifact(record["artifact_id"])

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        return _decode(self.db.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone())

    def set_artifact_links(self, artifact_id: str, links: dict[str, Any]) -> None:
        with self.tx() as db:
            db.execute("UPDATE artifacts SET links = ? WHERE artifact_id = ?",
                       (json.dumps(links, sort_keys=True), artifact_id))

    def list_artifacts(self, project_id: str | None = None, task_id: str | None = None,
                       limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM artifacts WHERE 1=1", []
        if project_id:
            sql, args = sql + " AND project_id = ?", [*args, project_id]
        if task_id:
            sql, args = sql + " AND task_id = ?", [*args, task_id]
        sql += " ORDER BY created_at DESC, artifact_id LIMIT ? OFFSET ?"
        return [_decode(r) for r in self.db.execute(sql, [*args, limit, offset])]
