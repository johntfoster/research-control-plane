# Implementation status

Phase **P2 — build and live pilot: complete, awaiting gate review** (2026-12-20).
Backend: OpenCode 2.6.5, run as the user's background service (`opencode.service`, a systemd
user unit since 05:28 UTC), on loopback. Host names are redacted to `<server>`.

## Tests

| suite | command | result |
|---|---|---|
| offline (unit + contract + MCP stdio) | `uv run pytest -q` | **79 passed**, 4 skipped (live) |
| live, read-only | `RCP_LIVE=1 uv run pytest -q tests/live` | **4 passed** |

- The contract tests run the real adapter over HTTP against `tests/stub_opencode.py`. The
  stub validates every request **and** response body against the server's own
  `/openapi.json` (pinned in `tests/contract/`).
- The live suite checks that the endpoints and components the adapter uses have not drifted
  from the pinned copy.
- Routing is tested differentially: 14 objectives, plus local-skill, shadowing and
  missing-skill cases, are run through the real `agentctl` and through `rcp` on the same
  fixture. The results are identical.

## Live pilot (synthetic projects outside the research root)

- Projects: `pilot` (write-enabled) and `pilot-b` (read-only by policy). Both are local Git
  repos under `~/.local/share/research-control-plane/pilot/projects/`, with conflicting
  AGENTS.md files (stress positive in tension, token PILOT-A vs. compression, PILOT-B).
- Config: `~/.config/research-control-plane/pilot.yaml`.
- Turns: local Qwen4 except **one** short Opus turn. Two more turns named
  `claude-opus-5-5` failed with no route before reaching any model.

| # | acceptance item | expected | observed |
|---|---|---|---|
| 1 | start via the bridge | MCP `start_project_task` creates one session with derived IDs | `scripts/mcp_call.py start_project_task` → task `t-f23b863c4fef9f49`, session `ses_rcp091798428c616b233dff091`, title `[rcp] pilot: continuity check`, state `running`, backend `{version 2.6.5, pid 391323}` |
| 2 | same session in the TUI | `opencode -s <id>` shows the bridge's session | A pty TUI (pid 401764) had 10 loopback connections to the server's port (pid 391323). Its screen showed the title, the bridge's exact prompt, and `Build · Qwen4 35B-A3B`, live mid-turn |
| 3 | disconnect survival (§11.4) | closing clients does not stop work | TUI killed mid-turn → `/api/session/active` still listed the session → the turn finished with no client attached → bridge reported `waiting_for_review` |
| 4 | follow-up reaches the same session (§11.3) | client message lands in that session | `rcp send … --key fu-1 --mode queue` → `queued`, `msg_rcp017078e53d641728dd4d070` in `ses_rcp0917…`. Reply: `PILOT-A-7731` |
| 5 | reconnect | a fresh client sees the progress | A new TUI process rendered the title, the follow-up and the `PILOT-A-7731` reply |
| 6 | idempotent retry (§11.5) | no new session or message | Repeating `send` with the same key → `duplicate`, same message ID. Repeating the MCP `start` → same task and session, `duplicate: true`. Sessions on the server: 16 before, 16 after |
| 7 | bridge restart keeps mappings (§11.5) | mappings survive and reconcile | Two separate `rcp-mcp` processes returned identical `(task, session, state, worktree)` lists for 12 tasks. Every CLI call is a fresh process and reconciles from SQLite |
| 8 | correct routing and isolation (§11.1–2) | each session follows its own AGENTS.md | pilot sessions answered PILOT-A / tension; pilot-b sessions answered PILOT-B-2290 |
| 9 | read-only permission refusal | edits impossible | Read-only session: OpenCode removed `write`, `edit` and `shell` from its toolset; the model reported no write tool and no file was created |
| 10 | write confinement | edits only inside the task worktree | `write writer_c.txt` succeeded. `write ../../../projects/pilot/escape_c.txt` was rejected with `Permission denied: external_directory`. No `escape_*` file exists anywhere; the primary checkout stayed clean |
| 11 | concurrent writers (§11.6) | distinct worktrees, no cross-talk | `t-2797333fbc741c55` and `t-fdf34f14b205ca97` each got `worktrees/pilot/<task>` on `rcp/<task>`. Each contains only its own file. Both `succeeded` (turn finished **and** deliverable present) |
| 12 | approval pause (§11.11) | report waiting, not done | Write roles asked for `shell` → `waiting_for_approval`, listing the commands. A `question` form → `waiting_for_approval` (`form:question`). Rejected requests let the task continue |
| 13 | cancel only on confirmation | no false cancellation | A writer blocked in a question form stayed `cancelling` until the server showed it idle with `outcome: interrupted`, then became `cancelled`. An idle task was confirmed `cancelled` immediately |
| 14 | provider fallback (§11.7) | same session switches to the fallback on provider failure | Task requested `claude-agent/claude-opus-5-5` → `idle{outcome: failed, error: provider.no-route}` → event `model_fallback` to `<local-ollama>/qwen4:35b-a3b` → the **same** session continued and answered `PILOT-B-2290`. Per-turn usage recorded: `<local-ollama>/qwen4:35b-a3b`. The stub tests cover the assistant-error and fallback-also-fails paths |
| 15 | real model switch | `POST /model` on a live session | Qwen turn, then switch to `claude-agent/opus` → `model-switched` message; the next assistant message has model `claude-agent/opus` |
| 16 | skill attachment | attach only what OpenCode loads | The objective routed to `commit`, which OpenCode loads from the pilot's `.opencode/skills`. The user message carried the `skills` attachment, expanded by the server to `<skill_content name="commit">` |
| 17 | artifact record | hash + commit, containment | `art-49fc10020cc14748`: sha256 `cf4d52db…`, source commit `3ae0a90a…`, `source_dirty: 1`. Registering `../../../projects/pilot/AGENTS.md` → `PATH_ESCAPE` |
| 18 | registry on the real root (read-only) | discover, validate, layout | 10 projects, 8 still nested. **`meec-gpu-fft` fails the schema** (`repository_status` is not allowed). `rcp route` matched `agentctl route` on a real paper |

Cleanup: 11 pilot sessions were cancelled through the bridge and then deleted. The 15
sessions not created by the pilot were untouched (15 before and after). **Left for John:**
`ses_rcp091798428c616b233dff091`, `[rcp] pilot: continuity check`. Its permissions were
updated to the final allowlist ruleset.

## Findings from the pilot (fixed in code, covered by tests)

1. **Responses are wrapped** as `{"data": …}`. The prototype adapter did not unwrap them.
2. **Skill snapshots are lazy:** the first `/api/skill` query for a new location returns an
   empty list. The adapter retries.
3. **`edit` permission resources are location-relative.** An absolute `<worktree>/*` allow
   never matches, so the first write tasks could not write at all.
   - Fix: `edit *` allow, then deny `../*`, `..`, `/*` and `.git*`. `external_directory` is
     denied, so nothing escapes.
4. **The code-mode catalog is an escape hatch.** It includes `opencode_session_create`,
   `opencode_session_prompt`, `worktree_create`, `automation_*` and `browse_*`.
   - Denying `execute` alone made OpenCode expose all 50 as direct tools.
   - Fix: a fail-closed allowlist. Verified live: 8 tools, and the code-mode catalog is
     empty.
5. **Some provider failures appear only in `idle` messages.** "Model unavailable" arrives
   as an `idle` message with `outcome=failed` and no assistant message, so fallback
   detection reads `idle` errors too.
6. **Questions block a session.** A pending `question` form blocks it like a permission
   request, so pending forms map to `waiting_for_approval`.
7. **Race:** a fast turn can finish before the prompt POST returns. `last_sent_at` is now
   taken before sending; undelivered inbox items count as pending.

## Model ID finding (Opus 5.5)

- `GET /api/model` lists `claude-agent/opus` ("Claude Opus", status `active`, family
  `claude-opus`). `claude-agent/claude-opus-5` is marked `deprecated`, and there is no
  `claude-opus-5-5` entry.
- On a pilot session, a turn on `claude-agent/opus` answered: *"I'm Claude Opus 5.5, model
  ID `claude-opus-5-5`."* That is self-report; the assistant message records only the
  alias.
- Switching that session to the explicit `claude-agent/claude-opus-5-5` was accepted by
  `POST /model`, but the turn failed: `provider.no-route: Model unavailable`.
- **Conclusion: use `claude-agent/opus`.** It is the only route to Opus 5.5 in this
  install. Re-check after OpenCode or provider updates; `rcp models` shows the listing.
- The claude-agent response metadata reported the provider's 7-day rate-limit window at
  87% utilisation with overage disabled. That is relevant to how often the fallback will
  fire.

## Skills-path finding

OpenCode's config `skills` (`string[]`, no schema description) **accepts paths**. It was
tested in project-local `.opencode/opencode.jsonc` files only; the global config was not
touched. Each case was checked with `GET /api/skill?location[directory]=…`:

| entry | registered |
|---|---|
| none (control) | no extra skills |
| `.opencode/skills/<name>/SKILL.md` (default) | yes |
| absolute directory of skill folders | yes |
| directory relative to the project root (`rel-skills`) | yes |
| `~/…` directory | yes |
| path to one skill folder | yes |

Skills listed this way register only for that project location. Consequence for P5: a
paper can list `.agent/shared/skills` and `agent_local/skills` directly, so no generated
`.opencode/skills` copy is needed. Not yet tested: a skill name present in two listed
directories (P5 should keep agentctl's no-shadowing rule).

## Not done in P2, and why

- **Backend restart, live.** Not tested live, because restarting the shared OpenCode server
  was out of scope. The identity-change and adopt-or-unknown logic is tested against the
  stub. The server was restarted by the coordinator (into `opencode.service`) before the
  first pilot task. Discovery found the new pid without configuration, but no task spanned
  that restart.
- **Web UI and phone app.** Not exercised by the agent; they need John's devices. The
  session is on the same server they use, so the left-alive session is the test.
- **Builds and artifact serving.** Profiles resolve and validate only (P6/P6b).
- **Knowledge tools.** Not built (P7); the placeholders were removed in 0.3.0.
- **Per-caller ACLs on tasks.** There is a single caller (the director). The requester is
  recorded but not enforced.
- **Cost and budget limits.** Only the 24 h wall-clock limit is enforced; there are no
  spend limits.

## Next (P3, needs approval)

1. Back up the OpenClaw config.
2. Add the `rcp-mcp` entry, restricted to the research-director agent.
3. Enable `locally-conservative-fft-rkpm` read-only in the host config and set
   `enable_execution: true`.
4. Run one read-only director task on that paper.

## 0.3.0 live checks (2026-12-22)

- Fork semantics probed on the live 2.6.5 server with a throwaway fork (deleted after): no
  `parentID`, `fork.sessionID` set, full history copied, location/model/metadata/permissions
  inherited; `PATCH` replaced permissions/metadata/title; `move` relocated it; the original
  was byte-identical afterwards. Forking an empty session fails ("Cannot fork empty session").
- End-to-end `adopt_session` (reader) on a real human-started session: the fork got the
  read-only ruleset before its first prompt, answered from the copied history, reached
  `succeeded`, and closed; the original's info and message count were unchanged.
  This exposed copied history being counted as the task's model usage; usage now counts only
  messages created after the task (test added).
- `list_project_sessions` with the OpenCode `project` filter also returns sessions located in
  that repository's worktrees.
- `worktree_report` and a dry-run `sweep` ran against the live roots read-only.
- `RCP_LIVE=1` read-only suite: pass.

