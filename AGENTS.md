# Agent instructions for this repository

- This is a public repository. Never commit host names, network addresses, other local
  accounts, credentials, task databases, or private portfolio data (priorities, unpublished
  ideas, unpublished project lists).
- The host config lives in `~/.config/research-control-plane/` and state in
  `~/.local/state/research-control-plane/`, both outside Git. `config.example/` is the
  tracked template.
- Registry code must stay read-only toward research repositories. It must never execute
  commands named in manifests or profiles.
- Keep `routing.py` behaviourally identical to the pinned `agentctl route`. Update
  `tests/fixtures/shared-core` when the shared core changes, and keep the differential test
  green.
- Contract changes against OpenCode: re-fetch `/openapi.json` into `tests/contract/`. The
  stub enforces it.
- Use `uv sync` and `uv run pytest -q`. Live checks: `RCP_LIVE=1 uv run pytest -q
  tests/live` (read-only).
