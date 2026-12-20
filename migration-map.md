# Migration map

The current pieces mapped to the plan-v4 target. Each step stays reversible until its gate
passes.

| current | target | decision | rollback |
|---|---|---|---|
| OpenClaw personal assistant (main) | stays the personal assistant; hands research requests to the research director and says so | keep | remove the hand-off rule |
| OpenClaw research agent (`react`) | research director: director role file, director skills, `rcp-mcp` tools (only this agent) | keep + extend (P3) | remove the MCP entry and tool policy; restore the config backup |
| proposal agent (EFRC) | unchanged; separate identity | keep | — |
| course and other non-research agents | unchanged | keep | — |
| director workspace (~200 loose files, stale paths) | triaged into owning projects or an archive | later (P8) | files only moved, never deleted, without approval |
| per-project Claude Code / Codex / Copilot / Gemini harness folders | OpenCode-only; skills from the pinned core via the `skills` path list | P5, one paper at a time | papers keep their previous pin until they advance |
| `reactive-transport-program` (portfolio coordination repo) | retired as a dependency; licensing policy → shared core; live decisions/ideas → private portfolio store; repo archived read-only | P8 | the archive stays on GitHub |
| nested `reactive_transport/` collection | flat `~/projects/research/<project>` | P4, at a fracture checkpoint | identical moves on both synced machines; `rcp layout` verifies |
| hand-launched OpenCode server | systemd user service (`opencode.service`) | done by the coordinator before the P2 pilot | previous launch command |
| opencode-controller skill (ad-hoc sessions) | `rcp` tasks | retire in P8 after the replacement passes its gate | skill kept until then |

Private portfolio data (priorities, unpublished ideas) is never tracked in this public
repository (open question A in the plan).
