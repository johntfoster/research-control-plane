---
name: preprint-companion-site
description: Build, update or set up a LaTeX paper's companion website - an HTML preprint with equation-reference hover popups and Tufte margin notes that open the implementing code (C++ or other), the symbolic (SymPy) derivation check, or a figure's reproduction recipe in a sliding inspector. Use after manuscript, implementation, derivation-check, figure or example changes; to add an example or derivation check; to refresh equation-to-code anchors; to deploy; or to set the site up in a new paper repository. Use for any request touching site/, examples/ or SITE_GOAL.md in a paper repository.
---

# Preprint companion site

The tools live in this workflow core at `.agent/shared/tools/preprint_site/`
and run from the paper repository root; everything specific to a paper lives
in that paper's `site/` and examples directories. Read the paper's
`SITE_GOAL.md` and local site skill or `AGENTS.md` first: local publication
limits and scientific authority control. Site work never edits `*.tex`, the
bibliography or implementation behaviour; record what the paper side must
change under "Requests to the paper" in `SITE_GOAL.md`.

Commands below abbreviate `python3 .agent/shared/tools/preprint_site/` as `T/`.

## One site for every paper

Every paper gets the same site with every feature below: papers differ only in
their data (`site/`, examples, `SITE_GOAL.md`), never in which features they
have. A feature with nothing to show yet (no example run, no symbolic check)
is recorded as a gap in `SITE_GOAL.md`, not left out. `T/audit_site.py` checks
the whole set: PDF line breaks, deployment, manuscript render, equation
numbers, citation popups and DOI links, a code-note entry for every numbered
equation, SymPy notes, a RUN example for every figure and table, PGF figures
(`texfig.py --audit`) and the local Ask hook. It must report
`0 failing feature(s)` before a site change is committed; report its `warn`
lines to the author. When a paper's LaTeX differs from what the tools expect
(its own `\input` wrappers, a citation package, a bibliography style), fix it
in these shared tools, never by editing the manuscript or patching one paper.

## Features (keep all of them working)

- **Preprint.** The whole manuscript in HTML (tex4ht + MathJax 3), equation
  numbers identical to the PDF, justified text, title/authors/affiliations from
  `\title`/`\author`/`\affil`, bibliography with a doi.org link for every entry
  that has a `doi` field.
- **PDF line breaks** (opt-in, LuaLaTeX papers, `"exact_line_breaks": true`).
  Body paragraphs, list items, the abstract and float captions break exactly
  where the PDF breaks them, hyphenations included, in Latin Modern at the
  PDF's size, leading and measure (each block with its own width and left
  offset), justified. The renderer re-runs the paper's own source with
  `texbreaks.lua` (a `post_linebreak_filter` that records every line; the
  source is not edited) and checks that run's text against the published PDF
  line by line. A formula that TeX broke across lines is split in the HTML at
  TeX's operator when the glyph counts identify it. The site shows the PDF's
  lines when the window fits the measure, reflows below it, and offers a
  toggle. Paragraphs that cannot be matched exactly (text that differs from
  the HTML, an unidentified break inside inline math) reflow; headings, the
  title block, tables and the bibliography are not set line for line.
- **Reference popups.** Hovering a reference for 1 s (or focusing it with the
  keyboard) shows a popup; clicking still jumps to the target. An equation
  reference shows the rendered display; a citation shows its bibliography
  entry with the DOI opening in a new tab; a section or appendix reference
  shows the heading and the section's first paragraph. Popups are copies of
  the rendered page, so they always match, and stay open while the pointer is
  over them so their links can be used.
- **Margin notes**, stacked in one margin column per display:
  - code label (e.g. **C++**): opens the implementing source at the line that
    evaluates the equation, with tabs when several objects implement it;
  - **SymPy**: opens the symbolic derivation check at the line of each check,
    with the identity it proves and the command to run it;
  - **RUN**: on figures and tables, opens the example's reproduction page.
- **Figure viewer.** A click anywhere in a figure (except its links and margin
  notes) opens it enlarged in a lightbox, from a vector copy (`fig/<name>.svg`),
  with the caption below it. Zoom with the buttons, `+`/`-`/`0`/`1`,
  Ctrl/⌘ + wheel or a pinch, and double-click; drag to pan. Esc, × or a
  backdrop click closes it. In the live preview, the open figure survives the
  automatic reload, so a regenerated plot reappears in place.
- **Inspector.** Clicking a note slides a panel in from the right and shifts
  the text left; the code viewer is highlighted and scrollable through the
  whole file. `?inspect=<label>[&kind=code|proof|repro][&noscroll=1]` is a
  shareable deep link that opens one note.
- **Reproduction pages** per example, listing every file it needs, plus a
  setup page; every listed file opens in the source viewer.

## Pieces

Shared tools (`.agent/shared/tools/preprint_site/`; change them here, never copy them into a paper):

| Path | Role |
| --- | --- |
| `siteconfig.py` | reads the paper's `site/site.json` over defaults; root is the working directory or `PREPRINT_SITE_ROOT` |
| `render_manuscript.py` | tex4ht → `site/manuscript/{body.html,meta.json,fig/,main.pdf}`; run locally, output committed |
| `refresh_anchors.py` | relocates code anchors by `anchor_text`; `--check` fails on drift |
| `audit_site.py` | checks that the paper's site has every feature; must report 0 failing |
| `build_site.py` | assembles the site (stdlib Python; CI runs it); fails on a missing derivation anchor or label |
| `texbreaks.lua`, `texbreaks.py` | line capture during a LuaLaTeX run, and alignment of the captured lines with the HTML |
| `watch.py`, `preview/`, `ask_inbox.py` | live preview for writing and review (see below); local only, never deployed |
| `static/` | `style.css`, `manuscript.js` (popups, notes, inspector, PDF-line fitting), `viewer.js`, `example.js`, vendored MathJax 3.2.2, highlight.js 11.10.0, marked 12.0.2, Latin Modern Roman 10 fonts (`static/vendor/THIRD_PARTY.md`) |

The paper's `.github/workflows/pages.yml` calls `research-site.yml` with
`build-argv: '["python3", ".agent/shared/tools/preprint_site/build_site.py"]'`
and `deploy: true` on pushes to `main`.

Per-repository data (curated):

| Path | Contents |
| --- | --- |
| `site/site.json` | repository URL, brand, `main_tex`, `macros_tex`, `bib`, `build_dir`, preamble lines tex4ht cannot take (`html_drop_preamble_lines`), `equation_label_prefix`, `exact_line_breaks` and `pdf_engine` (default `lualatex`), `anchor_label_prefixes` (labels that get element ids; default sec/fig/tab/app), `input_macros` (the paper's own `\input` wrappers, macro → directory, e.g. `{"paperinput": "paper/"}`), `pgf_without_pdf` (`stop`, or `typeset` a PGF figure whose PDF is missing or stale alone into `.agent-runtime/pgf-figures/`, with `pgf_preamble`), `code` (name, note label, description, dirs, suffixes, exclude, extra files), `examples_dir`, examples page text, output dir |
| `site/static/` (optional) | overlay copied over the shared assets, e.g. extra CSS |
| `site/data/equation-anchors.json` | `equations`: label → implementations `{file, line, line_end, object, method, role, confidence, anchor_text}` |
| `site/data/derivation-checks.json` | `scripts`: `{script, title, run, writes, summary, checks: [{name, anchor_text, labels, confidence, statement}]}` |
| `examples/<id>/example.json`, `README.md`, `inputs/` | one reproduction recipe per verified example |
| `examples/SETUP.md` | building the implementation |
| `SITE_GOAL.md` | the site's durable goal and honest per-example status |

## Live preview while writing

Start, open and stop the preview, and set up Ask delivery, with the
preprint-preview skill (`start_preview.py`). The
watcher itself, `python3 .agent/shared/tools/preprint_site/watch.py`, serves the HTML preprint at `http://127.0.0.1:8765/` (the next free port if
taken; the address is written to `.agent-runtime/preview/url`); open it in any
browser. The preview follows
the PDF build, so what is reviewed is what will be submitted: equation numbers
come from that build's aux, and the line capture is checked against its PDF.
It writes only under `.agent-runtime/preview/`; `site/manuscript/` is untouched.

- Rebuild trigger: a finished PDF build (`latexmk -pvc` for people, or the agent's
  one build per unit of work), `watch.py --request`, or site-data changes.
  Source saves alone trigger nothing unless `--build-pdf` is given.
- Rate rules: `--hold`/`--release` pause and resume (a hold expires after
  10 min); changes still arriving are settled (`--settle`, 1.5 s) but capped
  (`--max-wait`, 120 s); builds are spaced by `--cooldown` (at least 10 s,
  else twice the last build, at most half of `--max-wait`); an explicit request
  skips settling and cooldown; with no preview page open the preview is only
  marked out of date (`--eager` overrides); an unchanged render input
  (sources, aux, bbl, render tools, `site.json`) skips the render; builds run
  under `nice`.
- Speed: the first render uses htlatex's three passes in a kept stage
  (`.agent-runtime/preview/stage`); later renders use one pass (about 15 s
  here) and the line capture runs alongside tex4ht. A one-pass render can
  differ from a three-pass one in tex4ht table cell spans; published renders
  always use three passes.
- Ask: selecting text shows an Ask button. The question, the passage (formulas
  as TeX, line-break hyphens removed), its TeX source lines, section and
  preceding equation go to `.agent-runtime/preview/questions.jsonl`, and the
  preview server queues each question in the project's live OpenCode session
  (`ask_router.py`, preprint-preview skill). Agents can also read
  queued questions with `ask_inbox.py` (`--peek`, `--all`, `--json`). Ask is
  local only: the published site never contains it.

## Routine update (after manuscript or code changes)

1. **PDF first.** Equation numbers and the bibliography come from the PDF
   build (shared latex-build skill).
2. **Render.** `T/render_manuscript.py`. It must report 0 TeX
   errors and 0 unresolved references, and as many equation blocks as
   numbered displays. Figures are rasterized (PNG with transparency, plus an
   SVG for the figure viewer) from the build PDFs named in `\includegraphics`,
   and matplotlib PGF figures (`\import{dir/}{x.pgf}`, `\input{x.pgf}`) from
   the `x.pdf` that `texfig.save()` writes beside them, at their printed width.
   The render stops if that PDF is missing or older than the PGF: re-run the
   figure's generator (matplotlib-pgf-figures skill). Add a verified DOI to the bibliography rather than
   editing HTML.
   - With `exact_line_breaks`, the renderer also prints how many body
     paragraphs are set line for line and whether the capture is identical
     to the published PDF. It must be identical: a difference means the PDF
     was not rebuilt from the same sources. The capture uses the same
     `build/` auxiliary files, so build the PDF first.
   - If another session has uncommitted manuscript edits, render in a clean
     worktree (`git worktree add --detach <dir> HEAD`, copy in only the files
     being published, symlink the figure directories under `build/`) and copy
     its `site/manuscript/` back, so unreviewed text is not published.
3. **Anchors.** `T/refresh_anchors.py`. Shifted code is relocated
   automatically. A code anchor's `anchor_text` is the whole stripped source
line (recorded by the script); a derivation anchor's is a substring. For a
**broken** anchor, open the equation and the code, fix
   `file`/`line`/`line_end`/`role`, and delete `anchor_text` to re-record it.
   For an **unmapped** label add an entry: the lines that evaluate the
   expression, not the declaration, or `"implementations": []` with a note.
   Remove **stale** labels. `--check` must pass.
4. **Derivation checks.** When a symbolic check is added or changed, add or
   edit its entry in `site/data/derivation-checks.json`. `anchor_text` must
   occur exactly once in the script (the build fails otherwise); `labels` are
   the equations whose derivation the check proves. State limits in the
   `statement` (e.g. a special case only) and use `confidence` `medium` when
   the mapping to the printed equation is indirect. Only scripts that check
   the current manuscript belong here; frozen review snapshots do not.
5. **Examples.** If a figure, table or driver changed, update its example. If
   a run finished, set `status` to `complete` and remove the gap from
   `SITE_GOAL.md`.
6. **Build and inspect.** `T/build_site.py`; any
   `missing in <example>` line is a defect. Before committing, verify:
   - **Widths.** No display wider than the text column (714 px at the default
     width): load the page headless, compare each `.eqblock mjx-container svg`
     width with the `article` width, and split any overrun in the source,
     resolving its number with the latex-equation-resolver skill and keeping
     every bracket pair on one line.
   - **Popups, notes and the figure viewer** with a probe script and
     screenshots (`window.preprintLightbox.open(figureElement)` opens the
     viewer from a probe).
   - **PDF lines** (when enabled): in a window wider than the measure, every
     non-final `.tl` line must reach the right margin and no line may extend
     past it by more than a few pixels (compare each span's box with a
     `Range` over its contents after `document.fonts.ready` and MathJax's
     `startup.promise`). Compare a screenshot with the same passage of the
     PDF (`pdftocairo -png -f N -l N`).

   Headless snap Chromium cannot read hidden directories or write `/tmp`, so
   build into `$HOME/snap/chromium/common/<name>` with `--output`, and use
   `--allow-file-access-from-files --virtual-time-budget=20000`. Scrolled
   captures come out blank: use a tall window (e.g. 1500x9000) with
   `noscroll=1`. Chromium resizes the page at capture time, and a resize
   closes the popup, so a popup screenshot needs the popup's `hidden` setter
   disabled in the probe; check popup timing from `--dump-dom` instead.
7. **Audit.** `T/audit_site.py` must report `0 failing feature(s)`.
8. **Commit and deploy** with the shared `commit` skill. A push to `main`
   deploys through `pages.yml`; pushing needs the author's authorization for
   that session. Then check the run conclusion (`gh run list --workflow
   pages.yml`) and fetch the deployed page and one example page.

## Adding or revising an example

1. Trace the chain: figure PDF → plot script → evidence it reads → inputs →
   input generator and its exact arguments → binary or source tree. Record
   gaps honestly; never claim reproducibility that has not been rerun.
2. `examples/<id>/example.json`: `order`, `labels` (manuscript `fig:`/`tab:`
   labels, which place the **RUN** notes), `status` (`complete`, `running`,
   `pending`), `cost`, and `files`, each `{path, role}`.
3. Copy needed files that live under ignored directories into
   `examples/<id>/inputs/<original path minus first directory>` (at most 5 MB
   each) and name the origin in `role`. Prefer drivers that write tracked inputs.
4. `README.md`: what is verified against what, commands from the repository
   root, outputs, cost, the code revision of the published result, known gaps.
5. Rebuild and open `reproduce/<id>.html`.

## Setting up a new paper repository

1. Pin this workflow core as `.agent/shared` (the paper-repository
   bootstrapper does this) and add `pages.yml` as above.
2. Write `site/site.json` with `"exact_line_breaks": true` (LuaLaTeX
   papers). Find the `html_drop_preamble_lines` by running the renderer:
   packages tex4ht rejects (fontspec, microtype, unicode-math) go there. The
   `\eqref` override is injected after `\input{<macros_tex>}`, or before
   `\begin{document}` when there is none. Sections are followed through
   `\input`, `\include` and the paper's own wrappers named in
   `input_macros`. Citations from `\cite` or natbib, and DOIs the
   bibliography style prints or the `.bib` holds, come out as the same markup.
3. Convert every figure to matplotlib PGF (matplotlib-pgf-figures skill), so
   `texfig.py --audit` passes and the web figures share the PDF's fonts and
   transparent backgrounds.
4. Start `site/data/equation-anchors.json` as `{"equations": []}` and run
   `T/refresh_anchors.py` to list unmapped labels; give every numbered
   equation an entry, mapped as in step 3 above or with
   `"implementations": []` and a note. If the paper keeps an equation-to-code
   inventory, start from it but anchor each entry to the evaluating lines.
5. Write `site/data/derivation-checks.json` for every symbolic (SymPy) or
   independent derivation check of the current manuscript, and one example
   per figure and table (see above) with `examples/SETUP.md`.
6. Add a `SITE_GOAL.md` (objective, how the site is built, acceptance
   criteria, per-example status, requests to the paper) and, if needed, a
   short local skill holding only that paper's publication limits.
7. Check Ask delivery with `T/ask_router.py --status` (see Live preview);
   nothing is installed per harness.
8. Render, build, run the width check, inspect every feature listed at the
   top, and run `T/audit_site.py`. The renderer handles `equation`, `align`,
   `gather`, `multline`, `flalign`, `eqnarray` and their starred forms; extra
   labels in a multi-row display become anchors inside the same block.

## Rules

- Never publish third-party PDFs, unpublished collaborator material or review
  snapshots of them; the paper's local rules name the paths, and its
  `.gitignore` must exclude them.
- Keep vendored libraries pinned and local; no CDN links. Fix tool bugs in
  this core and advance each paper's pin after validating that paper.
- `site/manuscript/` is generated: re-render it, never hand-edit it.
- Low-confidence anchors stay marked until the author reviews them.
