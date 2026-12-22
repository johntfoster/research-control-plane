# Architecture

Plan of record: research control plane plan v4 (approved 2026-12-20). This file records the
deployed design and its decisions (ADRs). Status and evidence: `implementation-status.md`.

## Deployment

```mermaid
flowchart LR
  D[OpenClaw research-director agent] -- MCP stdio --> B[rcp-mcp bridge]
  CLI[rcp CLI] --> S
  B --> S[service: registry · routing · policy · tasks]
  S --> DB[(SQLite ~/.local/state/research-control-plane)]
  S -- read-only git / files --> P[(~/projects/research/<project>)]
  S -- git worktree add --> W[(worktree_root/<project>/<task-id>, branch rcp/<task-id>)]
  S -- HTTP Basic, loopback only --> O[OpenCode 2.6.5 server, user service]
  O --> P
  O --> W
  T[opencode -s / web UI / phone app] --> O
```

Everyone who looks at a session (the bridge, the TUI, the web UI and the paired phone app)
talks to the same OpenCode server. That is how "the same live session on every client"
works. The bridge reaches that server only on loopback; the phone and laptop reach it
through OpenCode's own remote access, which the bridge never uses.

## Module boundaries

| module | responsibility | writes |
|---|---|---|
| `config` | host config (untracked), defaults, schema validation | — |
| `registry` | discover `research-project.yml`, schema validation, duplicate IDs, symlink escapes, layout report, read-only git state | nothing |
| `status` | status composed from manifest `verification`/`next_milestone`, GOAL/RESEARCH_PLAN/STATUS docs, git | nothing |
| `routing` | data-only port of `agentctl route`; split routed skills into attachable vs. text-only | nothing |
| `policy` | path containment, project enablement, model/provider policy, OpenCode permission rulesets | nothing |
| `worktrees` | `git worktree add -b rcp/<task-id>` under `worktree_root` | worktrees only |
| `backends/opencode` | HTTP adapter for OpenCode 2.6.5, state mapping | OpenCode sessions it owns |
| `store` | SQLite (WAL, `BEGIN IMMEDIATE`, versioned migrations) | state dir |
| `service` | task lifecycle, reconciliation, fallback, artifacts | via the above |
| `profiles` / `artifacts` | named build profiles (resolution only); artifact records with sha256 | state dir |
| `cli` / `mcp_server` | thin front ends with structured error codes | — |

## ADRs

**ADR-001 Director = the existing OpenClaw research agent (`react`).** No new agent. It gets
the bridge tools and director skills in P3, through a separately approved config change.

**ADR-002 Project record = `research-project.yml`.** It is the shared core's existing
manifest (a JSON subset of YAML), validated against the project's *pinned*
`<workflow.path>/config/research-project.schema.json` and falling back to the host's shared
core. There is no competing `project.yaml`. Host-only facts (classification, write
permission, provider narrowing, build profiles, relationships) live in the untracked host
config. A project without a classified entry cannot run tasks.

**ADR-003 Backend = the single OpenCode 2.6.5 server, through its HTTP API.** The server
runs as the user's background service, so the TUI, web UI and phone app share it. The
bridge discovers the one loopback socket owned by its own uid (other local accounts run
their own servers) and cross-checks `/api/info`'s pid against it. It reads the password
from `service.json` when each call is made. It is not ACP and not an embedded server.

**ADR-004 Idempotency through OpenCode's native client IDs.**
- Session ID = `ses_rcp` + 23 hex characters of sha256(key); the live schema requires
  `^ses`.
- First-message ID = `msg_rcp` + sha256(task, "initial"); the schema requires `^msg_`.
- Follow-up IDs derive from (task, caller key).
- OpenCode returns the original session or message for a repeated ID. A repeated `start`
  with the same key and same request returns the same task; a different request under that
  key is `IDEMPOTENCY_CONFLICT`.
- A start interrupted halfway resumes step by step without creating anything twice.

**ADR-005 Task store = SQLite outside Git.**
- Writes use `BEGIN IMMEDIATE`, and `idempotency_key` is UNIQUE.
- Migrations are versioned with `PRAGMA user_version`. Files are 0600 in a 0700 directory.
- The bridge reconciles every open task when it starts.
- Backend session state, task state and scientific `review_state` are kept separate.

**ADR-006 Bridge = Python MCP server (official SDK 2.x, stdio).**
- Tools: `list_projects`, `get_project`, `get_project_status`, `sync_backend_projects`,
  `start_project_task`, `get_task_status`, `get_task_output`, `list_tasks`,
  `send_task_message`, `cancel_task`, `close_task`, `sweep_worktrees`, `worktree_report`,
  `list_project_sessions`, `read_session`, `adopt_session`, `list_artifacts`, `get_artifact`,
  `register_artifact`.
- No placeholder tools: knowledge search is added when it exists (ADR-008).
- Every result has structured content: `{ok, result}` or `{ok: false, error: {code,
  message, details}}`.

**ADR-007 Skills: one catalog.** `research-agent-workflows` is the only skill catalog.
- Routing reimplements `agentctl route` exactly; a differential test runs the real
  `agentctl` on the same fixtures.
- A routed skill is attached as a prompt `skills` attachment only when OpenCode has
  registered it for that location (`GET /api/skill?location[directory]=…`).
- Routed skills OpenCode cannot load are named in the prompt with their repository path.
- OpenCode's `skills` config list accepts directory paths (verified in P2). Papers can
  therefore point at `.agent/shared/skills` + `agent_local/skills` instead of generating a
  `.opencode/skills` copy. That change belongs to the P5 shared-core release.

**ADR-008 Knowledge: deferred to P7.** The `search_research` / `submit_knowledge_candidate`
placeholders were removed in 0.3.0; tools that only return `NOT_IMPLEMENTED` confused callers.

**ADR-009 Artifacts.**
- A record holds a file, or a directory with per-file sha256 plus an aggregate digest.
- It also holds the task, project and source commit (with a dirty flag), the media type and
  a review state.
- PDF ↔ HTML preview links are kept in both directions.
- Records are contained in the task directory; symlinks inside artifact directories are
  refused.
- Serving is P6: previews go over the tailnet only, never public.

**ADR-010 Writes only in task worktrees.**
- A write task gets `<worktree_root>/<project>/<task-id>` on `rcp/<task-id>`. Concurrent
  writers never share a worktree.
- Read-only tasks run at the project root.
- The bridge itself never writes a primary checkout.
- Worktrees are closed explicitly, not when the task finishes (ADR-016).

**ADR-011 Flat research root.**
- One project per top-level directory; the directory name is not the ID.
- `max_depth: 2` is accepted only during the transition.
- `rcp layout` reports nested projects, non-project directories and name collisions for the
  P4 move.

**ADR-012 LaTeX first; named build profiles only.**
- The profiles are `latex-pdf` (respects the manuscript freeze), `preprint-site`,
  `preprint-preview` (loopback) and `env-build` (memory-capped systemd scope).
- Commands come only from these reviewed templates, never from manifests.
- P2 resolves and validates them; execution comes in P6/P6b.

**ADR-013 Permission ruleset is an allowlist (P2 finding).** OpenCode applies the session
ruleset on top of the agent's rules; the last matching rule wins, and a `*`-resource rule
resets earlier matches. The bridge sends:
1. deny `*`, then allow `read glob grep list skill question webfetch websearch todowrite
   todoread execute`;
2. `shell` = `deny` for read-only roles, `ask` for write roles (it cannot be path-confined);
3. for write roles: allow `edit *`, then deny `../*`, `..`, `/*`, `.git`, `.git/*`;
4. deny reading secret patterns (`*.env`, ssh keys, OpenCode's own config).

Why an allowlist:
- The 2.6.5 code-mode catalog includes `opencode_session_create/prompt/move`,
  `worktree_create`, `automation_*` and `browse_*`. A denylist missed them, and denying
  `execute` alone made OpenCode expose all 50 of them as direct tools.
- `edit` resources are location-relative, and anything outside needs
  `external_directory`, which stays denied.

**ADR-014 Model policy.**
- Default: `claude-agent/opus`. In 2.6.5 this alias is the only route to Opus 5.5; the
  explicit `claude-agent/claude-opus-5-5` has no route.
- Fallback: the host's local Qwen4. OpenAI is allowed; other providers are refused.
- OpenCode has no fallback chain, so the service detects a provider failure and switches
  the **same** session with `POST /api/session/{id}/model`. Failures are read from assistant
  errors *and* `idle` messages with `outcome=failed` (`provider.no-route` appears only there).
- It then sends one continuation turn and records the model actually used per turn.
- The next task starts on the default again.
- A task pauses in `waiting_for_review` after 24 h of wall-clock time.

**ADR-015 Server identity on every call.**
- `(pid, hostname, version)` is recorded per task and compared on each operation.
- On a change: if the session still exists, the new identity is adopted and the event is
  logged ("in-flight work may have been interrupted"). If the session is gone, the task
  becomes `unknown` and is never re-spawned.
- If the server is unreachable, the task becomes `unavailable` and keeps its last known
  state.

**ADR-016 Worktree lifecycle (0.3.0).** Worktrees were created and never removed, and a task
could report `succeeded` with edits left uncommitted.
- Done means: the turn finished, declared deliverables exist, and the worktree has nothing
  uncommitted. Uncommitted work holds the task at `waiting_for_review` with the file list.
  A task with no declared deliverables can now succeed (it used to wait for review forever).
- `close_task` archives, under `<state_dir>/archive/<project>/<task-id>/`, everything that
  removing the folder would lose: tracked edits as `uncommitted.patch` (`git diff --binary`),
  untracked files (over 5 MB blocks the close), and ignored files except caches and build
  trees. "Clean" in Git's sense is not enough: these repositories keep private review
  packages and notes in ignored `.agent-runtime/` folders. It never commits for the task
  (0.3.0 did, with hooks skipped; that bypassed manuscript-freeze and AI-disclosure hooks and
  was replaced in 0.3.1). It removes the folder and deletes the branch only when nothing was
  archived and another non-`rcp/` branch contains it or it has no commits, or on `discard`.
- A follow-up to a closed task re-creates its worktree from the kept branch and restores
  the archive (patch, untracked, ignored).
- `retire_worktree` does the same for clean worktrees the control plane did not create:
  ignored files go to `archive/legacy/<repo>/<folder>/`, the branch is kept; uncommitted
  work or a detached commit on no branch is refused.
- `sweep` closes tasks that finished more than `worktrees.retention_days` ago and lists tasks
  waiting for review that long; dry run by default. `worktrees.auto_sweep` runs it on every
  reconcile (off by default). Folders under the worktree root with no open task are reported.
- `worktree_report` inventories every linked worktree of every repository under the roots,
  including ones made before the control plane, read-only.

**ADR-017 Sessions of any origin; adoption by fork (0.3.0).** John also works in project
sessions directly (TUI, web, phone); the director must be able to see and continue them.
- `list_project_sessions` and `read_session` cover every session located in a registered
  project or its control-plane worktrees, whoever started it. Others are `PATH_ESCAPE`.
- `adopt_session` forks the session (`POST /api/session/{id}/fork`, full history). Verified
  live on 2.6.5: the fork has no `parentID` (it never wakes the original), records
  `fork.sessionID`, and inherits the original's location, model, metadata and permissions.
  The original is never prompted, moved or changed, so it does not matter if it is busy.
- The fork's permissions are replaced with the role's ruleset before anything prompts it.
  Readers stay at the original location. Writers get a new worktree branched from the
  original checkout's HEAD; its uncommitted tracked edits are carried over with
  `git diff --binary HEAD | git apply` (read with `--no-optional-locks`, so the original
  checkout's index is not touched), untracked files are listed but not copied, and the fork
  is moved there (`POST /api/session/{id}/move`).
- The fork ID cannot be chosen, so an adopted task stores `pending:<task-id>` until the fork
  exists; a retried adoption finds an earlier fork by `metadata.rcp_task_id` instead of
  forking twice.

**ADR-018 Two roles; default read access (0.3.0).** `reader` and `writer` replace the six
plan roles, which remain accepted as aliases. With `default_read_access: true`, any project
whose manifest validates may run reader tasks without a host entry; writer tasks still need
`allow_write` in the host config.
