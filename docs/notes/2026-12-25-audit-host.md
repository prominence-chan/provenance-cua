# Audit: process side (cli, daemon, host, mcp, input, capture files, args, help, bin, replay)

Code at 916b3d5. **R** = reproduced here (HOME under /tmp/pcua-au*). **S** = reproduced with stubbed app reads or a
fake daemon. **T** = traced in the source only (every foreground / event tap item; none of that was run).
Paths are under `src/provenance_cua/`. MCP facts are from modelcontextprotocol.io, current revision 2026-07-28.

## Critical

### 1. An exception while going to the foreground leaves the user's keyboard dead (T)
`input.py:241-278`, `engine.py:1119-1130`
- Scenario: `Foreground.__enter__` starts the tap (245), then calls `_activate` (254). That can run `open -b` with
  `timeout=5` (152) and raise `TimeoutExpired`. Python does not call `__exit__` when `__enter__` raises, and the batch
  calls `hold.__enter__()` before its `try`. `Engine.run` turns the error into text, so the process and the tap thread
  live on. `_cb` then swallows every hardware key, in every app, until the process exits. The keys (passwords too)
  pile up in `held`.
- Second path: in `__exit__`, `_activate(self.prev)` (271) runs before `guard.stop()` (275). If it raises, same result.
- Fix: wrap the body of `__enter__` after `guard.start()` in `try/except BaseException: self.__exit__(); raise`. In
  `__exit__`, put `guard.stop()` and the replay in a `finally`. Make `_activate` catch `TimeoutExpired` and return False.
  Test with a fake guard and an `_activate` that raises.

### 2. If the app does not come forward, real keys and clicks go to the user's app (T)
`input.py:254`; users at `engine.py:411, 420, 719, 1042, 1120`
- Evidence: `self.ok` is set and never read anywhere (grep finds only the two assignments).
- Scenario: `_activate` returns False (activation refused, no bundle id, app quit). `type e5 "x" --foreground` still
  posts real cmd+a and then the text, into whatever is in front. That replaces the user's document.
- Fix: in `__enter__`, when `not self.ok`, clean up as in 1 and raise "could not bring <app> forward; nothing was typed".
  Also check that the target is still in front before each step of a foreground batch.

### 3. Nothing limits how long the keyboard is held (T)
`engine.py:1082-1102, 1119`, `input.py:161`
- Scenario: `batch --foreground "click e1" "wait 60000"` holds all typing for 60 s, per wait step.
  `wait text=x --timeout 3600` holds it for an hour. The user cannot type Escape or ctrl+c to get out, and `stop` waits
  for the command to end (item 9). Only `_done` shortens its timeouts while holding; `cmd_wait` does not.
- Fix: a limit inside KeyGuard (say 10 s): then disable the tap and fail the batch. Refuse or cap `wait` while
  `_holding`. Let a hardware Escape end the hold.

## High

### 4. Running a command inside an untrusted folder runs that folder's Python files (R)
`cli.py:34-37`, `bin/provenance-cua:4`
- Scenario: an agent runs `provenance-cua status` in a cloned repo that has a `Quartz.py`, `queue.py` or `AppKit.py`.
  The daemon is started with `python -m` in the caller's cwd, so cwd is first on `sys.path`. That code then runs with
  the terminal's Accessibility and Screen Recording rights.
- Evidence: planted `Quartz.py`, `queue.py` and `AppKit.py` each ran, started through the installed-style entry point
  (not only `bin/`). A second hole: with PYTHONPATH empty, the value built here ends in `:`, which also means cwd.
- Fix: start the daemon with `cwd="/"` and join PYTHONPATH without an empty part. In `bin/`, avoid `-m` from cwd (3.11+:
  `PYTHONSAFEPATH=1`; for 3.10 use a small script file as the entry). Do this together with 20.

### 5. Text in a window can make the MCP server read a local file and send it to the model (S)
`mcp.py:32-41`
- Scenario: `_content` searches the whole reply for `shot#\d+: (\S+\.jpg)` and opens the match. A page or document
  that shows `shot#1: /Users/…/x.jpg` gets that file attached on any `text`, `find` or `snapshot`. Limits: the path must
  end in .jpg and have no spaces. A FIFO with that name would hang the request.
- Evidence: a reply of `e4 text "shot#1: /tmp/…/private.jpg"` came back with the file as image content.
- Fix: never take a path from text. Let the engine hand over the Shot made by this `screenshot`/`view` command.

### 6. PROVENANCE_CUA_DENY_APPS is easy to miss (R)
`engine.py:123-131` (`_pid`), `453-462` (`focus w<id>`), `580-593` (`open`), `apps.py:141`
- Scenario: only `_target_app` checks the list. A plain `snapshot` with no target reads the front app, even a denied
  password manager. `open <denied>` and `focus w<id>` get in too.
- Evidence: with the front app denied, `snapshot` returned rc 0 and 3789 bytes; the same app by name was refused.
  `open` and `focus w<id>` were checked in the source, not run.
- Fix: check once in `read()`, on the pid about to be read (every command goes through it), and in `open` before launch.

### 7. Settings only count for whoever started the daemon (R)
`daemon.py:11`, `apps.py:43`, `engine.py:84, 774`, `input.py:244`
- Scenario: a daemon is already up. A caller sets `PROVENANCE_CUA_DENY_APPS=Finder` and Finder is still read (R: 793
  bytes, no refusal; refused after `stop`). The reverse is worse: one caller with `PROVENANCE_CUA_ALLOW_SYSTEM_KEYS=1`
  allows log-out keys for every agent until the daemon exits. The refusal text tells you to set a variable that then
  does nothing. Same for VISION, NO_KEYGUARD and TMPDIR.
- Fix: the client sends its `PROVENANCE_CUA_*` values with each request and the engine reads them from there. For the
  deny list use the union of daemon and caller.

### 8. Log-out and empty-Trash keys pass under another spelling (R, parser only; no key was sent)
`keys.py:25-29, 75-80`
- Evidence: `refused()` stops `cmd+shift+backspace` but returns None for `cmd+shift+delete`, `alt+cmd+shift+delete`
  (same key code 51) and `fn+cmd+shift+q`. `menu "… > Empty Trash…"` and `menu "Apple > Log Out…"` have no check at all.
- Fix: compare key codes, not names, and drop `fn` first. Either check the menu path too, or say in the README that menus
  are not covered (it now says only "shortcuts").

### 9. `stop` says "stopped" while the command keeps going (R)
`daemon.py:40-48`, `host.py:27-33`, `cli.py:65-72`
- Scenario: a user stops a runaway batch. The reply is "stopped", but the loop checks `stopping` only between commands,
  so all remaining steps still run.
- Evidence: after "stopped" the old pid was alive and its `wait 6000` finished with rc 0. Also, when `stop` itself times
  out or gets no reply, the client prints "not running" (S).
- Fix: check `host.stopping` between batch steps and inside `wait`/`settle`/`_scroll_until`. Reply only once the loop has
  ended. On a timeout, say "still busy" with a non-zero code.

### 10. Several daemons at once; an old one deletes the new one's socket (R)
`daemon.py:18-24, 43-46, 65-70`
- Evidence: 8 calls at the same moment left 8 daemons running; `stop` ended one, 7 stayed (up to 30 min each). They
  unlink each other's sockets, so sessions and refs vanish between calls. Also: `stop` during a slow command, then a
  new call → new daemon. When the old one finished, its `finally` deleted the new daemon's socket and left it unreachable.
- Fix: take `fcntl.flock` on `HOME/daemon.lock` before anything else and hold it for life; if it is taken, exit 0. Then
  only the owner ever touches the socket. Remove the unlink in the `stop` handler, or do it only as the lock holder.

### 11. A command can run twice; long commands crash the client (S)
`cli.py:26-28, 73-77`
- Scenario: the daemon takes `click e5`, then dies or is stopped before it answers. `_send` raises
  `ConnectionRefusedError` for the empty reply, so `run` starts a new daemon and sends the click again. For `type --append`,
  Send or Pay that is a double action.
- Evidence: a fake daemon that closed after reading got `click e5` twice. With no reply inside the socket timeout (120 s
  in real use; `wait … --timeout 300` is enough) the client dies with a `TimeoutError` traceback while the
  command keeps running. A connection reset is not caught either (T).
- Fix: retry only when `connect()` fails. After the request is sent, report "the daemon stopped during this command; it
  may have run, take a snapshot". No fixed read timeout, or catch it and say the command is still running.

### 12. Failed batches report success (R)
`engine.py:1138-1172, 1136`, `mcp.py:67`
- Evidence: `batch bogus` prints `1. error: unknown command` with exit code 0; over MCP `isError` is false. Scripts and
  agents that check the code go on. A failed `replay` does the same.
- Related (S): `_batch_steps` catches only Fail/ArgError/KeyError_. Any other error (e.g. `--max abc`) throws away the
  list of steps already done, so the agent cannot know that step 1 clicked.
- Fix: let the batch carry a failed flag and return code 1 with the same text. Catch `Exception` per step as well.

### 13. Two sessions write the same shot1.jpg (S)
`capture.py:134-136`, `engine.py:340`
- Scenario: N counts per session but the file name is only `shot{N}.jpg` in one shared folder. Agent A opens its shot#1
  and sees agent B's window, then clicks `@x,y` from the wrong picture. Daemon and MCP server collide as well.
- Evidence: a second `make(1, …)` returned the same path and replaced the pixels.
- Fix: a folder per process and session (`…/shots/<pid>-<session>/`), or a random part in the name.

### 14. Text that starts with `--` is taken as a flag (R, parser)
`args.py:21-44`
- Evidence: `type e5 "--help"` parses to positionals `['e5']`, so it types "e5" into the focused field and replaces its
  content. `type e5 "--foreground"` switches on real input. `--foreground=false` is the string "false", so it is ON.
  Typos (`--doubel`) are ignored. A batch step that begins with a flag is dropped without a word and the batch
  reports success (S).
- Why it matters for safety: agents type text copied from windows, so that text can pick flags.
- Fix: support `--`; unknown flags are an error (a list per command, or one global list); reject `=value` on on/off
  flags. For `type`, treat everything after the target that is not a known flag as text.

### 15. Saved batches: passwords in clear text, wrong elements, lost files (S)
`engine.py:1138-1206`
- Secrets: `batch --save t "type e5 hunter2"` writes the text to `replays.json` as is, also for password fields. The file
  is 0644. When the MCP server creates HOME (no daemon ever ran), `_save_replay` uses makedirs without a mode, so
  the folder is 0755. Home folders are 0750 with group staff on this Mac, so other local users can read it.
- Wrong element: `_recordable` runs after the step (1168). If the click closed the dialog, the element is gone and
  the raw `e12` is saved. In a later session `e12` is some other element, and replay clicks it. The reply still says saved.
- Typed text: any argument that looks like a ref is rewritten, so `type e5 e12` saves e12's label as the text (T).
- Lost file: the file is written in place. After a cut-off write, `_load_replays` returns {} and the next save wipes all
  tasks (reproduced).
- Fix: record before running the step and only rewrite the target; refuse `--save` when a ref has no label or a step types
  into a password field. Write with 0600 to a temp file and `os.replace`; on bad JSON raise instead of returning {}.
  Create HOME with 0700 in one shared helper that also fixes an existing folder.

### 16. MCP: parallel subagents share one target and one set of refs (T)
`mcp.py:66`, `cli.py:50`
- Scenario: every call uses session "mcp". One stdio server serves several subagents, so B's `open Notes` moves A's target
  and A's next `press`/`type` without a ref lands in Notes. `--session x` in a command is parsed and ignored. In the CLI,
  `--session=foo` is ignored too: it used "default" (R: the session count stayed at 1).
- The current spec says a server must not treat the process as the conversation, and state must use an explicit id.
- Fix: handle `--session` (both forms) in `Engine.run` or shared code, and add an optional `session` tool argument.

## Medium

### 17. MCP does not speak the current revision, and claims any version (R)
`mcp.py:14, 44-70`
- `initialize` with `1999-01-01` is answered with `1999-01-01`. It should answer with a version it supports.
- 2026-07-28 dropped `initialize` and `ping`. Servers MUST implement `server/discover`; ours returns -32601. Clients that
  speak both eras fall back to `initialize`; clients that speak only the new one fail.
- New-era results need `resultType: "complete"`; `tools/list` and `server/discover` need `ttlMs` and `cacheScope`; an unknown
  version in `_meta` needs error -32022 with `data.supported`.
- An unknown tool gives -32601; use -32602. An id-less `tools/call` for an unknown tool gets a reply with `id: null`;
  notifications must never be answered.
- No tool annotations. Suggested: `destructiveHint: true`, `openWorldHint: true`, `readOnlyHint: false`, plus a `title`.
- Fix: a dual-era server: keep `initialize` with a fixed list of versions, add `server/discover` and the `_meta` check.

### 18. MCP input that breaks or hangs the server (R)
`mcp.py:57, 61, 83-104`
- One invalid UTF-8 byte kills the reader thread. The process lives on, answers nothing, and ignores EOF (had to be
  killed). Fix: read `sys.stdin.buffer` and treat a decode error as a parse error; stop the host in a `finally`.
- EOF right after a request: no reply at all, exit 0 (`echo … | provenance-cua mcp` prints nothing). Fix: on EOF, finish
  requests already read, then stop.
- A line that is an array or number raises in the thread and gets no answer; should be -32600.
- `{"command": null}`: on Python 3.10/3.11 `shlex.split(None)` reads from stdin, i.e. it eats the next protocol lines
  (shown with 3.11 and shlex alone; we support >=3.10). `command: 5` gives an internal error.
- `steps: "abc"` is run as the steps a, b, c. Fix for both: check types and return `isError` with a clear text.

### 19. One slow command blocks everyone, and cancelling does nothing (R)
`host.py:33-47`, `daemon.py:27-52`, `mcp.py:68`
- Evidence: `status` in session b took 8.2 s behind two `wait 4000` steps in session a. `--repeat` and `--timeout`
  have no upper limit.
- `notifications/cancelled` is ignored and its reply is still sent (T; the spec: SHOULD stop, MUST NOT send more on
  stdio). A queued click still happens after the user pressed Esc. Same after ctrl+c in the CLI.
- Fix: a cancel flag per request; skip cancelled ones in the queue and check it where 9 checks `stopping`. For fairness,
  let `wait` give the queue a turn while it sleeps (save and restore `Engine.s/fg/vision/_last_read` around it), or
  cap waits. Answer `status` outside the queue.

### 20. Relative paths open from the daemon's folder (R for the cwd, T for the result)
`cli.py:34`, `engine.py:584-590`
- Scenario: `cd ~/b && provenance-cua open notes.txt` looks in the folder where the first call was made: not found, or
  another file with the same name. `lsof` showed the daemon keeping the first caller's cwd.
- Fix: the client makes the `open` argument absolute when that path exists in its own cwd (also for batch steps), or
  sends `cwd` with the request.

### 21. After an upgrade the old daemon keeps answering (R)
`cli.py:48-78`, `daemon.py:49-52`
- Evidence: a client with version 9.9.9 got replies from the 0.1.0 daemon. Each call resets the 30 min timer, so under
  steady use it never ends.
- Fix: send `__version__` with each request. On a mismatch the daemon answers `restart` without running anything and exits;
  the client starts a new one. Safe only together with 10 and 11.

### 22. Held keystrokes can come back in the wrong order or the wrong app (T)
`input.py:209-228, 268-278`
- Order: the tap is removed (275), then 50 ms pass, then events are replayed 4 ms apart. A key the user presses in that
  time goes straight through, ahead of older ones. Fix: replay while the tap still holds new hardware keys (ours pass,
  they have a source pid), loop until `held` is empty, then stop the tap.
- App: `replay()` types into whatever is in front. If the return trip failed or the user's app quit, private typing
  goes into the agent's app. Fix: replay only if `frontmost()` is `prev`; else drop the keys and say so.
- Kill: SIGTERM to the MCP server (normal client shutdown) ends Python at once. The tap goes with the process, but held
  keys are lost and focus and cursor are not restored. Fix: a SIGTERM handler that calls `host.stop()`.
- `start()` returns False when no tap could be made; nobody checks it, though the README promises the hold. If creation
  takes over 1 s, `stop()` sees no tap and the thread later leaves an enabled pass-through tap behind. Fix: check
  `stopping` after creating it.

### 23. Permission checks depend on the first caller, and `status` names the wrong app (R / T)
`engine.py:92-94, 1242-1257`
- Evidence: the second `status` says `permissions belong to: /sbin/launchd`, because the client that started the
  daemon has exited. This is the line users need to fix permissions.
- Scenario (T): the first call comes from an app without Accessibility; callers from permitted apps then also get code 3.
- Fix: work it out once at daemon start, while the parent is alive, and keep it. In the missing-permission text add "then
  run `provenance-cua stop`".

## Low

24. `capture.py:10, 134`: without TMPDIR (cron, `env -i`) pictures go to `/tmp/provenance-cua-shots`, 0755/0644 (S: modes).
    Other users can read them, or plant a symlink at `shot1.jpg` first. Nothing deletes them. Fix: `HOME/shots`, 0700,
    remove on exit and files older than a day at start.
25. `daemon.py:23`, `cli.py:17`: a HOME that makes the socket path over ~104 bytes gives a raw `AF_UNIX path too long`
    traceback (R). Fix: a one-line error.
26. `cli.py:45`: the error always names `~/.provenance-cua/daemon.log`, also with another HOME (R). Print the real path
    and the last log line. It also waits the full 5 s when the daemon died at once; check `Popen.poll()`.
27. `daemon.py:29-39`: no size limit and quadratic buffering: 5 MB took 0.13 s, 20 MB 3.8 s (R). `[]` or bad JSON closes
    without a reply, which the client reads as "died" and sends again (item 11). Fix: collect chunks in a list, cap at a
    few MB, always answer with an error line.
28. Trust model (T): the socket is 0600 and its folder 0700, so other users are kept out (when the folder was made by the
    daemon, see 15). Any process of the same user can use the daemon's Accessibility right without having its own.
    That comes with the design; say it in the docs.
29. Exit codes 0/1/2/3 are not documented; `find` with no match exits 0 (T).

## Checked, no problem found
- Stale socket after a kill: the next call recovers (R).
- Request order over MCP despite one thread per message: 3000 in a row stayed in order with a fake host (S).
- Stdout: children run with captured output; only JSON lines were seen in all probes (R).
- `_q` quoting of labels in replays: a hostile label cannot add flags or steps (T).
- daemon.log holds only tracebacks, no window text seen (R).

## Suggested order
1, 2, 3 and 22 together (input.py). 10, 11, 9, 21 together (one lock and one request format, which also carries 7, 20 and
the version). Then 4, 5, 6, 8, 12, 14, 13, 15. MCP: 18, 16, 17, 19.

## Not tested
Foreground and event tap code (by rule), real captures, a real second user account, a real MCP client.
