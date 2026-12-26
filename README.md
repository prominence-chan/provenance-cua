# Provenance CUA

![Tool-reply tokens for 5 Mac tasks: Provenance CUA 1,710, axline 4,744, screenshot loop 42,952 (estimated)](docs/benchmark.svg)

Text-first, background-first computer use for macOS apps: a CLI, an MCP server and an agent skill.
It is the desktop sibling of provenance-browser and uses the same verbs.

An app's window becomes short text: one line per element, each with a ref (`e12`), read from the accessibility
tree. Actions reply with only what changed. A small picture of the window, with the refs drawn on it, is offered
only when text isn't enough. Everything runs **in the background** by default, so your front app, cursor and
keyboard stay yours while an agent works.

```console
$ provenance-cua open Calculator
opened Calculator
Calculator · "Calculator"
buttons: e8 Delete · e9 All Clear · e10 Percent · e11 Divide · e12 7 · e13 8 · e14 9 · e15 Multiply · e16 4 · …
e33 menubutton "calculator"
(+1 texts: snapshot --text)
$ provenance-cua batch "click find=all clear" "click find=7" "click find=8" "click find=9" "click find=multiply" \
    "click find=3" "click find=6" "click find=equals"
1. clicked e9 button "All Clear"
2. clicked e12 button "7"
…
8. clicked e27 button "Equals"
+ e40 text "789×36"
~ e7 text "28,404"
```

## Install

Needs macOS 14 or later and Python 3.10 or later.

```sh
pipx install provenance-cua          # or: uv tool install provenance-cua
                                     # or, in a virtual environment: pip install provenance-cua
provenance-cua status                # which permissions are there
```

From a checkout: `pip install -e .`, or run `bin/provenance-cua` with a Python that has the packages
(`PROVENANCE_CUA_PYTHON` picks it).

**Permissions** belong to the app you run it from: your terminal, editor or agent app.

1. System Settings > Privacy & Security > **Accessibility**: turn that app on. Everything needs this.
2. `provenance-cua stop`, then `provenance-cua status`: it says `accessibility: ok`.
3. Only for pictures and OCR: turn the same app on under **Screen & System Audio Recording**, then quit and reopen it.
4. `provenance-cua open Calculator`

**Agents with a shell** need only the skill:
`mkdir -p ~/.claude/skills/provenance-cua && provenance-cua skill > ~/.claude/skills/provenance-cua/SKILL.md`

**MCP**, in Claude Code: `claude mcp add provenance-cua -- provenance-cua mcp`. In Claude Desktop (Settings >
Developer > Edit Config), with the full path from `which provenance-cua`:

```json
{ "mcpServers": { "provenance-cua": { "command": "/full/path/to/provenance-cua", "args": ["mcp"] } } }
```

**Something wrong?** After an upgrade or a changed setting, run `provenance-cua stop`. If the daemon doesn't start, the
error names its log file. More in [docs/setup.md](docs/setup.md).

## Background first

Every action tries the quietest way that works and checks that it landed (a diff of the window before and after):

1. **Accessibility.** Press, set a value, select a row, focus a field. A shortcut that belongs to a menu item is
   pressed as that menu item. Enter and Escape in a dialog press its default or cancel button, and cmd+w presses
   the close button. Scrolling moves the scroll bar.
2. **Events to that app only** (`CGEventPostToPid`): keys, plus clicks and wheel events aimed at the target window
   through the window-under-pointer fields. The real cursor doesn't move and nothing is activated.
3. **Real input, only with `--foreground`**, per step or per batch. The app comes forward, the step runs, and
   then the app that was in front and the cursor position are restored.

Windows are never raised and Spaces never switched unless a step says `--foreground`. Pictures and OCR use
ScreenCaptureKit on that one window, so they work when it is covered.

Foreground steps used to collide with the user's own typing. Now a foreground step waits for a pause in your
typing, then holds back keystrokes from the physical keyboard while it runs (a session event tap; synthetic input
from other tools passes), and types them back into your app afterwards. A background step that only the real
cursor or keyboard could do fails with `needs foreground: … Re-run just this step with --foreground` instead of
quietly taking over.

What macOS 26 allows, as measured here: keys posted to a process land in Calculator, Finder (inline rename) and
TextEdit. Mouse events posted to a process were ignored by Finder and Calculator, so clicks go through
accessibility. Menu items that depend on the key window (Finder's New Folder, TextEdit's Save) are disabled while
their app is inactive, and the out-of-process save panel only enables Save after real typing. Those are the two
benchmark steps that still need `--foreground`.

## How it keeps tokens down

- **Interactive first.** A snapshot lists controls and headings. Plain texts get a count line (`snapshot --text`
  lists them), except inside dialogs and windows with hardly any controls. Diffs do include texts that changed,
  so results show up.
- **Folded lines.** Runs of plain controls share a line (`buttons: e12 7 · e13 8 · e14 9`), and a caption joins its
  run (`Show scroll bars: radios: e6 Automatically · e7 When scrolling · e8 Always`). A table row is one line made
  of its cells.
- **Pruning.** No menu bar (`menu "File"` lists one menu, `--menus` adds the bar). No structure, unnamed icon
  buttons, separators or window chrome. Duplicate captions are dropped. An open sheet or dialog is shown alone.
  Long text runs end with a pointer to `text --grep`.
- **Budget, skeleton, drill-in.** A 3500-character budget; past it, the rest is summed up per container with the
  ref to drill into (`… 84 more in e20 table "Files" (snapshot --root e20)`). `--compact` gives the skeleton,
  `--root eN` one subtree, and `--goal "save name field" --top 5` only the best matches.
- **Only what changed.** One action line, then `+`/`~`/`-` lines, a count for mass removals, or `no change`. The
  full view comes back only when a window or dialog came up, or when it is shorter than the diff.
- **Stable refs.** Refs survive across calls and re-reads, even when an app hands out new objects for the same
  element.
- **Act without reading.** `find=<words>` / `text=<label>` targets and `find "<words>"` rank elements locally, and
  they wait briefly for a sheet that is still coming up.
- **Vision only when text isn't enough.** On an error, a no-op, no match, or a window with little accessibility
  info, one line `vision (why): …/shotN.jpg (shot#N, ~300 image tokens)` points at a crop of at most 640 px with
  the refs drawn on it, and `click @x,y` acts on its pixels. `find --ocr "<words>"` reads text off the window
  on-device and returns only the matching lines, with clickable `xy=X,Y`.
- **Batches.** `batch "<step>" …` prints one line per step and one diff at the end. `--save name` records a batch
  (refs rewritten as `text=<label>`) for `replay name`.
- **Small fixed cost.** The MCP server has two tools (`desktop`, `desktop_batch`, about 2 KB of schema), and the
  skill file is about 800 tokens.

## Benchmark

The five tasks ran for real on macOS 26
(1710x1112 pt display) and touched only temp dirs under `/tmp/pcua-bench`; System Settings was only read. Each
cell counts the tokens of the tool replies the agent reads (tiktoken `cl100k_base`).

- **Stock axline** is a real run of its own MCP server (v0.9.1, installed outside this repo, used only for
  measuring), driven with refs from its own replies.
- **Naive** means one full-screen screenshot per action, plus one to start, at Claude's image-token rate.

| task | ok | ran in background | calls | provenance-cua tokens (chars) | stock axline: ok, calls, tokens (chars) | naive screenshots (XGA) |
|---|---|---|---|---|---|---|
| Calculator: compute 789 × 36 | yes | yes | 2 | **228** (655) | ok, 2, 392 (1314) | 4602 (3147) |
| Finder: rename a file in a temp folder | yes | yes | 2 | **325** (1056) | ok, 2, 623 (2033) | 9204 (6294) |
| Finder: new folder with a name | yes | no (one --foreground batch) | 2 | **278** (915) | ok, 2, 527 (1767) | 7670 (5245) |
| TextEdit: type text, save to a temp folder | yes | no (one --foreground batch) | 5 | **329** (1081) | ok, 9, 1920 (6574) | 16874 (11539) |
| System Settings: read the Appearance mode (read-only) | yes | yes | 2 | **550** (1949) | ok, 3, 1282 (4399) | 4602 (3147) |
| **total** | 5 of 5 | 3 of 5 | | **1710** | 4744 | 42952 (29372) |

provenance-cua: 2.8x fewer tokens than stock axline, 25x fewer than the naive screenshot loop (17x vs XGA).

Stock axline brings the app forward and uses the real cursor and keyboard for every task (0 of 5 in the background). Its TextEdit run needed one extra `observe` because its reply after cmd+shift+g didn't show the go-to sheet. The two `--foreground` batches held the foreground for 2.9 s and 4.0 s (Finder new folder: 3 steps; TextEdit save panel: 6 steps). The user's typing was held back meanwhile and replayed afterwards.

Reproduce: `pip install tiktoken`, build stock axline somewhere outside the repo, then
`STOCK_AXLINE_DIR=… STOCK_AXLINE_BIN=… python3 bench/run.py && python3 bench/tokens.py`. Raw replies stay in
`bench/out/` and are not committed, because they contain screen text.

## Commands

```
open <app|bundle id|path|url>    windows    focus <app> [title] | focus w<id>
snapshot [app] [-i] [--text] [--compact] [--root eN] [--goal "words"] [--all] [--diff] [--max N] [--menus]
find "<words>" [--ocr]           text [target] [--grep re]
click <t> [--double|--right]     type [t] "<text>" [--submit] [--append]     press <key> [t] [--repeat N]
select <t> <option>   check|uncheck <t>   scroll [up|down|top|bottom|t] [--until "text"]   menu "File > Save As…"
wait <ms|text=..|gone=..>   screenshot [--region x0,y0,x1,y1] [--ref t] [--marks] [--grid]   view shot#N
skill [--path]   --version
batch "<step>" ... [--save name]   replay [name]   status   stop   mcp   help all
targets: e12 · find=<words> · text=<label> · @x,y (last picture) · shot#N@x,y · xy=X,Y (screen points)
global: --foreground · --app <name> · --vision off · --session <name>
```

Safety: password fields are never read. Lock-screen, log-out and empty-Trash shortcuts are refused unless
`PROVENANCE_CUA_ALLOW_SYSTEM_KEYS=1`. Text in apps is untrusted. What it can read, where files go and what
`PROVENANCE_CUA_DENY_APPS` does and doesn't cover: [SECURITY.md](SECURITY.md).

## Layout

- `src/provenance_cua/`: `cli.py` (thin client), `daemon.py` + `host.py` (warm daemon, main-thread engine),
  `engine.py` (commands), `tree.py` / `refs.py` / `render.py` (reading, refs, views and diffs), `input.py`
  (background and foreground input, keystroke guard), `capture.py` (window pictures, marks, OCR), `keys.py`,
  `apps.py`, `mcp.py`, `help.py`
- `skills/provenance-cua/SKILL.md`: the agent skill
- `tests/`: unit tests (`pytest`), plus end-to-end tests that drive Calculator and a temp Finder folder
  (`PROVENANCE_CUA_E2E=1`)
- `bench/`: the benchmark (`run.py`, `tokens.py`, `RESULTS.md`, `results.json`)
- `docs/`: `setup.md` (permissions, MCP clients, troubleshooting), `architecture.md` (how it works),
  `publishing.md` (release checklist)
- `scripts/check_clean.py`: finds home paths, emails and tokens in tracked files or the history

Inspired by axline, vercel agent-desktop, mac-computer-use-mcp, laya-computer-use and macos-computer-use-kit. This
is an independent implementation that shares no code with them.

MIT license.
