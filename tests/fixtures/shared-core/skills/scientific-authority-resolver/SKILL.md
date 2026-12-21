---
name: scientific-authority-resolver
description: "Resolve controlling scientific sources and superseded decisions before resuming, extending, or handing off a research project; use when checkouts, formulations, or earlier acceptances conflict."
---

# Scientific Authority Resolver

1. Identify the requested repository with `git rev-parse --show-toplevel`, real path, branch, HEAD and dirty state. Read local AGENTS.md, the project/profile manifests, current goal and relevant continuation record. Do not infer a project from the previous chat topic. Done when the working boundary is explicit.
2. Recover the latest applicable author decisions from accessible visible conversation evidence and local decision records. Record date, source locator, scope and whether each decision replaces or supplements an earlier one. File modification time may select a candidate when requested; it does not by itself establish scientific correctness. Done when current and superseded choices are distinguishable.
3. Resolve the actual manuscript root/includes, notation definitions, source pins, implementation roots and protected evidence. Distinguish a parent theory, local specialization, inherited baseline and external comparison. Read pinned sources only as authorized by the user or declared dependencies. Done when every claimed authority has a readable location and revision or working-tree digest.
4. Produce a compact authority contract: objective; repository/HEAD; controlling sources; active assumptions and phase scope; excluded/superseded alternatives; editable paths; inherited evidence that remains applicable; unresolved conflicts. A prior review vote cannot authorize a different formulation. Preserve original evidence rather than rewriting its status in place. Done when an incoming worker can identify the active formulation without guessing.
5. Resolve demonstrated conflicts from explicit author instructions and source evidence. If materially ambiguous, ask one focused question and continue only independent work. Do not use this check to request permission already granted. For an authorized writing task, store the contract under `agent_workflows/authority.md` or the repository's existing decision record; for a read-only task, return it in the response only. Done when the next action respects the contract and no scientific source changed merely to resolve identity.
