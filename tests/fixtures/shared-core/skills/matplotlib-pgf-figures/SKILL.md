---
name: matplotlib-pgf-figures
description: Make, convert or check a paper's plots so that every figure is drawn with matplotlib and exported to PGF, typeset by the paper's own LaTeX engine in the document's fonts and sizes, and shown with the same typesetting in the HTML preprint and live preview. Use for any request to create, restyle, regenerate or audit a plot, chart or figure in a LaTeX paper repository, or when a figure's fonts do not match the text.
---

# Matplotlib figures exported to PGF

Every plot in a paper is drawn with matplotlib and exported to PGF. LaTeX then
sets the figure's text and mathematics in the paper's own fonts, so a label
such as `$S_g$` matches the symbol in the text. Each figure is made at its
printed width and is never scaled in the manuscript, so 9 pt in the figure is
9 pt on the page. The paper's local instructions and scientific authority
still apply. This skill sets how figures are made, never what they show.

The helper is `.agent/shared/tools/figures/texfig.py`. It needs only
matplotlib, the paper's TeX engine and poppler (`pdffonts`).

## Writing a figure script

```python
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[N]              # paper repository root
sys.path.insert(0, str(ROOT / ".agent/shared/tools/figures"))
import texfig

texfig.setup()                                          # before any pyplot figure
fig, axes = texfig.figure(width=1.0, aspect=0.40, ncols=2)   # 1.0 = \textwidth
...                                                     # plot as usual
texfig.save(fig, ROOT / "build/<area>/<name>")          # writes <name>.pgf and <name>.pdf
```

- `width` is the printed width as a fraction of `\textwidth`, and `aspect` is
  height over width. Choose the width the manuscript will use; do not resize
  afterwards.
- `setup(font_size=8)` sets a smaller base size for a dense multi-panel figure.
  Tick labels and legends are 1 pt smaller. Other rcParams can be passed as
  keywords. Do not set `fontsize=` on individual artists; let the rc sizes
  apply.
- Figure and axes backgrounds are transparent by default, so the page shows
  through in print and on the web. Legends stay opaque, so curves do not show
  through them. For an opaque figure, pass
  `texfig.setup(**{"figure.facecolor": "white"})`.
- Do not call `tight_layout`, and do not save with `bbox_inches="tight"`.
  Constrained layout is on, and a tight box changes the width. For a legend
  shared by several panels, use
  `fig.legend(..., loc="outside upper center", ncols=k)`.
- Labels are LaTeX. Put math in `$...$`. Escape `%`, `&`, `#` and `_` outside
  math. Use only macros that the configured preamble defines.
- Very dense artists (images, meshes, scatter plots with about 10^5 points)
  should be passed `rasterized=True`. matplotlib writes them as PNG files
  beside the `.pgf`, and the PGF picture stays small enough for TeX's memory.
- `save()` writes `<name>.pgf` for the manuscript and `<name>.pdf` from the
  same PGF with the same engine and preamble. The PDF is used for quick looks,
  for the HTML site and for the font check. The `.pgf` defines
  `\mathdefault` itself (with `\providecommand`), so it compiles in any
  preamble that loads `pgf`.
- Keep the script's data logic, assertions and provenance records unchanged
  when you restyle it. After a rerun, compare its JSON records with the
  previous ones; the numbers must be identical. A script that refuses to
  overwrite, or that checks binary or library hashes, keeps those gates. If
  the bound inputs no longer verify, stop and report it. Do not bypass the
  check to restyle the figure.

## Paper settings

`figure-style.json` at the repository root is optional. Its defaults suit an
11 pt article with 1 in margins, set in Latin Modern by LuaLaTeX:

```json
{"texsystem": "lualatex", "textwidth_pt": 469.755, "font_size_pt": 9,
 "preamble": ["\\usepackage{fontspec}", "\\usepackage{amsmath,amssymb,bm}"]}
```

Set `textwidth_pt` to the value of `\the\textwidth` from the paper's log, and
make `preamble` load the paper's font packages (for example
`\usepackage{newtxtext,newtxmath}` under pdfLaTeX, with `"texsystem":
"pdflatex"`). Its fonts must match the manuscript's.

## In the manuscript

Load the packages once in the preamble: `\usepackage{pgf,import}`. Then include
each figure with:

```latex
\begin{figure}[htbp]
 \centering
 \import{build/<area>/}{<name>.pgf}
 \caption{...}
 \label{fig:...}
\end{figure}
```

Use `\import`, not `\input`: it also finds the PNG files of rasterized
artists. Do not wrap the figure in `\resizebox` or `\scalebox`. Change
`width` in the script instead.

## Checks before a figure is done

1. Run the generator. Then run
   `python3 .agent/shared/tools/figures/texfig.py --check build/<area>/<name>.pdf`;
   it fails if any font is not a TeX font (for example DejaVu Sans).
2. Run `python3 .agent/shared/tools/figures/texfig.py --audit` from the paper
   root. It lists every graphic the manuscript includes: `ok` for a conforming
   PGF figure, and `NOT PGF`, `STALE` or `FONTS` otherwise. Report every
   figure that remains nonconforming, with its reason.
3. Build the PDF once with the latex-build skill (latexmk). Inspect the
   rendered page: legends must not cover data, nothing may be clipped, and the
   labels must match the notation in the text.

## HTML preprint and live preview

The preprint-companion-site renderer handles PGF figures itself.
`\import{dir/}{x.pgf}` and `\input{x.pgf}` are taken from the `x.pdf` beside
the PGF. That PDF is rasterized to `fig/x.png` at the printed width, and
`fig/x.svg` is written for the enlarged view. The web figure therefore has
the same typesetting as the PDF. The render stops with a message if `x.pdf`
is missing or older than `x.pgf`, so re-run the generator rather than
editing the output. In the preprint and the live preview, clicking anywhere
in a figure opens it enlarged. See the preprint-companion-site skill.

## Converting an existing figure

Follow the chain from the figure to its plot script and the evidence the
script reads. Then:

1. Replace the backend setup (`matplotlib.use('Agg')`, `figsize=`) with
   `texfig.setup()` and `texfig.figure(width, aspect, ...)`. Remove
   per-artist font sizes and `tight_layout`.
2. Replace `savefig` with `texfig.save`. Record the `.pgf` beside the `.pdf`
   in any artifact list or hash record.
3. Regenerate the figure and confirm that its records are unchanged. In the
   manuscript, replace `\includegraphics[...]{x.pdf}` with
   `\import{dir/}{x.pgf}`.
4. Run the checks above. If a figure cannot be regenerated (missing inputs, a
   failed provenance gate), keep its `\includegraphics`, convert the script
   anyway, and record the gap for the author.
