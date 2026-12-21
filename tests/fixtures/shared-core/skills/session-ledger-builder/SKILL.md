---
name: session-ledger-builder
description: "Index and deduplicate repository-linked session metadata for AI model and session attribution."
---

# Session Ledger Builder

1. Read the previous commit timestamp, target repository/worktrees, and the requested time window. Configure only authorized metadata adapters and explicitly named machines; do not search credential stores.

2. Run `python3 .agent/shared/tools/session_ledger.py --repo REPO --since ISO|--since-last-commit --auto`. Adapters (metadata only: cwd, timestamps, model and session ids, never message text): `claude-code` (`~/.claude/projects`), `codex` (`~/.codex/sessions`), `opencode` (`opencode.db` read-only plus legacy `storage/session`), `opencode-api` (the running server via `tools/opencode_api.py`; pass the directory), `openclaw` (`cli` runs `openclaw sessions --all-agents --json`, or a saved copy of that JSON; legacy `*/sessions/*.jsonl`). Add stores with `--store ADAPTER=PATH`. Sessions match by working directory against the repository, its Git worktrees, and every `--alias` (moved or renamed checkouts). `--remote HOST` runs the same script over SSH (`python3 -I -` on stdin) and merges its metadata. `--format fields` prints the `AI model(s):` and `AI session(s):` lines for a commit message.

3. Report sessions without a recorded working directory as a coverage gap. For
   commits, use only the `--format fields` output for sanitized model and
   session attribution. Keep metadata separate from the process narrative.

4. The index merges migrated copies with the same harness and session ID.
   Keep distinct IDs separate even if they share a model.

5. Store the ledger under `.agent-runtime/commit/`. Report inaccessible stores and hosts, uncertain timestamps, unrecognized formats and coverage bounds. A zero-entry ledger is incomplete evidence, not proof that no agent work occurred.
