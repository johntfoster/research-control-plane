---
name: commit-process-synthesizer
description: "Synthesize a six-section sanitized development narrative from current-task work, repository evidence and actual verification."
---

# Commit Process Synthesizer

1. Read local commit rules and the commit skill. Resolve the previous commit window, scoped diff, current tests, and session ledger before drafting; preserve unrelated dirty work.

2. Record decisions, alternatives considered, and dead ends from your own work on this task. Check the scoped diff and recent Git log for context; distinguish checks run now from verification recorded in the repository. Leave undocumented decisions unstated.

3. Write Summary, What changed & why, Alternatives considered, Dead ends & backtracks, Open questions, and Next steps. Include actual AI model(s) and sanitized AI session(s) fields in Summary, starting from `session_ledger.py --since-last-commit --auto --format fields` (use only these attribution fields as cross-session input; models there feed the disclosure's tool list, so name each model by its id). Draft the header last.

4. Run `python3 .agent/shared/tools/validate_process_log.py MESSAGE_FILE`. This checks structure and provenance fields, not whether the narrative is true. Compare each factual claim to the diff or evidence and redact credentials, personal details, and other private information.

5. If commit creation is authorized, use the commit skill with explicit path-scoped staging and manuscript-freeze enforcement. Inspect the resulting commit and remaining dirty state. A request for a narrative alone does not authorize a commit or push.
