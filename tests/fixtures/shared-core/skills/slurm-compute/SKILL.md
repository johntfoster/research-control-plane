---
name: slurm-compute
description: Schedule intensive research runs, builds, sweeps and verification with Slurm; stage and verify results for x86 jobs.
---

# Slurm compute

1. Read the lab compute policy referenced by the consumer's `AGENTS.md`, including any pre-submit host check. More than 2 cores, roughly 2 GB, or roughly 5 minutes is intensive: schedule MOOSE/MPI, sweeps, parallel builds and heavy figure or validation targets through `sbatch` or `srun`. Lightweight editing, inspection and bounded tests can run directly.
2. Set `-J`, `-c` or `-n`, `--mem`, `-t` and `-o` with `%j` for batch logs. Keep `-N 1`. Use `sacct -j <job-id> -o JobID,State,MaxRSS,Elapsed` (include job steps) for comparable runs; request peak MaxRSS plus 25%, multiplied by MPI ranks for per-rank usage. Never size to `nproc` or free cores. For an interactive `srun`, use the same resource flags; its job-ID output substitution is `%J`.
3. Use arrays capped with `--array=0-19%4` (use a task-indexed result subdirectory and distinct logs), and chains with `--dependency=afterok:<id>`. Never launch intensive work with `nohup`, `&`, `setsid`, `systemd-run`, `tmux`, or chain/poll loops.
4. Use the configured local partition for host-native work from the checkout. Use the configured x86 partition only for an x86 build and inputs, environment, working directory and outputs on shared scratch. Never point a remote job at a synced checkout or host-native binaries. Read [helper usage](references/helper.md) for stage, submit, collect and cleanup.
5. Monitor with `squeue --me` no more often than once a minute, and check terminal state and measured resources with `sacct`. For direct native batch submissions, `sbatch --wait` can wait without polling. Resources/Priority/Dependency pending states are not a reason to bypass the queue. Report down nodes and unexpected stalls; do not fall back to an unscheduled run. Report job IDs, purpose, final state, elapsed time and MaxRSS (or note when accounting has none).
