# Audit: engine, tree, refs, render, ax, apps, keys, capture, args (at 916b3d5)

How checked. REPRO = I ran the real code against a fake accessibility layer (fake elements, real event posting blocked) and saw the
result quoted. TRACE = read line by line, not run. Nothing here was tried on a live app. The fake world is in the appendix, usable for tests.
Line numbers are from commit 916b3d5. `engine.py` unless a file is named.

## Critical

**C1. When the target app quits, the session silently moves to the user's front app.** :123-131 (`_pid`), :133
- Scenario: `press cmd+q` on the target, then `type "hello"`. The quit reply prints the user's own front window; the text lands in it.
- REPRO: `pressed cmd+q (menu Work > Quit)` was followed by a full view of the front app "UserChat", then
  `typed "hello" into the focused element`, and the user's draft became "hello". Same path for a session with no target yet.
- Fix: if `s.pid` was set and is gone, raise `Fail("<app> has quit (open or focus an app)")`. With no target, let only `snapshot` and
  `find` fall back to the front app; acting commands fail.

**C2. Refs move to a different element.** refs.py:7-23, :54-71
- Scenario A (new objects each read: SwiftUI, reloaded lists): every "Delete" button that is alone in its cell has the same path signature,
  because rows and cells have no label when `assign` runs. Scenario B: the element is still alive, but a twin now sits before it.
- REPRO A: rows a,b,c had Delete = e7,e12,e17. Same list, fresh objects: a=e17, b=e20, c=e23. `click e17` now deletes a, not c.
- REPRO A2: insert x on top, fresh objects: row refs a,b,c = e3,e8,e13 become x,a,b. Refs follow the position, not the row.
- REPRO B: the live Delete was e2. A new Delete was inserted before it. The new one took e2 and the old one became e3.
- Fix: two passes. First match by identity for all nodes, then by signature for the rest, never giving away a ref whose element is
  in this read. Put the nearest row's text in the signature (for the row and what is in it). If two nodes in one read share a signature,
  or the old read had several, give a new ref: "gone" is safe, a wrong element is not. Add the window to the signature (chain stops at
  3 ancestors, so the same button in two windows of one app can share a ref; TRACE).

**C3. The user's keyboard can stay blocked.** input.py:241-266, :268-277; engine.py:1119-1122
- Scenario: `KeyGuard.start()` runs first in `__enter__`. If anything after it raises (`open -b` in `_activate` has a 5 s timeout), Python
  never calls `__exit__`. The tap keeps swallowing every hardware key until the daemon exits. In `__exit__`, a raise in
  `_activate(prev)` also skips `guard.stop()`.
- REPRO (real `Foreground`, fake guard, `_activate` raising TimeoutExpired): guard still on after the exception.
- Fix: try/except in `__enter__` that stops the guard, replays and re-raises; `try/finally` around `guard.stop()` in `__exit__`; a hard
  time limit inside the guard (for example 15 s). `wait` inside a foreground batch (:1088) can also hold the keyboard for 60 s: cap it.

**C4. Foreground input is sent even when the app did not come forward.** input.py:254 sets `ok`; nothing reads it (grep)
- Scenario: activation is refused, so real HID clicks and keys go to the user's app.
- REPRO: with `_activate` returning False the `with` body still ran, `ok = False`.
- Fix: in `__enter__`, if not ok, clean up and raise. Engine turns it into `Fail("could not bring <app> forward")`.

**C5. `type` overwrites the wrong field and reports success.** :713-734, :708
- a) Target can't take focus. :717 ignores the result of setting AXFocused, then cmd+a and the text go to whatever has focus.
  REPRO: `type e2 oops` (e2 a button) → `typed "oops" into e2 button "Label"`, and field "Other" lost "precious".
- b) Point target. A field found by `@x,y`/`xy=` is never focused (:716 checks `n`, not `el`); same with `--foreground` (:720).
  REPRO: `type xy=5,5 oops2` replaced the text of another field, and the reply said nothing changed.
- c) Pinned window is not the app's key window (after `focus App "Doc2"`). No-target `type`, all keys and menu shortcuts use the app's
  focus. REPRO: with Doc2 pinned, `type overwrite` replaced Doc1's body and said `no change`; `press cmd+w` pressed File > Close, which
  acts on the key window (Doc1).
- Fix: before keys, set focus and check `AXFocusedUIElement` is the target (or inside it), else Fail. For c), if the pinned window is
  not `AXFocusedWindow`, set AXMain/AXFocused on it, check, else Fail. For cmd+w, press the pinned window's close button first.

**C6. `find=` acts on a weak single match.** render.py:408-416, engine.py:270-277
- REPRO: buttons Save, Cancel, Delete. `click "find=don't save"` → `clicked e2 button "Save"` (score 1.4, the only hit).
  `best("delete account")` picks "Create account".
- It also defeats the wait for a late sheet: a weak match in the old window is taken at once.
- Fix: for acting, every query word must match (label, value or role word). Otherwise show candidates and don't act.

## High

**H1. Refused keys are easy to get past.** keys.py:75-80, :49-51; engine.py:863
- REPRO: `cmd+shift+delete` is not refused ("backspace" is, "delete" is its alias) and pressed Finder > Empty Trash. `fn+ctrl+cmd+q` is
  not refused and pressed Apple > Lock Screen, since `menu_match` drops `fn`. `menu "Apple > Lock Screen"` is not checked at all.
- Also: `cmd+Q` (capital, as macOS writes it) means cmd+shift+q and is refused as "logs out"; `cmd+S` means Save As.
- Fix: compare key codes, ignore `fn`, also match when extra modifiers are added. Refuse the same menu items by shortcut in `cmd_menu`
  and `_press_background`. With cmd/ctrl/alt present, a capital letter should not add shift.

**H2. The deny list covers only app names given to `_target_app`.** :123-131, :453-462, :580-593
- REPRO with DENY=Secrets: `snapshot Secrets` is refused, but `snapshot` (front app), `focus w77` and `open Secrets` print its window.
- TRACE: both this list and `ALLOW_SYSTEM_KEYS` are read from the daemon's environment. Setting them later in a shell does nothing.
- Fix: one check in `read()` (every path goes through it) and in `cmd_open` before launching. Document or forward the environment.

**H3. A failed batch exits 0.** :1106-1136, :98-99
- REPRO: `batch "click e99"` → `1. error: e99 is gone…`, exit code 0; over MCP `isError` is false (mcp.py uses the code).
- Fix: have `_batch_steps` return ok/failed and return code 1.

**H4. A bad later step hides the steps that already ran.** :1140-1161
- REPRO: `batch "click find=Go" "type 'abc"` → only `error: can't parse step…`. Go was clicked and the reply doesn't say so. Same for
  `snapshot --max abc` or any unexpected exception.
- Fix: parse all steps before running any; catch `Exception` per step.

**H5. `--app` inside a batch step is ignored.** :1141-1148 (only `run()` reads it)
- REPRO: target A, `batch "click --app B text=b"` pressed A's "b". Step-level `--vision off` is ignored too.
- Fix: share one step runner between `run` and `_batch_steps`.

**H6. In a batch, ignored clicks count as success.** :360, :1152, :1166
- `s.used` is not reset per step, so one accessibility step turns off the "needs foreground" check for all later ones. And with
  `seen=None` the reply is a view, so "(no change)" is never printed.
- REPRO: `batch "click find=pic"` fails correctly; `batch "click find=Go" "click find=pic"` prints `2. clicked e3 image "pic"`.
- Fix: `s.used = set()` per step; have `_done` report `changed` from `settle()` instead of searching the text.

**H7. Text starting with `--` is dropped, and the target is typed instead.** args.py:28-38, engine.py:697-702
- REPRO: `type e3 --dry-run` → `typed "e3" into the focused element`; field Notes lost "keep me".
- Unknown flags are accepted silently (`--dubble`), and `--foreground=false` counts as on.
- Fix: reject unknown flags, make `--` end the flags, and refuse a lone `type` argument that looks like a target.

**H8. A ref from another app or window is still acted on.** :263-268 (`pid` is read and not used)
- REPRO: snapshot A, `focus B`, `click e2` pressed "Delete" in A and replied `no change` (B was watched).
- Also REPRO: this path returns a node with no `parent`, so on a row, a text, or `scroll eN` it fails with
  `AttributeError: 'Node' object has no attribute 'parent'`.
- Fix: Fail if the pid or the element's AXWindow is not the target's. Set `parent = None`, `depth = 0` in `Node.__init__` (tree.py:45).

**H9. Picture points have no owner.** capture.py:79-87, engine.py:288-291, :644-653
- REPRO: picture of A, `focus B`, `click shot#1@10,10` pressed "Erase" in B.
- TRACE: a window that moved since the picture is clicked at the old place; a click on a covered window hits whichever of the app's
  windows is on top there. Points outside the picture are accepted (REPRO: 5000,5000 on a 200 px picture → 2500,2500).
- Fix: store pid, window and frame in `Shot`; Fail if the target differs, shift by the window's move, check bounds, and compare the hit
  element's AXWindow with the target window.

**H10. Long text is cut before it is read or compared.** tree.py:108, render.py:33-41, engine.py:532, :227
- REPRO: a static text with "TOTAL 99" after 200 characters: `text --grep TOTAL` → `no line matches`. Labels stop at 120 characters.
- REPRO: `type e2 " THE END" --append` in a long, focused textarea → `no change`, though the field holds it.
- REPRO: typing in a terminal-like textarea whose value can't be set: the text arrived, and the reply was `needs foreground … (nothing
  changed)`. The agent would retry and run the command twice.
- Fix: keep the full text on the node; compare full values in `settle`; show the part that changed (the tail) in the `~` line.

**H11. Values of static texts and buttons are thrown away.** tree.py:99-120
- REPRO: `AXStaticText` with description "Balance" and value "$42.10" → label "Balance", value None. The number is never shown and its
  changes read as `no change`. Same for AXButton, AXImage, AXLink, AXGroup.
- Fix: for these roles, if the value is a string and differs from the label, keep it as the value.

**H12. File names can be missing from rows.** render.py:124-137, :171-174
- REPRO: a row with an unlabelled name field (value "report.pdf") and a text "2 KB" → `e3 row "2 KB"`. The field is not listed either.
- Fix: at :127 and :131 accept a field that has a value but no label.

**H13. Typed keys are checked before the app has handled them.** :731-734
- REPRO: text arriving 50 ms later → `needs foreground … nothing changed`, though it landed. Fields that reformat the text, and secure
  fields reached by keys, fail the same way (TRACE).
- Fix: poll for up to about 0.5 s; if the value changed but isn't the text, say so instead of "nothing changed".

**H14. A press that opens a modal can be pressed twice.** ax.py:93-94, engine.py:379-384, :682-691, :921
- Apple's AXUIElement.h: PerformAction may return kAXErrorCannotComplete when the app does modal work, and "this does not necessarily
  mean that the function has failed". The code treats it as failed and sends a mouse click too.
- REPRO (press runs, returns failure): log shows `AXPress`, then `click`. In `select` it leads to AXShowMenu or "could not open".
- Fix: treat -25204 from `perform` as "sent", go on to `settle`, and never fall through to a second way of clicking.

**H15. `--foreground` clicks elements that are scrolled out.** :654-656, :374-377
- REPRO: `click find=Far --foreground` posted a real click at (35, 2010), outside the window. That can hit another app or the Dock.
- Fix: if hidden, do AXScrollToVisible and re-read; Fail if the point is still outside the window. Take the point after the app is in front.

**H16. Saved batches record the wrong thing.** :1168, :1174-1188, :1204
- REPRO: clicks on the second "Delete", a row, and a "Play" button that turns into "Pause", then a password, were saved as
  `["click","text=Delete"] ["click","e5"] ["click","text=Pause"] ["type","text=Password","hunter2"]`.
  Replay hits the first Delete, whatever e5 is then, and a missing Pause. The password is in plain text in a 0644 file.
- Fix: record before the step runs, use row text for rows, refuse `--save` when a label is not unique or missing, don't save password
  steps, write the file 0600. Only rewrite the target argument, not text that looks like a ref.

**H17. Two windows with the same frame are mixed up.** apps.py:67-74, :115, :132-138
- REPRO: Bank (w10) and Notes (w11), same frame: `ax_window_for_wid(1, 11)` returns Bank. Pictures and `windows` titles use the same
  match. If nothing matches, `focus w<id>` silently uses the app's focused window (TRACE, :462).
- Fix: match on title as well, then pair by order; or use `_AXUIElementGetWindow`. Fail when no window is found.

**H18. Pictures overwrite each other between sessions.** capture.py:10, :135; engine.py:340
- REPRO: two shots numbered 1 have the same path, and the first file's content changed. Every session, and the MCP server next to the
  daemon, starts at shot1.jpg, so `view shot#1` can show another session's app.
- Fix: put pid and session in the file name; delete old files.

**H19. `--append` can replace the whole field.** :747-750
- REPRO (in-process NSTextField, never shown): setting accessibility focus selected all of "hello"; setting the selected text to
  " world" left " world". Not checked across processes.
- Fix: after focusing, set AXSelectedTextRange to the end (or restore the old caret), then insert.

**H20. `press … --repeat N` presses a menu shortcut once.** :784-788
- REPRO: `press cmd+z --repeat 5` → `pressed cmd+z x5 (menu Edit > Undo)`, one AXPress.
- Fix: repeat the menu press, or report the real count.

## Medium

- **M1. `menu` presses a prefix match and names the wrong item.** :880-881, :904. REPRO: `menu "File > Close"` pressed "Close All" and
  said `pressed menu File > Close`. Fix: accept a prefix only if exactly one item matches; print the real title.
- **M2. `check`, `uncheck` and `select` don't check the result.** :969-983, :917-947. REPRO: `uncheck` on a radio → `unchecked`;
  `check "Erase disk"` presses the button; `select Size 1` picks "10", says `selected "1"`, press result ignored. Fix: limit roles,
  re-read the value, print the option picked.
- **M3. `scroll eN --until` leaves the chosen area.** :1079. REPRO: 1 scroll in the target, 19 in the largest area. No stop at the end
  either. Fix: pass `n` again; stop when the bar no longer moves.
- **M4. `scroll left|right` with no horizontal bar scrolls down.** :1040. REPRO: wheel -8 lines. Fix: use the second wheel axis.
- **M5. A cut-off read is silent.** tree.py:151, :170; `Read.truncated` is never used (grep). Past 3 s, 5000 nodes or 150 hidden
  elements, `find` says "nothing matches". Hidden rows past 150 still cost one call each, so controls after a long list can be lost
  (TRACE). Fix: one line "(window only partly read)"; stop reading a list's children once the hidden allowance is used up.
- **M6. A hung app reads as "no window".** REPRO: failing reads → `Hung: no window (open one…)`. Fix: say "not responding".
- **M7. The 1.5 s timeout is not global.** ax.py:17-31. The header says a timeout set on an element applies "only for that object". The
  global one is set only when `system_wide()` first runs, so a session that starts with `open X` uses the longer system default. Fix: call
  `system_wide()` in `Engine.__init__`.
- **M8. `wait` blocks every session.** :1088, :1102, host.py loop. One thread, sleeps up to 60 s (more with `--timeout`; the CLI gives up at
  120 s). TRACE. Fix: requeue waiting commands, or cap and document.
- **M9. Swapped refs are hidden.** render.py:441-453. REPRO: e1 replaced by an identical e9 → `[]`, "no change", while the agent holds a
  dead e1. Fix: keep the old ref for the new element in that case.
- **M10. App names match by any prefix.** apps.py:29. REPRO: `Cal` → Calendar with Calculator also running. Fix: Fail if several match.
- **M11. Relative paths use the daemon's folder.** cli.py `_start`, apps.py:149. `open notes.txt` looks where the daemon was started; a
  folder named like an app there shadows the app. TRACE. Fix: make existing paths absolute in the client.
- **M12. Double-click on a row sends cmd+o.** :668-672. Outside Finder that is often File > Open…. TRACE. Fix: Finder only.
- **M13. Shortcuts use US key positions.** keys.py:4. REPRO with the French layout: code 0 ("a") types q, so the select-all in `type` is
  cmd+q there. Fix: look codes up in the current layout.
- **M14. A context menu over a sheet is invisible.** :160-163, :36. REPRO: view unchanged with the menu open. Fix: hang it under the sheet.
- **M15. JSON batches garble text.** :1109. REPRO: `café one` is typed as `caf\u00e9 one`. An argument with a lone quote and no space
  breaks parsing (TRACE). Fix: pass lists through as argv; `_batch_steps` already accepts them.
- **M16. Unrelated changes hide a failed click.** :227, :360. A clock or progress bar counts as "changed". TRACE. No small full fix; ignore
  progress/busy roles, and say "sent in the background" for pid-only steps.

## Low

- `type "<secret>"` with no target echoes it even if a password field has focus (:710). TRACE.
- App text can imitate our lines: label `OK" [disabled] · e9 "Delete` prints as is (render.py:36). REPRO. Escape `"`.
- MCP attaches any .jpg named by `shot#N: <path>` anywhere in a reply, so app text can pick a file (mcp.py `_content`). TRACE.
- `screenshot --region/--ref` outside the window returns the whole window without saying so (capture.py:104). REPRO.
- The menu cache (20 s) also keeps enabled flags and Show/Hide titles (:828). TRACE.
- Attributed strings print their attributes: `Hello{ NSFont = x; }` (ax.py:65). REPRO. Use `.string()`.
- `open` ignores the error from `open` for files and URLs and says "opened X, but can't tell which app took it" (:587). TRACE.

## Tokens spent for nothing

1. `focus` prints the header twice (:479): `focused A · "W"`, then `A · "W"`. REPRO.
2. The over-budget pointer can point at itself: 200 buttons → `… 144 more in e1 (snapshot --root e1)`, and following it prints the same
   3500 characters again. REPRO. Offer `--max` or an offset there; `container_of` also names the outermost container, so drilling takes
   several rounds (render.py:232, :308).
3. `(+30 texts: snapshot --text)` leads to a view with 6 texts and a second pointer to `text --grep`. REPRO. Point to `text` first.
4. `snapshot --menus` stays on for the session; nothing turns it off (:437). It also slows every read.
5. An unknown command returns the whole short help (894 characters). REPRO. Name the closest command instead.
6. The vision line comes after every no-op, even harmless ones (field already focused). Skip it when accessibility did the work.
7. No tokens, but time: small windows in a batch take a picture per step and throw it away (3 steps, 3 pictures). REPRO. H6's fix ends it.
8. `find` prints up to 8 hits even when the first is exact. Cut those far below the best score.

## Asked by the lead mid-task: the pkill warning
Searched the burn checkout, all worktrees, /tmp/pcua-burn and my scripts for pkill/killall/pgrep. No pkill or killall. The only match is a
harmless `pgrep -x <app>` in bench/run.py:41. I started no daemon and killed no process.

## Not checked
Live apps, real event delivery, the event tap itself, ScreenCaptureKit, OCR. Suggested order: C1, C3, C4, C5, C2, C6, H1-H8.

## Appendix: fake world for tests (put `src` and `tests` on sys.path first)
```python
import sys, os
sys.dont_write_bytecode = True
os.environ["PROVENANCE_CUA_HOME"]="/tmp/pcua-audit/home"
import Quartz
from provenance_cua import ax, apps, capture, engine, input as inp, keys, refs, render, tree, args
class AXUIElementFake:
    def __init__(s, role=None, title=None, acts=(), settable=(), kids=(), on=None, **a):
        s.a={"AXRole":role,"AXTitle":title,"AXPosition":(0.,0.),"AXSize":(50.,20.),"AXChildren":list(kids)}
        s.a.update(a); s.acts=list(acts); s.set=set(settable); s.on=on or {}; s.log=[]
    def __repr__(s): return f"<{s.a['AXRole']} {s.a['AXTitle']!r}>"
E_=AXUIElementFake
LOG=[]
ax.attr=lambda el,n: el.a.get(n)
ax.attrs=lambda el,ns:{n:el.a.get(n) for n in ns}
ax.actions=lambda el:el.acts
def perform(el,act):
    LOG.append((act,el))
    if act not in el.acts: return False
    if act in el.on: return el.on[act](el) is not False
    return True
ax.perform=perform
ax.settable=lambda el,n:n in el.set
def set_attr(el,n,v):
    LOG.append((f"set {n}={v!r}",el))
    if n not in el.set: return False
    el.a[n]=v; return True
ax.set_attr=set_attr
ax.same=lambda a,b:a is not None and a is b
ax.key=id
ax.trusted=lambda:True
APPS={}
class App:
    def __init__(s,pid,name,win,windows=None,menubar=None,focused=None):
        s.pid,s.name=pid,name
        s.el=E_("AXApplication",name,AXFocusedWindow=win,AXWindows=windows or [win],AXMenuBar=menubar,AXFocusedUIElement=focused)
        s.el.a["AXChildren"]=[]
        APPS[pid]=s
    def processIdentifier(s):return s.pid
    def localizedName(s):return s.name
    def bundleIdentifier(s):return "x."+s.name.lower()
    def activationPolicy(s):return 0
ax.app_element=lambda pid:APPS[pid].el
ax.element_at=lambda x,y,app=None:None
FRONT=[None]
apps.by_pid=lambda p:APPS.get(p)
apps.find_app=lambda n:next((a for a in APPS.values() if a.name.lower()==n.lower()),None)
apps.window_id=lambda p,f:1
inp.frontmost=lambda:APPS.get(FRONT[0])
def rec(k):
    def f(pid,*a,**kw): LOG.append((k,pid,a,kw))
    return f
for k in("key","text","click","scroll_wheel"): setattr(inp,k,rec(k))
class NoFG:
    def __init__(s,*a): LOG.append(("FOREGROUND",a))
    def __enter__(s): return s
    def __exit__(s,*a): return False
inp.Foreground=NoFG
def boom(*a): raise SystemExit("REAL EVENT")
Quartz.CGEventPost=boom; Quartz.CGEventPostToPid=boom
capture.permitted=lambda:False
def win(title,*kids,**a): return E_("AXWindow",title,kids=kids,AXPosition=(0.,0.),AXSize=(800.,600.),**a)
def fresh():
    APPS.clear(); LOG.clear(); FRONT[0]=None; return engine.Engine()
def btn(t,**k): return E_("AXButton",t,acts=["AXPress"],**k)
def field(t,v="",**k):
    k.setdefault("settable",{"AXValue","AXFocused"}); return E_("AXTextField",t,AXValue=v,**k)
def run(e,*argv,s="default"):
    LOG.clear(); o=e.run(list(argv),s); print("$"," ".join(argv)); print("  ->",o[1],"|",o[0].replace("\n","\n     ")); return o
def sec(t): print("\n==",t)
```
