---
name: latex-build
description: Build LaTeX manuscripts with latexmk from the repository's own configuration when a build or validation is needed. Editor-independent; needs only latexmk and the TeX engine.
---

# LaTeX Build (latexmk)

Builds are run with `latexmk` from the repository root. No editor extension is
involved: the same command works in a terminal, Neovim, OpenCode, a Codespace
and CI.

## Workflow

1. Read the repository instructions first. Resolve the canonical manuscript
   root and build directory from `AGENTS.md` and `agent-profile.json`
   (`manuscript_root`, `build_directory`).
2. Use the repository's own build configuration, in this order:
   - a `.latexmkrc` at the repository root (it may set `$pdf_mode`,
     `$out_dir`, `@default_files` and TeX cache variables);
   - a declared build target (`make pdf`, or a command named in `AGENTS.md`);
   - otherwise `latexmk -lualatex -outdir=<build_directory> <manuscript_root>`,
     with the build directory ignored by Git.
   Never invent a different engine than the repository declares
   (`$pdf_mode = 1` pdfLaTeX, `4` LuaLaTeX, `5` XeLaTeX).
3. Run non-interactively and fail fast:
   `latexmk -interaction=nonstopmode -halt-on-error -file-line-error`, adding
   the root file only when `.latexmkrc` does not set `@default_files`.
   `latexmk` already repeats passes and runs BibTeX/Biber until
   cross-references, citations and equation numbers settle; do not hand-roll
   extra passes.
4. Build once per logical unit of work, not after each file save. A running
   HTML preview watcher (`.agent-runtime/preview/url` exists) re-renders after
   each PDF build, so per-file builds cost a preview rebuild each. Wrap a change
   that needs several intermediate builds in
   `python3 .agent/shared/tools/preprint_site/watch.py --hold` and `--release`.
5. Report the PDF path, the root file and only actionable diagnostics:
   errors with `file:line`, undefined references or citations, and overfull
   boxes in edited regions. `latexmk` exit status is the build result; read the
   log in the build directory for details.
6. Optional static checks, when the task is about LaTeX quality: `chktex` on the
   edited files, and the `texlab` language server (OpenCode and Neovim use it
   automatically for `.tex`/`.bib` diagnostics). These advise; they do not
   replace a real build.

## For people working interactively

`latexmk -pvc` rebuilds continuously on save in a terminal, replacing an
editor's build-on-save. Stop it before an agent runs its own build in the same
directory, so two processes never write the same build directory.

## Fallback Notes

- If LuaLaTeX cache writes fail, set `TEXMFVAR=.agent-runtime/tex-cache/var` and
  `TEXMFCACHE=.agent-runtime/tex-cache/cache` (or put them in `.latexmkrc`);
  keep both ignored by Git.
- Treat build outputs, `.aux`, `.log`, `.out`, `.bbl`, `.blg`, `.fls`,
  `.fdb_latexmk`, `.synctex.gz` and PDFs in the build directory as generated
  artifacts. Do not commit them unless the repository declares a tracked PDF.
- `latexmk -C` cleans the build directory when stale auxiliary files cause
  spurious errors; rebuild afterwards.
- A manuscript freeze declared by the repository (e.g. `research.manuscriptFreeze`)
  forbids builds that would change tracked outputs; respect it.
