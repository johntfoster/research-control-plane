# Inventory (sanitized)

Read-only inventory of the research server, 2026-12-20, re-checked during P2. This is a
public repository: host names, network addresses, other local accounts, credential
contents and the list of unpublished projects are deliberately left out.

## Host

- Linux on aarch64 with an NVIDIA GPU; Python 3.12 (`python3`, no `python` on PATH); `uv`.
- OpenClaw gateway (systemd user unit) on the same host. Other local user accounts exist and
  each runs its own OpenCode server on loopback, so the bridge filters loopback sockets by
  its own uid and authenticates with the password.

## OpenCode

- Version 2.6.5 (`opencode --version`; `/api/info`). It runs as the user's background
  service (`opencode.service`, systemd user unit) and listens on a loopback port that is
  discovered at run time, never hardcoded.
- Remote access is enabled for the owner's phone app and laptop browser. The bridge never
  uses it.
- Auth: HTTP Basic (`opencode` + the password in `~/.config/opencode/service.json`), read at
  call time.
- API: OpenAPI 3.1 at `/openapi.json` (175 paths). Everything the adapter uses is pinned in
  `tests/contract/`.
  - All JSON responses are wrapped as `{"data": …}`.
  - `Session.ID` must match `^ses`, `Session.Message.ID` must match `^msg_`.
  - `POST /api/session` and `POST …/prompt` accept client IDs and return the original item
    on retry.
  - `Permission.Ruleset` = `[{action, resource, effect: allow|deny|ask}]`, last match wins.
- Agents: build, general, explore, compaction, title, summary, plan.
- Providers seen: claude-agent (aliases `opus`, `sonnet`, `haiku`, `fable`; dated IDs
  marked deprecated), openai, opencode (free tier), and local Ollama endpoints.
- `Model.Info` can embed provider settings, including API keys, so the adapter only ever
  returns `id/providerID/name/family/status/enabled`.
- Skills: the global and per-project registries are queried per location. The config
  `skills` list accepts paths (see `skills-map.md`).

## Research repositories

- The root `~/projects/research` holds the shared core, this repository, a
  coordination repository being retired, and **10 paper/software projects** with a
  `research-project.yml`. 8 of them sit one level down in a collection folder (pre-P4
  layout). `rcp layout` reports the current state.
- One manifest fails the shared schema (an extra top-level key); `rcp projects` shows it as
  `valid: false`.
- Shared core: `research-agent-workflows` v0.10.0 (`02e2664`), 42 skills, `tools/agentctl`,
  and `config/research-project.schema.json`. Papers pin it at `.agent/shared` (v0.10.1).
- Many paper repositories have uncommitted author work. The registry only reads them
  (`git --no-optional-locks`), and the bridge never writes a primary checkout.

## OpenClaw

- The research-director agent is the existing research agent; it gets the bridge in P3.
- MCP servers are configured globally and exposed per agent through tool policy.
- Knowledge and memory plugins are installed but disabled (P7 candidates).
