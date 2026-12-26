# Architecture

provenance-cua is a Python package on pyobjc. There is no helper binary: the macOS APIs (accessibility, Quartz
events, ScreenCaptureKit, Vision) are called directly from Python.

```
provenance-cua (cli.py)  --unix socket, 1 JSON line each way-->  daemon.py --> host.py (main thread) --> engine.py
provenance-cua mcp (mcp.py, stdio JSON-RPC) ---------------------------------> host.py (in process) --> engine.py
```

- **cli.py**: the thin client. With no arguments it prints the short help and starts nothing. Other commands go to
  the daemon in one round trip; the client starts the daemon if needed. It imports only the standard library, so a
  call costs about 30 ms plus the work.
- **daemon.py**: one per user, at `~/.provenance-cua/daemon.sock` (mode 0600). It keeps sessions (target app,
  pinned window, refs, what the agent last saw) between CLI calls and exits after 30 idle minutes.
  `PROVENANCE_CUA_SESSION` / `--session` selects a session, so parallel agents don't share refs.
- **host.py**: runs every command on the main thread and turns the NSRunLoop between commands, so AppKit's view of
  running apps stays current. Requests from socket or MCP threads are queued.
- **engine.py**: the commands. Every action follows the same shape: read the target window, resolve the target,
  act through the cheapest tier that works, settle, then reply with the action line plus the diff against what the
  agent last saw.

## Reading (ax.py, tree.py, refs.py)

`tree.read(window)` walks the window depth first. Each element costs one `AXUIElementCopyMultipleAttributeValues`
round trip for role, subrole, title, description, value, enabled/focused/selected/expanded, frame and children.
Roles are mapped to short words (`AXPopUpButton` → `popup`, subrole `AXSecureTextField` → `password`, whose value
is never read). Elements outside their scroll area's visible rect are marked `hidden`. They are kept for `find`
and `scroll --until`, but only up to 150 of them: a file browser with thousands of items would otherwise cost
seconds per read. The walk also stops at 5000 nodes or 3 s. A context menu or menu-bar menu that is open (an
`AXMenu` child of the app) is appended. The menu bar itself is read only with `--menus`. Every accessibility call
has a 1.5 s messaging timeout, so a hung app can't hang the tool.

`Refs.assign` gives each node a ref that lasts the whole session. An element keeps its ref while it is the same
element (`CFEqual`, bucketed by `CFHash`). When an app hands out new objects for the same thing (SwiftUI,
reloaded lists), the element is found again by a path signature: role, label, identifier, three ancestors, and
its rank among same-looking siblings.

## Rendering (render.py)

Pure functions over nodes, unit-tested with fake trees.

- `shown()` picks the nodes that get a line. Structure (groups, split views, scroll areas, tables) gets no line of
  its own. A row is one line made of its cells' texts. Unnamed icon buttons, separators and the window's
  close/minimize/zoom buttons are left out. A text that repeats a neighbour's label is dropped.
- `view()` (default): interactive elements and headings. Plain texts are listed with `--text`, inside a sheet or
  dialog (which is shown alone), or in windows with fewer than three controls. Otherwise a count line says they're
  there. Runs of three or more plain same-role controls are folded onto one line
  (`buttons: e8 7 · e9 8 · e10 9`), and a short text right before such a run becomes its caption.
  More than six texts in a row are cut, with a pointer to `text --grep`.
- Budget: 3500 characters by default. Past it, the rest is summed up per container with the ref to drill into
  (`… 84 more in e20 table "Files" (snapshot --root e20)`).
- `skeleton()` (`--compact`): one line per big container with a five-label preview.
- `score()/rank()/best()`: local fuzzy matching for `find`, `find=`, and `--goal`. It normalises case, invisible
  marks and digit grouping, gives exact labels a bonus, treats role words as hints, and prefers the control over
  its caption on ties.
- `diff()`: compares `{ref: line}` maps. Changed, added and removed elements become `~`, `+` and `-` lines. New
  runs are folded. Five or more removals collapse to one count line, and identical swaps are dropped. When another
  window or a sheet came up, or the diff would be longer than the view, the reply is the full view instead.
  Diffs include texts, so results (`~ e7 text "28,404"`) show up even though default views leave texts out.

## Acting: the tiers

| | background (default) | `--foreground` |
|---|---|---|
| click | `AXPress`; rows via `AXSelected`/`AXSelectedRows`; fields via `AXFocused`; `AXOpen`/`AXShowMenu` for double/right click; a point via hit test + `AXPress`; last resort a mouse event posted to the app's pid with the window-under-pointer fields (91/92) and `CGEventSetWindowLocation` | real click, cursor restored |
| type | `AXValue` / `AXSelectedText`, checked by reading the value back; else unicode key events to the pid | real keys |
| press | a menu item with that shortcut (`AXMenuItemCmdChar`/`Modifiers`) is pressed; cmd+w → close button; Enter/Escape → the sheet's default/cancel button, or `AXCancel` on an open menu; else key events to the pid | real keys |
| scroll | the scroll bar's `AXValue`, `AXScrollToVisible` for `--until` and element targets; else wheel events to the pid | real wheel |
| open | `open -g` (never activates) | `open` |
| focus | pins the window for reads and actions, nothing moves | raises it |

Every action ends with `settle()`: re-read until the window changed and stayed the same for two reads, or a
timeout passes (1.2 s, 0.6 s inside a foreground batch). If a step only used pid-posted events and nothing changed,
it fails with `needs foreground` (key presses get a hint rather than an error, since a key may legitimately do
nothing). `find=`/`text=` targets that aren't there yet are waited for (up to 2.5 s), because a sheet or pane may
still be on its way.

What we measured on macOS 26: keys posted to a pid reach Calculator, Finder's inline rename and TextEdit. Mouse
events posted to a pid, with or without the window fields, were ignored by Finder and Calculator, so clicks rely on
accessibility. Menu items that depend on the key window (Finder's New Folder, TextEdit's Save) are disabled while
their app is inactive, and the out-of-process save panel only enables Save after real typing. Those are the steps
that need `--foreground`.

**Foreground** (`input.Foreground`) first waits for a short pause in the user's typing. It then installs a session
event tap that holds back keystrokes from the keyboard itself (source pid 0; synthetic events from any process
pass), activates the app, makes the target window key, runs the step (or the whole batch, as one trip), restores
the previously front app and the cursor, removes the tap (invalidated, so no dead tap can stall input), and replays
the held keystrokes into the user's app.

## Pictures (capture.py)

`SCScreenshotManager` with `SCContentFilter(desktopIndependentWindow:)` captures one window even when it is
covered, without its shadow. Pictures are JPEG files (`$TMPDIR/provenance-cua-shots/shotN.jpg`) with a `Shot`
record that maps their pixels back to screen points, so `@x,y` / `shot#N@x,y` work as targets. `--marks` (and
every vision crop) draws the interactive refs as boxes. `find --ocr` runs `VNRecognizeTextRequest` on the window
picture and prints only matching lines, each with a screen point (`xy=X,Y`).

## MCP (mcp.py)

Newline-delimited JSON-RPC 2.0 without an SDK. There are two tools, `desktop` (one command line) and
`desktop_batch` (steps + `foreground`), and their schema is about 2 KB. `screenshot` and `view` replies also carry
the JPEG as image content.

## Replay (engine.py)

`batch … --save name` records the steps with refs rewritten to `text=<label>`, plus the app and the foreground
flag, in `~/.provenance-cua/replays.json`. `replay name` re-targets the app and runs the batch again.
