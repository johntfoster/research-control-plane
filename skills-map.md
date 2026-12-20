# Skills map

There is one catalog: the public `research-agent-workflows` shared core, pinned per paper
at `.agent/shared` (`research-project.yml` → `workflow.path`). This repository copies no
skills.

## Director side (OpenClaw research-director agent)

research-chief-of-staff, portfolio-status-publisher, cross-paper-consistency-auditor,
idea-incubator, scientific-authority-resolver, research-dependency-manager,
session-ledger-builder.

## Session side (OpenCode project sessions), by `rcp` role

| role | access | skills |
|---|---|---|
| researcher | read-only | latex-research-ingest, canonical-reference-finder, latex-citation-verifier, latex-derivation-auditor, equation-change-impact-planner, latex-notation-propagation-planner, hypothesis-driven-numerical-troubleshooting |
| implementer | own worktree | moose-residual-traceability-planner, setup-moose-conda, theory-code-traceability-auditor, matplotlib-pgf-figures, verification-matrix-orchestrator, commit |
| math-reviewer | read-only | latex-derivation-auditor, latex-equation-integrity-checker, latex-equation-resolver, foster-engineering-reviewer, author-correction-regression-guard |
| reproducibility-reviewer | own worktree | verification-matrix-orchestrator, codespace-reproducer, artifact-consistency-coordinator, theory-code-traceability-auditor |
| manuscript-editor | own worktree | latex-manuscript-request-router, foster-technical-prose, manuscript-narrative-review, manuscript-impact-architect, latex-display-math-normalizer, latex-summary-table-auditor, latex-workshop-recompile, review-response-manager, review-cycle-convergence-controller, manuscript-acceptance-cycle |
| publication | own worktree | preprint-companion-site, preprint-preview, companion-site-builder, submission-release-orchestrator, commit-process-synthesizer |
| new projects | — | paper-repository-bootstrapper (creates the manifest, AGENTS.md and pinned core; `rcp` never scaffolds) |

The table was checked against `research-agent-workflows` v0.10.0 (`02e2664`). All 42
skills exist and each is assigned to at least one role.

## How a task's skills are chosen

1. **Route (data only).** `rcp` reproduces `agentctl route <objective>` exactly; a
   differential test runs the real `agentctl` on the same fixtures. Steps:
   1. The catalog is the pinned core's `skills/` plus `agent_local/skills/`. A name present
      in both is an error.
   2. The project's `agent-profile.json` routes win: the first route whose `all` terms and
      at least one `any` term occur in the objective (case-insensitive substrings). A route
      that names a missing skill is an error.
   3. Otherwise the shared core's routes apply, if every profile they name exists locally.
   4. Otherwise lexical scoring over skill names (×3) and descriptions, with cutoff
      `max(2, best − 1)`. Profiles match by trigger substring or skill pattern (exact or
      trailing `*`).
2. **Attach what OpenCode actually loads.** `GET /api/skill?location[directory]=<dir>`
   lists the skills OpenCode registered for the session's directory (retrying past the
   empty first snapshot). Routed skills found there are sent as prompt `skills`
   attachments, by OpenCode skill ID; the server expands them into the message.
3. **Name the rest.** Routed skills OpenCode cannot load are listed in the prompt with their
   repository path, so the agent can read the `SKILL.md`.

Routing never runs `agentctl` or any profile `provision`/`checks` commands.

## Loading skills from the pinned core without copies (P2 finding, for P5)

OpenCode 2.6.5's config `skills` list accepts directory paths: absolute, project-relative,
`~`, or a single skill folder. A paper's `.opencode/opencode.jsonc` can therefore contain:

```jsonc
{ "skills": [".agent/shared/skills", "agent_local/skills"] }
```

That replaces the generated `.opencode/skills` copy. It was verified on throwaway project
directories only; adopting it is part of the P5 OpenCode-only shared-core release.
