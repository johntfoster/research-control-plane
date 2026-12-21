---
name: codespace-reproducer
description: "Pin and test clean-clone development containers and Codespaces (built from the repository's own environment files, with pinned OpenCode 2.x), separating infrastructure startup from scientific reproduction."
---

# Codespace Reproducer

1. Read the existing devcontainer, toolchain lock and local reproduction instructions. Preserve paper-specific environment requirements and immutable source/framework pins. The shared template (`python3 .agent/shared/tools/install_devcontainer.py`, `--check`, `--force`) builds the container from the repository's own `environment.yml` (+ `conda-lock.yml`), `moose-stack.yml` and `scripts/setup-env.sh`, installs pinned OpenCode 2.x with a recorded sha512, and adds no editor or agent extensions and no default model provider; project-specific steps go in `.devcontainer/post-create.local.sh`.

2. Pin the base/prebuilt image by registry digest and record architecture. Confirm referenced source revisions and toolchain dependencies; a mutable latest tag is not a reproducible pin.

3. Build/start the container from a clean clone with submodules initialized. Run the smallest infrastructure smoke test (`opencode --version`, `sync_agent_workflows.py --check`, the environment's interpreter), then separately authorized scientific tests; manuscript freeze forbids manuscript generation during this goal. Route intensive local builds or reproduction to `slurm-compute`; do not use hosted service execution as a fallback for a blocked local queue.

4. Test the hosted Codespace only within authorized service access; creating one costs money, so ask first. Collaborators supply their own provider key as a Codespaces secret and run `opencode` (terminal UI) or `opencode serve` on a private forwarded port. Record the created environment identity, image digest, command/results and cleanup; do not claim a local Docker test proves hosted Codespace startup.

5. Update reproduction evidence and authoritative launch links. Report unavailable architecture/service/scientific gates explicitly; distinguish configuration-valid, local-container-verified and hosted-verified.
