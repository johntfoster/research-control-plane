# Changelog

## 0.3.1 — 2026-12-22

- `close_task` no longer commits leftover work (0.3.0 committed with hooks skipped, which
  bypassed manuscript-freeze and AI-disclosure hooks). It archives uncommitted edits as a
  patch, untracked files and ignored non-cache files (such as private `.agent-runtime`
  packages) under the state dir before removing a folder; re-opening restores them.
- `retire_worktree` / `rcp retire`: remove a clean older worktree, archiving ignored files and
  keeping the branch; prunes records of folders already gone.
- `worktree_report` lists ignored files each worktree would need archived.
- Read-only (sealed) folders are always archived, even inside build trees, and are made
  writable before removal: Git otherwise deletes part of a worktree and then stops.

## 0.3.0 — 2026-12-22

- Worktree lifecycle (ADR-016): uncommitted work blocks `succeeded`; `close_task` saves
  uncommitted work as a commit, removes the folder and deletes only merged or empty
  branches; follow-ups re-open closed tasks; `sweep` (dry run by default, optional
  `worktrees.auto_sweep`); read-only `worktree_report` across every repository.
- Tasks without declared deliverables can succeed.
- Sessions of any origin (ADR-017): `list_project_sessions`, `read_session`, and
  `adopt_session`, which continues a session on a fork and never changes the original;
  writers continue in a new worktree with the original's uncommitted edits carried over.
- Roles `reader` / `writer` (old names kept as aliases); `default_read_access` (ADR-018).
- Removed the `search_research` / `submit_knowledge_candidate` placeholders.
- New error codes `TASK_ACTIVE`, `TASK_CLOSED`, `SESSION_NOT_FOUND`; store migration 3.

## 0.2.0 — 2026-12-20 (P2)

- Renamed to research-control-plane (`research_control_plane`, CLI `rcp`, MCP `rcp-mcp`,
  branches `rcp/<task-id>`).
- Registry with shared-schema validation, duplicate-ID and symlink-escape detection, a
  layout report, and read-only git state. Status is composed from existing project data.
- Data-only `agentctl route` port, differentially tested against the real tool. Skills are
  attached only when OpenCode has loaded them.
- OpenCode 2.6.5 adapter:
  - deterministic session and message IDs;
  - per-role allowlist permission rulesets;
  - state mapping covering permissions, forms and the inbox;
  - backend-confirmed cancellation;
  - server identity checked on every call.
- Model policy: Opus 5.5 via `claude-agent/opus` by default; same-session fallback on
  provider failure with per-turn provenance; OpenAI allowed; 24 h wall-clock pause.
- Per-task worktrees, a SQLite store with migrations, reconcile-on-start, named build
  profiles (resolution only), and artifact records with sha256 and PDF↔HTML links.
- MCP stdio server with structured error codes; JSON schemas for the config, the task view
  and artifacts.
- Live pilot on synthetic projects (see implementation-status.md).

## 0.1.0 — 2026-12-20

- Initial prototype (as research-infrastructure).
