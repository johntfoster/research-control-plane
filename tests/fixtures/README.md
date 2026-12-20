# Test fixtures

- `shared-core/` — copied from the public `research-agent-workflows` repository at commit
  `02e266404c24cdc6980bc951bf7fd0cc596b2b6f` (v0.10.0): `config/research-project.schema.json`,
  `agent-profile.json`, `tools/agentctl` (used only by the differential routing test) and the
  front matter of every `skills/*/SKILL.md` (bodies removed).
- `agent-profile.rkpm.json` — the `agent-profile.json` of the public
  `locally-conservative-fft-rkpm` paper at commit `03ad352a5d4aef200bdaa2d7af5bb9d14f2eb6d4`.
- `../contract/opencode-2.6.5-openapi.json` — `/openapi.json` of an OpenCode 2.6.5 server.
- `../contract/models.json` — six `Model.Info` entries from the same server with `settings`,
  `headers` and `body` removed (they can embed provider credentials).
