---
name: preprint-preview
description: Start, check, open (including in the OpenCode desktop app's browser) or stop a paper's live HTML preview (watch.py), and check delivery of the questions asked in it (select text -> Ask), which the preview server queues in the project's live OpenCode session. Use at the start of a writing or review session, when the user asks to start, open or restart the preview or the watcher, when the preview is down or shows an old build, or when a preview question did not arrive, or to review a revision with the changes since a baseline marked up (Clean | Marked toggle, latexdiff).
---

# Preprint preview

The live preview renders the paper's HTML preprint from the PDF build and
serves it locally. It is for writing and review only and is never deployed: the
Ask feature does not exist on the published site. The tools are in
`.agent/shared/tools/preprint_site/`; below, `T/` abbreviates
`python3 .agent/shared/tools/preprint_site/`. Run everything from the paper
root. A paper has a preview when it has `site/site.json`.

## Just open it

When the user asks only to open (or show, or bring up) the preview, do not start,
restart or rebuild anything:

1. `T/start_preview.py --status`. If it exits 1, the preview is not running:
   say so and offer to start it (next section); do not start it unasked.
2. Otherwise open the printed address for the user (see "Open it for the
   user"). Reuse a tab already showing it: `tabs.list`, then `navigate` and
   `tabs.focus` that tab; open a new tab only when none shows it.

## Start it

```
T/start_preview.py              # start, or reuse the running one; prints the address
T/start_preview.py --status     # exit 0 and the address if running, 1 if not
T/start_preview.py --stop       # stop a watcher start_preview.py started
T/start_preview.py -- --build-pdf   # arguments after -- go to watch.py
```

`start_preview.py` is idempotent: a watcher that answers at the address in
`.agent-runtime/preview/url` and reports this repository is reused, so calling
it at the start of every session is safe. A new watcher runs detached (it
outlives the turn), logging to `.agent-runtime/preview/watch.log`. Never start
`watch.py` in the foreground from an agent: it blocks the turn.

Then open it for the user (next section) or tell them the address.

## Open it for the user

**In the OpenCode desktop app** (the `browser` tools are available), open the
preview in the app's own browser. Load the `browser` skill first. The in-app
browser loads pages through the connected OpenCode server's network, so the
address `start_preview.py` printed works as is, even when the server runs on
a remote machine: no SSH forward, tailnet address or tunnel is needed.

The first navigation in a session often fails with `[browser.navigation_failed]
Navigation timed out after 15s before a page committed` while the in-app
browser starts up; an immediate retry loads the page. The watcher is not at
fault. Retry once before you diagnose anything, and do not report the first
timeout to the user:

```js
const url = "<address from start_preview.py>"
const open = () => tools.browser.tabs.open({ url })
let tab
try { tab = await open() } catch (e) {
  if (!String(e).includes("browser.navigation_failed")) throw e
  tab = await open()          // the first navigation of a session often times out once
}
return tab                    // tab.title is the paper's title when it loaded
```

Only if the retry also fails, check `T/start_preview.py --status`, `curl -s
-o /dev/null -w '%{http_code}' <address>` and the end of `watch.log`. Do not
conclude that the in-app browser cannot reach the server, and do not switch
between `127.0.0.1` and `localhost` to work around a single timeout.

**In another browser**, give the user the address. The watcher listens on
127.0.0.1 by default; when the server is a remote machine, reach it over an
SSH forward (`ssh -L 8765:127.0.0.1:8765 <host>`) or, when the user asks, serve
it on a private network address with `-- --host <address>`; anyone who can
reach that address can send Ask messages into the session. In a Codespace use
the forwarded port (keep it private).

## If it does not start

Read the end of `watch.log`. The usual cause is a missing PDF:
the preview follows the PDF build, so build the PDF once
(latex-build skill) or pass `-- --build-pdf`. After edits, build
the PDF once per unit of work, or run `T/watch.py --request` for changes
that need no PDF; see the Live HTML preview rules in `AGENTS.shared.md`.

## Clean and marked views (reviewing a revision)

With a diff baseline the preview also shows a **Marked** copy: the current
manuscript with the changes since that Git commit or tag marked up (added
text blue and underlined, deleted text red and struck through; changed
formulas shown whole, the deleted version in red above the current one; a
formula that only gained its equation number, or only changed its label, is
shown once, unmarked, with just a new number marked as added).
The baseline is `review.baseline` in `research-project.yml`, e.g.
`"review": {"baseline": "v1.0-submitted"}`, or `-- --baseline <ref>` for
one run (`--baseline ''` turns it off). Without a baseline the preview is
unchanged.

- A **Clean | Marked** switch in the lower right flips the view and keeps
  the position (anchored to the nearest section or equation label).
- In Marked: ◀ ▶ (or `p` / `n`) step through the changes; the bar shows the
  change count, the baseline and when the marked copy was built. **PDF**
  downloads the marked copy typeset by latexdiff (`/__marked.pdf`) in the
  same style (under LuaLaTeX, lua-ul draws the underline and strike-through;
  other engines get the colours alone).
- The marked copy is rebuilt after each clean rebuild and may lag behind it
  (seconds to a minute); the last good one stays up if a build fails.
- Ask works in both views and always points at the clean source file and
  lines; deleted text in the selection is left out.

**Local preview only (hard rule).** The marked view, the toggle, change
navigation and explanations exist only in the preview server. The public
site (`build_site.py`, Pages) shows only the clean manuscript and the
reproducibility links: it never reads the review settings, refuses a marked
render, and never copies `diff.pdf` or explanation data. Reviewer reports
are confidential peer review: never put them in any committed file or built
site output.

### Hover explanations

Hovering over (or tapping) a change in Marked shows why it was made: the
review point(s) it answers ("Reviewer A, point 3: <request> → <response>")
with a link into the response letter. Changes nothing explains get a dotted
orange "unexplained" style; **only unexplained** steps through and
highlights just those, which is a useful review check in itself.

The explanations come from a **private sidecar** under `.agent-runtime/`
(never committed or published), set by `review.annotations` in
`research-project.yml` (it must start with `.agent-runtime/`) or
`-- --annotations <path>`. Format (JSON, `preview-review-annotations/1`):

```json
{"schema": "preview-review-annotations/1",
 "response_letter": ".agent-runtime/<revision>/response.pdf",
 "points": [{"id": "A3", "reviewer": "Reviewer A", "point": 3,
             "request": "short request", "response": "why the change answers it",
             "labels": ["sec:x", "eq:y"], "anchor": "page=4"}],
 "entries": [{"text": "a snippet of the changed text", "points": ["A3"],
              "note": "why this sentence changed"},
             {"label": "eq:y", "points": ["B1"]}]}
```

A change is explained by the first entry whose `text` occurs in it or whose
`label` encloses it; otherwise by the points whose `labels` contain its
nearest enclosing equation, else subsection, else section. `link` on a
point overrides the letter link; the letter is served only from
`.agent-runtime/`. Draft a first sidecar from a response matrix (points
with `id`, `concern`, `response`, `labels`):

```
T/review_diff.py --draft-from <matrix.json> --annotations .agent-runtime/<revision>/annotations.json [--letter <pdf>]
```

then refine it with `entries` (the review-response-manager skill, step 7, gives
the procedure) and check coverage with
`T/review_diff.py --report --output .agent-runtime/preview/marked`, which lists
unexplained changes, stale entries and over-broad text snippets from the last
marked build. Popups never interfere with Ask: selecting
text inside a change still asks about the clean source lines.

How it is built (`T/review_diff.py --baseline <ref> --output DIR`, which
the watcher runs under `.agent-runtime/preview/marked/`): both versions are
flattened (the baseline read with `git show`, never checked out), diffed with
`latexdiff -t CFONT --math-markup=whole --disable-citation-markup
--exclude-safecmd=label`, and rendered through the same tex4ht pipeline from
a shadow root of symlinks. If latexdiff or the render fails, coarser tiers
follow (math markup coarse, off, then whole paragraphs), so a page is
always produced; the bar's tooltip names the tier used. Nothing in the
paper is written.

## Ctrl-click: open the TeX source

Ctrl-click (Cmd-click on macOS) a word or a displayed equation in the preview
(clean or marked view) to open its source file at that line in a terminal editor
of the OpenCode desktop session. The page posts the word and the words around it
(or the equation's label) to the preview server, which locates the line in the
TeX sources and writes `.agent-runtime/preview/open-request.json`. The desktop
GUI plugin `opencode-plugins/tex-source-open` reads that file through the
OpenCode server, in the directory of the session the window shows, and for each
new request starts a terminal in that session whose program is the editor at the
line (no shell, so login shells that start tmux cannot intercept it), shows its
tab and gives it the keyboard. Quitting the editor closes the terminal.

- **Editor:** `PREVIEW_EDITOR`, `VISUAL` or `EDITOR` in the watcher's
  environment, else `nvim`, `vim` or `vi` from its `PATH`, run by absolute path
  on the server machine, so it reads that machine's editor configuration.
- **File view instead:** start the watcher with `PREVIEW_OPEN_IN=panel` to open
  the side-panel file view. The plugin also falls back to it, with an error
  toast, when it cannot start the terminal.

The plugin must be installed **on the machine that runs OpenCode Desktop**: the
app runs GUI plugins only from its own machine, so the plugin is never listed in
a paper's `opencode.json` (`sync_agent_workflows.py` removes old entries).
Install or check it where the app runs:

```
python3 .agent/shared/tools/install_desktop_plugins.py --host <desktop-host>   # over ssh/scp
python3 .agent/shared/tools/install_desktop_plugins.py --check --host <desktop-host>
```

(without `--host` on the desktop machine itself). Then reload the plugin in
Settings > Extensions > Plugins, or restart the app, and approve its
capabilities: `terminal` (show the terminal tab) and `server-write` (start the
terminal on the server). A brief "TeX source open" toast in a session of the
paper shows it is running. Rerun the installer after the shared core updates the
plugin.

The page shows "Opening file:line" or "Could not find this passage". A click
that is located but does not open means the plugin is not installed, not loaded
or not approved on the desktop machine, or the window shows no session of this
paper.
Links keep their own Ctrl-click.

## Questions from the preview

Selecting text in the preview and pressing Enter (or the Ask button) opens a
box; Enter sends, Esc closes. Each question is recorded in
`.agent-runtime/preview/questions.jsonl` with the passage, its TeX source
lines, section, nearest equation and page/anchor. The preview server then
queues it (delivery `queue`) in this checkout's OpenCode session
(`T/ask_router.py`):

- target: the most recently active, non-archived root session whose location is
  this repository root or worktree; if none exists, a new session titled
  `[preview] <repo>: questions`;
- idempotent: the message ID is derived from the checkout and the question ID,
  and the chosen session is stored on the question, so a retry never duplicates;
- server: `OPENCODE_SERVER_URL` (+ `OPENCODE_SERVER_USERNAME`,
  `OPENCODE_SERVER_PASSWORD`) from the environment, else the local OpenCode
  server on loopback with `OPENCODE_SERVER_PASSWORD` or the background
  service's credentials. The browser never sees the server or its password.

In OpenCode the question arrives as a queued user message that begins
"PREVIEW QUESTION"; answer it like any user message. A question that could not
be delivered stays queued with its error, the page copies the prompt to the
clipboard, and the next Ask (or `T/ask_router.py`) retries it.

Diagnose with `T/ask_router.py --status` (server and target session),
`T/ask_router.py --dry-run` (what would be sent) and `T/ask_inbox.py`
(`--peek`, `--all`, `--json`) for the queue itself.
