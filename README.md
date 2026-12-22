# research-control-plane

Coordinates a portfolio of research repositories on one research server. It finds the
projects, routes a task to the right repository and skills, and runs it in a persistent
[OpenCode](https://opencode.ai) 2.x session that you can also open yourself from the
terminal, the web UI or the phone app. Git repositories hold the science; this tool only
coordinates.

- **Registry** (read-only): every top-level directory under the research root that has a
  valid `research-project.yml` (schema from
  [research-agent-workflows](https://github.com/johntfoster/research-agent-workflows)).
- **Tasks**: project + objective + role + model + deliverables + idempotency key. `reader`
  tasks run at the project root with edits denied. `writer` tasks get their own Git worktree
  on branch `rcp/<task-id>` and can never touch the primary checkout. Finished worktrees are
  closed without losing work (uncommitted and ignored files are archived privately first;
  nothing is committed on the task's behalf).
- **Your own sessions**: sessions you start yourself in a project are visible to the
  director, and it can continue one with `adopt_session`. That works on a fork, so your
  session is never changed.
- **OpenCode adapter**: talks only to the loopback OpenCode server owned by the current user.
  Session and first-message IDs are derived from the idempotency key, so retries never
  duplicate work.
- **Bridge**: `rcp-mcp`, a stdio MCP server for the research-director agent. There is no
  shell tool.

Status: P2 (built and live-piloted). See [implementation-status.md](implementation-status.md).

## Install

```bash
uv sync                    # Python 3.12, creates .venv
uv run pytest -q           # offline suite: real git + SQLite + schema-enforcing OpenCode stub
RCP_LIVE=1 uv run pytest -q tests/live   # read-only checks against your OpenCode server
```

## Configure

```bash
mkdir -p ~/.config/research-control-plane && chmod 700 ~/.config/research-control-plane
cp config.example/config.yaml ~/.config/research-control-plane/config.yaml
```

Edit the copy; it is untracked. `RCP_CONFIG=/path/to.yaml` selects another file. The schema
is [`schemas/config.schema.json`](schemas/config.schema.json), and unknown keys are refused.
Defaults are safe:

- `enable_execution: false`: nothing is sent to OpenCode;
- `projects: {}`: no project may run tasks (fail closed);
- only the `claude-agent` and `openai` providers are allowed, plus any you list.

The OpenCode password is read from OpenCode's own `service.json` when each call is made. It
is never logged, returned or stored. `opencode.base_url` may only be an `http://` loopback
URL; the remote-access tunnel is never used.

## Use

```bash
uv run rcp projects                     # discovered projects, manifest validity, git state
uv run rcp layout                       # nested projects / non-project dirs (flat-root check)
uv run rcp status <project>             # manifest verification + next_milestone + GOAL/plan + git
uv run rcp route <project> "<objective>"   # skills/profiles exactly as agentctl would route
uv run rcp models                       # model policy vs. what the server offers
uv run rcp start <project> "<objective>" --role reader --key <idempotency-key>
uv run rcp task <task-id>               # reconciled state, approvals, turns, models used
uv run rcp send <task-id> "<message>" --key <key> [--mode steer|queue]
uv run rcp cancel <task-id>             # cancelled only after the server confirms
uv run rcp reconcile                    # re-check every open task (run after restarts)
uv run rcp close <task-id> [--discard]  # close a finished task's worktree (archives work first)
uv run rcp sweep [--apply] [--days N]   # close worktrees of tasks finished > N days ago
uv run rcp worktrees                    # every worktree under the roots, with a suggestion
uv run rcp retire <path>                # remove a clean older worktree (archives ignored files)
uv run rcp sessions <project>           # sessions in a project, whoever started them
uv run rcp session <session-id>         # readable transcript of one session
uv run rcp adopt <session-id> "<objective>" --role reader|writer --key <key>
uv run rcp profile <project> latex-pdf  # resolve a named build profile (no execution yet)
uv run rcp register-artifact <task-id> pdf build/main.pdf
```

Open a task's live session yourself: `opencode -s <session-id>` (TUI on the same background
server), or find the `[rcp] <project>: <objective>` title in the web UI or phone app.

Roles: `reader` (read-only) and `writer` (own worktree; asks before shell commands unless the
host config allows them). The older names still work: `researcher` and `math-reviewer` are
readers; `implementer`, `reproducibility-reviewer`, `manuscript-editor` and `publication`
are writers.

Task states: `queued → starting → running → waiting_for_approval | waiting_for_review |
succeeded | failed | cancelling → cancelled`, plus `unknown` / `unavailable` while
reconciling. A task reaches `succeeded` when the turn finished, every declared deliverable exists, and
(writers) nothing is left uncommitted in the worktree. Otherwise it waits for review, with
the reason.

## Worktrees: closing without losing work

- `close` first archives what removing the folder would lose, under
  `<state_dir>/archive/<project>/<task-id>/`: uncommitted edits as `uncommitted.patch`,
  untracked files, and ignored files that are not caches or build trees (for example private
  `.agent-runtime` notes and review packages). It commits nothing, so repository hooks and
  manuscript freezes are never bypassed. Then it removes the folder and deletes the branch
  only if nothing was archived and the branch is merged or has no commits. `--discard` drops
  everything; use it only on purpose. Untracked files over 5 MB block the close.
- A follow-up message to a closed task re-creates its worktree from the kept branch and
  restores the archive.
- `sweep` does this for tasks that finished more than `worktrees.retention_days` ago (dry
  run unless `--apply`) and lists tasks that have waited for review that long. Set
  `worktrees.auto_sweep: true` to run it on every reconcile.
- `worktrees` lists every worktree of every repository under the roots, including older
  ones the control plane did not create, and suggests what to do with each. It changes
  nothing. `retire <path>` removes one of those older worktrees if it is clean, archiving its
  ignored files under `archive/legacy/` and keeping its branch.

## Continuing a session you started

`adopt` forks the session and runs the task on the fork. Your session is never prompted,
moved or changed, even if it is busy. A `reader` fork stays in your checkout with read-only
permissions. A `writer` fork moves to a new worktree branched from your checkout's HEAD;
your uncommitted edits to tracked files are carried over, untracked files are not (the task
is told which).

## Enable execution (operator checklist)

1. Add the project under `projects:` with a `classification`. Add `allow_write: true` only
   if write roles are wanted. (`default_read_access: true` lets every project with a valid
   manifest run reader tasks without an entry.)
2. Set `enable_execution: true`.
3. Run `uv run rcp models` and check that the default and fallback models are listed and
   active.
4. Start a read-only task first. Then open its session with `opencode -s <id>` and check it.

## Wire the bridge into OpenClaw (P3; needs approval)

Add an `mcp.servers` entry running `uv run --project <repo> rcp-mcp` (stdio), and restrict
it to the research-director agent through tool policy. On startup the bridge reconciles
every open task.

## Rollback

- Disable: remove the MCP entry, or set `enable_execution: false`.
- State: `~/.local/state/research-control-plane/` can be deleted; task history is lost but
  projects are not.
- Sessions created by the bridge (including forks made by `adopt`) are titled `[rcp] …` and
  carry `metadata.rcp_task_id`. Delete them in OpenCode if wanted. No other session is ever
  modified.
- Worktrees: `git worktree remove <worktree_root>/<project>/<task-id>`, then
  `git branch -D rcp/<task-id>`. Primary checkouts are never written.

## Repository layout

```
src/research_control_plane/   config, registry, status, routing, policy, worktrees, store,
                              profiles, artifacts, service, cli, mcp_server, backends/opencode
src/research_control_plane/schemas/   config / task-view / artifact JSON schemas (schemas/ → link)
tests/                        unit + contract tests (stub enforces the pinned OpenAPI document)
tests/live/                   RCP_LIVE=1 read-only checks against the real server
scripts/mcp_call.py           call one bridge tool over stdio, as an MCP client would
roles/research-director.md    director operating notes (draft for P3)
```

License: Apache-2.0.

### Delivering paper artifacts privately

Build the manuscript and companion site with the project's reviewed LaTeX and
preprint workflows. Keep the preview on loopback. An operator can make a
dedicated preview reachable with Tailscale **Serve**, never Funnel. Inspect
`tailscale serve status --json` first (foreground routes may not appear in
the text output), use an unused HTTPS port, and verify the route and Funnel
status after the change. The live preview can submit Ask messages; only expose
it to authorized tailnet peers. Serve only the published PDF file, not the
manuscript directory or checkout. Do not put credentials in URLs.

Register each output on the task (CLI `register-artifact --delivery-url` or
MCP `register_artifact(delivery_url=...)`); link the site to the PDF with
`pdf=<artifact-id>`. Task status names the artifacts; MCP `get_artifact`
and `list_artifacts` return the optional URL alongside commit and SHA-256
metadata. The hash describes the files at registration time, not future
contents of a live preview. The URL is metadata only: RCP does not start
builds, publish files, fetch URLs, or verify Serve/ACL/Funnel policy.
### Optional environment store

With a compatible project setup script, set `RESEARCH_ENV_STORE` to
`$HOME/.local/share/research-envs` on the build host. Submit cache misses
through Slurm. Leave the variable unset on Codespaces and for independent
builds. The project declares the inputs; the store does not run commands
from declarations. A cache entry is usable only after its builder finishes
successfully. An interrupted prefix is left in place for manual inspection.

Run `uv run rcp-env-store` to inventory entries and current worktree links.
Comparison candidates share a stack type, architecture, and compiler;
their changed declaration sections are a starting point, not proof of
interchangeability. An unreferenced entry is not authorization to delete it.
