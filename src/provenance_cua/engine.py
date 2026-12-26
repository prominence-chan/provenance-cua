"""Commands. One Engine per process (daemon or MCP server), one Session per agent session: its target app and
window, its refs, what it last saw (for diffs) and its pictures. Everything runs on the main thread."""
import json
import os
import re
import time

from . import apps, ax, capture, input as inp, keys, render, tree
from .args import ArgError, ints, parse, split_step
from .help import help_for
from .render import line, norm
from .refs import Refs

HOME = os.path.expanduser(os.environ.get("PROVENANCE_CUA_HOME", "~/.provenance-cua"))
NEEDS_FG = ("needs foreground: {app} ignored background input for this step (nothing changed). "
            "Re-run just this step with --foreground (brings the app forward briefly, then gives focus back).")


JOIN_TARGET = {"click", "check", "uncheck", "text"}


class Fail(Exception):
    """A step that didn't happen. `vision` asks for a crop to go with the message."""

    def __init__(self, msg, vision=False):
        super().__init__(msg)
        self.vision = vision


class Read:
    """One read of the target window: nodes with refs, the shown nodes and their lines."""

    def __init__(self, app, pid, win, nodes, truncated):
        self.app, self.pid, self.win, self.nodes, self.truncated = app, pid, win, nodes, truncated
        self.sheet = render.find_sheet(nodes)
        self.items = render.shown(nodes, root=self.sheet or (nodes[0] if nodes else None))
        self.lines = render.lines_by_ref(self.items)
        self.by_ref = {n.ref: n for n in nodes if n.ref}

    @property
    def context(self):
        """What the agent is looking at: a new window or a sheet coming up means a full view, not a diff."""
        w = self.nodes[0] if self.nodes else None
        return (self.pid, w.ref if w else None, self.sheet.ref if self.sheet else None)


class Session:
    def __init__(self, name):
        self.name = name
        self.refs = Refs()
        self.pid = None
        self.window = None          # pinned by focus/open, else the app's focused window
        self.seen = None            # {ref: line} the agent last saw
        self.seen_ctx = None
        self.shots = []
        self.menus = False
        self.used = set()           # input tiers used by the current command: ax, pid, fg
        self.last_used = time.time()


class Engine:
    def __init__(self):
        self.sessions = {}
        self.fg = False
        self.vision = "auto"
        self.s = None
        self._menu_cache = {}
        self._holding = False
        self._trip = None  # the last single foreground step, for what it says about held keystrokes
        self._last_read = None

    # ------------------------------------------------------------------ entry

    def run(self, argv, session="default"):
        """-> (output text, exit code)"""
        s = self.sessions.get(session) or self.sessions.setdefault(session, Session(session))
        s.last_used = time.time()
        self.s = s
        s.used = set()
        try:
            cmd, pos, fl = parse(argv)
        except ArgError as e:
            return f"error: {e}", 2
        self.fg = bool(fl.get("--foreground"))
        self.vision = str(fl.get("--vision", os.environ.get("PROVENANCE_CUA_VISION", "auto")))
        if cmd in JOIN_TARGET and len(pos) > 1 and pos[0].startswith(("find=", "text=")):
            pos = [" ".join(pos)]  # click find=all clear
        if not cmd or cmd in ("help", "-h", "--help"):
            return help_for(pos[0] if pos else ("all" if cmd == "help" and not pos else "")), 0
        fn = getattr(self, "cmd_" + cmd.replace("-", "_"), None)
        if fn is None:
            return f"error: unknown command '{cmd}'\n{help_for('')}", 2
        if cmd not in ("status", "help", "stop", "windows", "view") and not ax.trusted():
            return ("error: Accessibility permission is missing for the app that runs provenance-cua "
                    "(System Settings > Privacy & Security > Accessibility). `provenance-cua status` names it."), 3
        try:
            if fl.get("--app") and cmd not in ("open", "focus"):
                self._target_app(fl["--app"])
            out = fn(pos, fl)
            return out, 0
        except (Fail, ArgError, keys.KeyError_) as e:
            msg = f"error: {e}"
            if isinstance(e, Fail) and e.vision:
                v = self._vision("error")
                if v:
                    msg += "\n" + v
            return msg, 1
        except Exception as e:  # a bug or an app that went away mid-step
            return f"error: {type(e).__name__}: {e}", 1

    # ------------------------------------------------------------------ targets and reads

    def _target_app(self, name):
        a = apps.find_app(name)
        if a is None:
            raise Fail(f"{name} is not running (open it first: provenance-cua open {name!r})")
        if apps.denied(a):
            raise Fail(f"{apps.name_of(a)} is on PROVENANCE_CUA_DENY_APPS")
        if self.s.pid != a.processIdentifier():
            self.s.pid = a.processIdentifier()
            self.s.window = None
        return a

    def _pid(self):
        s = self.s
        if s.pid is not None and apps.by_pid(s.pid) is not None:
            return s.pid
        f = inp.frontmost()
        if f is None:
            raise Fail("no app to work in: open one first")
        s.pid, s.window = f.processIdentifier(), None
        return s.pid

    def _window(self, pid):
        s = self.s
        el = ax.app_element(pid)
        focused = ax.attr(el, "AXFocusedWindow")
        if s.window is not None and ax.attr(s.window, "AXRole") is not None:
            # A dialog window the pinned one opened takes over until it closes.
            if ax.is_element(focused) and not ax.same(focused, s.window) and \
                    ax.attr(focused, "AXSubrole") in ("AXDialog", "AXSystemDialog"):
                return focused
            return s.window
        s.window = None
        return focused if ax.is_element(focused) else apps.main_window(pid)

    def read(self, all_menus=False):
        pid = self._pid()
        app = apps.by_pid(pid)
        name = apps.name_of(app) if app else str(pid)
        win = self._window(pid)
        if win is None:
            return Read(name, pid, None, [], False)
        nodes, trunc = tree.read(win)
        # A context menu or a menu opened from the menu bar lives outside the window: add it while it is open.
        for m in self._open_menus(pid):
            if any(ax.same(m, n.el) for n in nodes if n.role == "menu"):
                continue  # already in the window (a pop-up's menu)
            more, _ = tree.read(m, max_nodes=400)
            if more:
                more[0].parent = nodes[0] if nodes else None
                if nodes:
                    nodes[0].kids.append(more[0])
                nodes.extend(more)
        if self.s.menus or all_menus:
            bar = ax.attr(ax.app_element(pid), "AXMenuBar")
            if ax.is_element(bar):
                more, _ = tree.read(bar, max_nodes=60, skip=lambda n: n.role == "menubar" and n.parent is not None)
                if more and nodes:
                    more[0].parent = nodes[0]
                    nodes[0].kids.append(more[0])
                    nodes.extend(more)
        self.s.refs.assign(nodes, pid)
        return Read(name, pid, win, nodes, trunc)

    def _open_menus(self, pid):
        out = []
        for c in ax.attr(ax.app_element(pid), "AXChildren") or []:
            if ax.is_element(c) and ax.attr(c, "AXRole") == "AXMenu":
                out.append(c)
        return out

    def view(self, r, fl=None, remember=True):
        fl = fl or {}
        root = None
        if fl.get("--root"):
            root = r.by_ref.get(fl["--root"].lstrip("@"))
            if root is None:
                raise Fail(f"{fl['--root']} is not in the window now (snapshot to see current refs)")
        text = render.view(r.nodes, r.app, interactive=bool(fl.get("--interactive")), compact=bool(fl.get("--compact")),
                           root=root, goal=fl.get("--goal"), top=int(fl.get("--top", 10)),
                           budget=int(fl.get("--max", render.BUDGET)), all_=bool(fl.get("--all")),
                           text=bool(fl.get("--text")))
        if remember:
            self.s.seen, self.s.seen_ctx = dict(r.lines), r.context
        if r.win is not None and self.vision != "off" and not fl.get("--goal") and not fl.get("--root"):
            labelled = sum(1 for n in r.items if n.label and n.interactive)
            if labelled < 3 and len(r.nodes) < 25:
                v = self._vision("little accessibility info")
                if v:
                    text += "\n" + v
        return text

    def changes(self, r, base=None, base_ctx=None):
        """What changed since the agent last looked (or since `base`)."""
        before = base if base is not None else self.s.seen
        ctx = base_ctx if base is not None else self.s.seen_ctx
        if before is None or ctx != r.context:
            return self.view(r)
        d = render.diff(before, r.lines, nodes=r.items)
        if d is None:
            return self.view(r)
        text = "\n".join(d) if d else "no change"
        if len(d) > 8:  # a big change: whichever is shorter to read, the changes or the window
            full = self.view(r, remember=False)
            if len(full) < len(text):
                text = full
        self.s.seen, self.s.seen_ctx = dict(r.lines), r.context
        return text

    def settle(self, before, timeout=1.2, quick=False):
        """Re-read until the window changed and stopped changing (or the time is up). -> (Read, changed?)"""
        t0 = time.monotonic()
        time.sleep(0.05)
        last = None
        while True:
            r = self.read()
            changed = r.lines != before.lines or r.context != before.context
            if changed and last is not None and r.lines == last.lines and r.context == last.context:
                return r, True
            if changed and quick:
                return r, True
            if time.monotonic() - t0 > timeout:
                return r, changed
            last = r
            time.sleep(0.08 if changed else 0.12)

    def resolve(self, t, r, need=True, wait=2.5):
        """A target -> (node or None, screen point or None). A find=/text= target that isn't there yet is waited
        for (a sheet or a pane may still be coming up) before giving up."""
        self._last_read = r
        if t and t.strip().startswith(("find=", "text=")) and wait:
            end = time.monotonic() + wait
            while True:
                try:
                    return self._resolve(t, r)
                except Fail as e:
                    if "ambiguous" in str(e) or time.monotonic() > end:
                        raise
                time.sleep(0.2)
                r = self.read()
                self._last_read = r
        return self._resolve(t, r)

    def _resolve(self, t, r):
        if t is None:
            return None, None
        t = t.strip()
        m = re.fullmatch(r"@?(e\d+)", t)
        if m:
            n = r.by_ref.get(m.group(1))
            if n is not None:
                return n, None
            el, pid = self.s.refs.get(m.group(1))
            if el is not None and ax.attr(el, "AXRole") is not None:
                v = ax.attrs(el, ax.LINE_ATTRS)
                n = tree.describe(el, v)
                n.ref = m.group(1)
                return n, None
            raise Fail(f"{m.group(1)} is gone from the window (snapshot or find to get current refs)", vision=True)
        if t.startswith("find="):
            q = t[5:]
            hit, cands = render.best(q, self._pool(r))
            if hit is None:
                if not cands:
                    raise Fail(f'nothing matches "{q}"', vision=True)
                raise Fail(f'"{q}" is ambiguous; pick one:\n' + "\n".join(line(n) for n, _ in cands))
            return hit, None
        if t.startswith("text="):
            q = norm(t[5:])
            for hidden in (False, True):
                for n in r.nodes:
                    if n.ref and n.hidden == hidden and (norm(n.label) == q or norm(n.value or "") == q):
                        return n, None
            for n in r.nodes:
                if n.ref and q and q in norm(n.label):
                    return n, None
            raise Fail(f'no element with the text "{t[5:]}"', vision=True)
        m = re.fullmatch(r"(?:shot#(\d+))?@(-?[\d.]+),(-?[\d.]+)", t)
        if m:
            shot = self._shot(int(m.group(1)) if m.group(1) else None)
            return None, shot.to_screen(float(m.group(2)), float(m.group(3)))
        m = re.fullmatch(r"xy=(-?[\d.]+),(-?[\d.]+)", t)
        if m:
            return None, (float(m.group(1)), float(m.group(2)))
        raise ArgError(f"not a target: {t!r} (e12, find=<words>, text=<label>, @x,y, shot#N@x,y, xy=X,Y)")

    def _pool(self, r):
        """What find= and find choose from: the elements a view lists (rows stand for their cells), scrolled-out
        ones included."""
        base = r.sheet or (r.nodes[0] if r.nodes else None)
        return [n for n in render.shown(r.nodes, all_=True, root=base) if n.label or n.value]

    def _shot(self, n=None):
        if not self.s.shots:
            raise Fail("no picture yet (screenshot first, or use a ref)")
        if n is None:
            return self.s.shots[-1]
        for sh in self.s.shots:
            if sh.n == n:
                return sh
        raise Fail(f"no shot#{n} in this session")

    def _wid(self, r):
        f = ax.frame(r.win) if r.win is not None else None
        return apps.window_id(r.pid, f), f

    # ------------------------------------------------------------------ vision

    def _vision(self, why):
        if self.vision == "off" or not capture.permitted():
            return ""
        try:
            r = self.read()
            sh = self._picture(r, marks=True, max_side=640, quality=60)
            return f"vision ({why}): {sh.path} (shot#{sh.n}, ~{capture.image_tokens(*sh.size)} image tokens; @x,y clicks on it)"
        except Exception:
            return ""

    def _picture(self, r, *, marks=False, region=None, max_side=1024, quality=70, grid=False, ref_node=None):
        wid, f = self._wid(r)
        if wid is None:
            raise Fail("no window to take a picture of")
        img, frame = capture.window_image(wid)
        mk = None
        if marks:
            mk = [(n.ref, n.frame) for n in r.items if n.frame and n.interactive and not n.hidden][:80]
        if ref_node is not None and ref_node.frame:
            x, y, w, h = ref_node.frame
            region = (x - 8, y - 8, x + w + 8, y + h + 8)
        sh = capture.make(len(self.s.shots) + 1, img, frame, region=region, max_side=max_side, marks=mk,
                          quality=quality, grid=grid)
        self.s.shots.append(sh)
        return sh

    # ------------------------------------------------------------------ act helpers

    def _front(self, pid, win):
        """Foreground for one step, or nothing when a foreground batch already holds it."""
        import contextlib
        if self._holding:
            return contextlib.nullcontext()
        self._trip = inp.Foreground(pid, win)
        return self._trip

    def _done(self, msg, r, quick=False, timeout=1.2, soft=False):
        """After an action: settle, then the action line + what changed. Background events that changed nothing
        fail with "needs foreground" (soft: a key may legitimately do nothing, so only a hint)."""
        if self._holding:  # the user's keyboard is held: keep foreground steps short
            timeout = min(timeout, 0.6)
        after, changed = self.settle(r, timeout=timeout, quick=quick)
        if not changed and "pid" in self.s.used and "ax" not in self.s.used and not self.fg:
            if not soft:
                raise Fail(NEEDS_FG.format(app=r.app), vision=True)
            self.changes(after)
            return (msg + "\nno change (sent to the app in the background; if it should have reacted, "
                    "retry this step with --foreground)")
        out = msg
        if self.fg and not self._holding:
            trip, self._trip = self._trip, None
            out += f" (foreground{'; ' + trip.note if trip and trip.note else ''})"
        ch = self.changes(after)
        if ch == "no change" and self.vision != "off":
            v = self._vision("no change")
            if v:
                ch += "\n" + v
        return out + "\n" + ch

    def _element_point(self, n):
        if n is None or not n.frame:
            raise Fail("that element has no position on screen")
        return n.center

    def _press_ax(self, n):
        acts = ax.actions(n.el)
        press = (lambda: self._press_item(n.el, n.label)) if n.role == "menuitem" else (lambda: ax.perform(n.el, "AXPress"))
        if "AXPress" in acts and press():
            self.s.used.add("ax")
            return True
        return False

    def _select_row(self, n):
        """Select a row (or the row a cell/text belongs to) through its table/outline."""
        row = n if n.role == "row" else None
        p = n.parent
        while row is None and p is not None:
            if p.role == "row":
                row = p
            p = p.parent
        if row is None:
            return False
        if ax.settable(row.el, "AXSelected") and ax.set_attr(row.el, "AXSelected", True):
            self.s.used.add("ax")
            return True
        tbl = row.parent
        while tbl is not None and tbl.role not in ("table", "outline", "list", "browser"):
            tbl = tbl.parent
        if tbl is not None and ax.set_attr(tbl.el, "AXSelectedRows", [row.el]):
            self.s.used.add("ax")
            return True
        return False

    def _mouse(self, r, point, count=1, right=False):
        """Click a screen point: background (events to the app's window) or, with --foreground, real."""
        wid, wf = self._wid(r)
        if self.fg:
            with self._front(r.pid, r.win):
                inp.click(r.pid, point, count=count, right=right, fg=True)
            self.s.used.add("fg")
        else:
            inp.click(r.pid, point, wid=wid, wframe=wf, count=count, right=right)
            self.s.used.add("pid")

    def _keys(self, r, mods, code, repeat=1):
        if self.fg:
            with self._front(r.pid, r.win):
                inp.key(r.pid, mods, code, fg=True, repeat=repeat)
            self.s.used.add("fg")
        else:
            inp.key(r.pid, mods, code, repeat=repeat)
            self.s.used.add("pid")

    def _focused_element(self, pid):
        el = ax.attr(ax.app_element(pid), "AXFocusedUIElement")
        return el if ax.is_element(el) else None

    # ------------------------------------------------------------------ commands: reading

    def cmd_snapshot(self, pos, fl):
        if pos:
            self._target_app(pos[0])
        if fl.get("--menus"):
            self.s.menus = True
        r = self.read()
        if fl.get("--diff"):
            return self.changes(r)
        return self.view(r, fl)

    def cmd_windows(self, pos, fl):
        rows = apps.list_windows()
        if not rows:
            return "no windows"
        out = []
        for w in rows:
            tag = " [front]" if w.get("front") else (" [minimized]" if w.get("minimized") else "")
            out.append(f'{w["id"] or "-"} {w["app"]} "{tree.one_line(w["title"], 60)}"{tag}')
        return "\n".join(out)

    def cmd_focus(self, pos, fl):
        if not pos:
            raise ArgError("focus <app> [title] | focus w<id>")
        if re.fullmatch(r"w\d+", pos[0]):
            wid = int(pos[0][1:])
            info = next((w for w in apps.cg_windows(onscreen=False) if w["wid"] == wid), None)
            if info is None:
                raise Fail(f"no window {pos[0]} (see `windows`)")
            self.s.pid = info["pid"]
            self.s.window = apps.ax_window_for_wid(info["pid"], wid)
        else:
            a = self._target_app(pos[0])
            self.s.window = None
            if len(pos) > 1:
                want = norm(" ".join(pos[1:]))
                ws = apps.ax_windows(a.processIdentifier())
                hit = next((w for w in ws if norm(ax.attr(w, "AXTitle") or "") == want), None) or \
                    next((w for w in ws if want in norm(ax.attr(w, "AXTitle") or "")), None)
                if hit is None:
                    raise Fail(f'{apps.name_of(a)} has no window titled like "{" ".join(pos[1:])}"')
                self.s.window = hit
        if self.fg:
            with self._front(self.s.pid, self.s.window):
                pass
            self.s.used.add("fg")
        r = self.read()
        return "focused " + render.header(r.app, r.nodes[0] if r.nodes else None) + \
            (" (raised)" if self.fg else "") + "\n" + self.view(r, fl)

    def cmd_find(self, pos, fl):
        q = " ".join(pos).strip()
        if not q:
            raise ArgError('find "<words>" [--ocr]')
        r = self.read()
        if fl.get("--ocr"):
            return self._ocr_find(r, q)
        hits = render.rank(q, self._pool(r), int(fl.get("--top", 8)))
        if not hits:
            msg = f'nothing matches "{q}" (find --ocr "{q}" reads the pixels)'
            v = self._vision("no match")
            return msg + ("\n" + v if v else "")
        return "\n".join(line(n) + (" (scrolled out)" if n.hidden else "") for n, _ in hits)

    def _ocr_find(self, r, q):
        wid, _ = self._wid(r)
        if wid is None:
            raise Fail("no window to read")
        if not capture.permitted():
            raise Fail("Screen Recording permission is missing (needed for --ocr)")
        img, frame = capture.window_image(wid)
        found = capture.ocr(img, frame)
        qw = render.words(q)
        hits = [(t, b) for t, b, c in found if all(w in norm(t) for w in qw)] or \
            [(t, b) for t, b, c in found if any(w in norm(t) for w in qw if len(w) > 2)]
        if not hits:
            return f'no text like "{q}" in the window picture ({len(found)} text lines read)'
        out = []
        for t, (x, y, w, h) in hits[:10]:
            out.append(f'"{tree.one_line(t, 70)}" xy={round(x + w / 2)},{round(y + h / 2)}')
        return "\n".join(out)

    def cmd_text(self, pos, fl):
        r = self.read()
        start = None
        if pos:
            start, _ = self.resolve(pos[0], r)
            r = self._last_read
        nodes = [start] + list(render.descendants(start)) if start is not None else \
            ([r.sheet] + list(render.descendants(r.sheet)) if r.sheet is not None else r.nodes)
        lines = []
        for n in nodes:
            if n is None or n.role in (None, "password"):
                continue
            t = ""
            if n.role in ("textarea", "field", "search", "combobox"):
                full = ax.attr(n.el, "AXValue")
                t = full if isinstance(full, str) else ""
                if n.label and t:
                    t = f"{n.label}: {t}"
            elif n.role in tree.TEXTUAL or n.role in ("link", "cell", "button", "checkbox", "radio", "tab", "menuitem", "popup"):
                t = n.label + (f" = {n.value}" if n.value else "")
            for l in t.replace("‎", "").splitlines():
                l = l.strip()
                if l and (not lines or lines[-1] != l):
                    lines.append(l)
        if fl.get("--grep"):
            try:
                rx = re.compile(fl["--grep"], re.I)
            except re.error as e:
                raise ArgError(f"bad --grep pattern: {e}")
            out = []
            for i, l in enumerate(lines):
                if rx.search(l):
                    if i and lines[i - 1].endswith(":") and (not out or out[-1] != lines[i - 1]):
                        out.append(lines[i - 1])
                    out.append(l)
            return "\n".join(out) if out else f"no line matches /{fl['--grep']}/ ({len(lines)} lines)"
        mx = int(fl.get("--max", 4000))
        s = "\n".join(lines)
        return s if len(s) <= mx else s[:mx] + f"\n… {len(s) - mx} more characters (--max N, --grep re)"

    def cmd_screenshot(self, pos, fl):
        r = self.read()
        if not capture.permitted():
            raise Fail("Screen Recording permission is missing for the app that runs provenance-cua")
        region = None
        if fl.get("--region"):
            x0, y0, x1, y1 = ints(fl["--region"], 4)
            last = self._shot()
            p0, p1 = last.to_screen(x0, y0), last.to_screen(x1, y1)
            region = (p0[0], p0[1], p1[0], p1[1])
        ref_node = self.resolve(fl["--ref"], r)[0] if fl.get("--ref") else None
        r = self._last_read if fl.get("--ref") else r
        sh = self._picture(r, marks=bool(fl.get("--marks")), region=region, max_side=int(fl.get("--max", 1024)),
                           quality=int(fl.get("--quality", 70)), grid=bool(fl.get("--grid")), ref_node=ref_node)
        return f"shot#{sh.n}: {sh.path} ({sh.size[0]}x{sh.size[1]}, ~{capture.image_tokens(*sh.size)} image tokens)"

    def cmd_view(self, pos, fl):
        m = re.fullmatch(r"shot#?(\d+)", pos[0]) if pos else None
        if not m:
            raise ArgError("view shot#N")
        sh = self._shot(int(m.group(1)))
        self.s.shots.append(self.s.shots.pop(self.s.shots.index(sh)))  # @x,y refers to it now
        return f"shot#{sh.n}: {sh.path} ({sh.size[0]}x{sh.size[1]})"

    # ------------------------------------------------------------------ commands: acting

    def cmd_open(self, pos, fl):
        if not pos:
            raise ArgError("open <app|bundle id|path|url>")
        target = " ".join(pos)
        path = os.path.expanduser(target)
        before = {w["wid"] for w in apps.cg_windows(onscreen=False)}
        pid, err = apps.launch(target, fg=self.fg)
        if err and pid is None and not os.path.exists(path) and "://" not in target:
            raise Fail(err)
        if pid is None:  # a file, folder or URL: the app that took it
            pid = self._handler_pid(path if os.path.exists(path) else target)
        if pid is None:
            raise Fail(f"opened {target}, but can't tell which app took it (focus <app>)")
        self.s.pid, self.s.window = pid, None
        # The window it opened: a new one, or one titled like the file.
        want = os.path.basename(path.rstrip("/")) if os.path.exists(path) else None
        for _ in range(40):
            ws = apps.ax_windows(pid)
            if want:
                hit = next((w for w in ws if (ax.attr(w, "AXTitle") or "") in (want, os.path.splitext(want)[0])), None)
                if hit is not None:
                    self.s.window = hit
                    break
            else:
                new = [w for w in apps.cg_windows(pid, onscreen=False) if w["wid"] not in before and w["layer"] == 0]
                if new or ws:
                    break
            time.sleep(0.1)
        if self.fg:
            self.s.used.add("fg")
        r = self.read()
        name = r.app
        if fl.get("--no-snap"):
            self.s.seen, self.s.seen_ctx = dict(r.lines), r.context
            return f"opened {name}"
        return f"opened {name}\n" + self.view(r, fl)

    def _handler_pid(self, target):
        from AppKit import NSURL, NSWorkspace
        url = NSURL.fileURLWithPath_(target) if os.path.exists(target) else NSURL.URLWithString_(target)
        if url is None:
            return None
        if os.path.isdir(target) and not target.rstrip("/").endswith(".app"):
            a = apps.find_app("com.apple.finder")
            return a.processIdentifier() if a else None
        app_url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(url)
        if app_url is None:
            return None
        for _ in range(30):
            for a in apps.regular_apps():
                if a.bundleURL() and a.bundleURL().path() == app_url.path():
                    return a.processIdentifier()
            time.sleep(0.1)
        return None

    def cmd_click(self, pos, fl):
        if not pos:
            raise ArgError("click <target> [--double|--right]")
        r = self.read()
        n, pt = self.resolve(pos[0], r)
        r = self._last_read
        what = render.short(n) if n is not None else f"point {round(pt[0])},{round(pt[1])}"
        double, right = bool(fl.get("--double")), bool(fl.get("--right"))
        verb = "double-clicked" if double else ("right-clicked" if right else "clicked")
        if n is None:  # a point: act on the element there through accessibility when we can
            el = ax.element_at(pt[0], pt[1], ax.app_element(r.pid))
            if el is not None and not self.fg and not double and not right:
                v = ax.attrs(el, ax.LINE_ATTRS)
                hn = tree.describe(el, v)
                if "AXPress" in ax.actions(el) and ax.perform(el, "AXPress"):
                    self.s.used.add("ax")
                    return self._done(f"{verb} {what} ({hn.role} \"{tree.one_line(hn.label, 40)}\")", r)
            self._mouse(r, pt, count=2 if double else 1, right=right)
            return self._done(f"{verb} {what}", r)
        if self.fg:
            self._mouse(r, self._element_point(n), count=2 if double else 1, right=right)
            return self._done(f"{verb} {what}", r)
        acts = ax.actions(n.el)
        if right:
            if "AXShowMenu" in acts and ax.perform(n.el, "AXShowMenu"):
                self.s.used.add("ax")
                return self._done(f"{verb} {what}", r, timeout=0.8)
            self._mouse(r, self._element_point(n), right=True)
            return self._done(f"{verb} {what}", r)
        if double:
            if "AXOpen" in acts and ax.perform(n.el, "AXOpen"):
                self.s.used.add("ax")
                return self._done(f"{verb} {what}", r, timeout=2.0)
            if n.role in ("row", "cell", "image", "text", "field") and self._select_row(n):
                time.sleep(0.05)
                inp.key(r.pid, ("cmd",), keys.CODES["o"])  # Open, for lists of files and documents
                self.s.used.add("pid")
                return self._done(f"{verb} {what}", r, timeout=2.0)
            self._mouse(r, self._element_point(n), count=2)
            return self._done(f"{verb} {what}", r, timeout=2.0)
        if n.role in ("row", "cell") or (n.role in ("text", "image", "field") and render._in_row(n) is not None):
            if self._select_row(n):
                return self._done(f"{verb} {what}", r)
        if n.role in ("field", "textarea", "search", "password", "combobox") and "AXPress" not in acts:
            if ax.set_attr(n.el, "AXFocused", True):
                self.s.used.add("ax")
                return self._done(f"{verb} {what}", r, timeout=0.5)
        if "AXPress" in acts and self._press_ax(n):
            return self._done(f"{verb} {what}", r)
        if "AXPick" in acts and ax.perform(n.el, "AXPick"):
            self.s.used.add("ax")
            return self._done(f"{verb} {what}", r)
        if n.role in ("image", "item") and ax.settable(n.el, "AXSelected") and ax.set_attr(n.el, "AXSelected", True):
            self.s.used.add("ax")
            return self._done(f"{verb} {what}", r)
        self._mouse(r, self._element_point(n))
        return self._done(f"{verb} {what}", r)

    def cmd_type(self, pos, fl):
        if not pos:
            raise ArgError('type [target] "<text>" [--submit] [--append]')
        r = self.read()
        if len(pos) >= 2:
            n, pt = self.resolve(pos[0], r)
            r = self._last_read
            txt = " ".join(pos[1:])
        else:
            n, pt, txt = None, None, pos[0]
        append = bool(fl.get("--append"))
        el = n.el if n is not None else None
        if el is None and pt is not None:
            el = ax.element_at(pt[0], pt[1], ax.app_element(r.pid))
        if el is None:
            el = self._focused_element(r.pid)
        where = render.short(n) if n is not None else "the focused element"
        shown_txt = "•••" if (n is not None and n.role == "password") else tree.one_line(txt, 40)
        msg = f'typed "{shown_txt}" into {where}'
        done = False
        if el is not None and not self.fg:  # foreground means real keys: some fields only react to those
            done = self._type_ax(el, txt, append, focus=n is not None)
        if not done:
            if n is not None:
                ax.set_attr(el, "AXFocused", True)
            if self.fg:
                with self._front(r.pid, r.win):
                    if n is not None:
                        ax.set_attr(el, "AXFocused", True)
                    if not append:
                        inp.key(r.pid, ("cmd",), keys.CODES["a"], fg=True)
                    inp.text(r.pid, txt, fg=True)
                    if fl.get("--submit"):
                        inp.key(r.pid, (), keys.CODES["return"], fg=True)
                self.s.used.add("fg")
                return self._done(msg + (" and pressed Enter" if fl.get("--submit") else ""), r)
            if not append and el is not None:
                inp.key(r.pid, ("cmd",), keys.CODES["a"])
            inp.text(r.pid, txt)
            self.s.used.add("pid")
            if el is not None and isinstance(ax.attr(el, "AXValue"), str) and txt not in (ax.attr(el, "AXValue") or ""):
                raise Fail(NEEDS_FG.format(app=r.app), vision=True)
        if fl.get("--submit"):
            self._submit(r, el)
            msg += " and pressed Enter"
        return self._done(msg, r)

    def _type_ax(self, el, txt, append, focus=True):
        """Set a field's text through accessibility; True when the field then holds it."""
        if ax.attr(el, "AXRole") not in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField") or \
                not ax.settable(el, "AXValue"):
            return False
        if focus:
            ax.set_attr(el, "AXFocused", True)
        if append:
            if ax.settable(el, "AXSelectedText") and ax.set_attr(el, "AXSelectedText", txt):
                self.s.used.add("ax")
                return True
            cur = ax.attr(el, "AXValue")
            if isinstance(cur, str) and ax.settable(el, "AXValue") and ax.set_attr(el, "AXValue", cur + txt):
                self.s.used.add("ax")
                return True
            return False
        if ax.settable(el, "AXValue") and ax.set_attr(el, "AXValue", txt):
            v = ax.attr(el, "AXValue")
            if v == txt or (isinstance(v, str) and norm(v) == norm(txt)) or ax.attr(el, "AXSubrole") == "AXSecureTextField":
                self.s.used.add("ax")
                return True
        return False

    def _submit(self, r, el):
        if el is not None and "AXConfirm" in ax.actions(el) and ax.perform(el, "AXConfirm"):
            self.s.used.add("ax")
            return
        self._keys(r, (), keys.CODES["return"])

    def cmd_press(self, pos, fl):
        if not pos:
            raise ArgError("press <key> [target]   e.g. Enter, Escape, cmd+s, ArrowDown")
        mods, k, code = keys.parse(pos[0])
        self._allow(pos[0], keys.refused(mods, k))
        repeat = int(fl.get("--repeat", 1))
        r = self.read()
        n = None
        if len(pos) > 1:
            n, _ = self.resolve(pos[1], r)
            r = self._last_read
            if n is not None:
                ax.set_attr(n.el, "AXFocused", True)
        msg = f"pressed {pos[0]}" + (f" x{repeat}" if repeat > 1 else "") + (f" in {render.short(n)}" if n is not None else "")
        if not self.fg:
            via = self._press_background(r, mods, k, n)
            if via:
                return self._done(f"{msg} ({via})", r, timeout=1.5)
        self._keys(r, mods, code, repeat)
        return self._done(msg, r, timeout=1.5, soft=True)

    @staticmethod
    def _allow(what, why):
        if why and os.environ.get("PROVENANCE_CUA_ALLOW_SYSTEM_KEYS") != "1":
            raise Fail(f"refused: {what} {why} (PROVENANCE_CUA_ALLOW_SYSTEM_KEYS=1 allows it)")

    def _press_item(self, el, path):
        """Press a menu item, unless it does what a refused shortcut does."""
        v = ax.attrs(el, ["AXIdentifier", "AXMenuItemCmdChar", "AXMenuItemCmdModifiers", "AXMenuItemCmdVirtualKey"])
        self._allow(f"menu {path}", keys.refused_item(*v.values()))
        return ax.perform(el, "AXPress")

    def _press_background(self, r, mods, k, n):
        """Accessibility stand-ins for a key, so it needs no key events at all. -> how, or ''."""
        if "cmd" in mods:
            item = self._menu_for_shortcut(r.pid, mods, k)
            if item is not None:
                el, path = item
                if self._press_item(el, path):
                    self.s.used.add("ax")
                    return f"menu {path}"
            if k == "w" and mods == ("cmd",) and r.win is not None:
                btn = ax.attr(r.win, "AXCloseButton")
                if ax.is_element(btn) and ax.perform(btn, "AXPress"):
                    self.s.used.add("ax")
                    return "close button"
        if not mods and k in ("escape", "esc"):
            menus = [n.el for n in r.nodes if n.role == "menu"] + self._open_menus(r.pid)
            for m in menus:
                if ax.perform(m, "AXCancel"):
                    self.s.used.add("ax")
                    return "closed the menu"
        if not mods and k in ("return", "enter", "escape", "esc"):
            focus = self._focused_element(r.pid) if n is None else n.el
            frole = ax.attr(focus, "AXRole") if focus is not None else None
            if frole in ("AXTextField", "AXTextArea", "AXComboBox") and k in ("return", "enter"):
                return ""  # Enter belongs to the field (rename, search): a key event
            holder = r.sheet.el if r.sheet is not None else r.win
            if holder is not None:
                b = ax.attr(holder, "AXDefaultButton" if k in ("return", "enter") else "AXCancelButton")
                if ax.is_element(b) and ax.perform(b, "AXPress"):
                    self.s.used.add("ax")
                    return "default button" if k in ("return", "enter") else "cancel button"
        return ""

    def _menu_items(self, pid):
        """[(element, 'File > Save', cmd char, cmd modifiers, enabled)] of the app's menu bar, cached briefly."""
        hit = self._menu_cache.get(pid)
        if hit and time.monotonic() - hit[0] < 20:
            return hit[1]
        out = []
        bar = ax.attr(ax.app_element(pid), "AXMenuBar")
        names = ["AXTitle", "AXMenuItemCmdChar", "AXMenuItemCmdModifiers", "AXEnabled", "AXChildren", "AXRole"]

        def walk(el, path, depth):
            for c in ax.attr(el, "AXChildren") or []:
                if not ax.is_element(c):
                    continue
                v = ax.attrs(c, names)
                role = v["AXRole"]
                if role == "AXMenu":
                    walk(c, path, depth)
                    continue
                title = (v["AXTitle"] or "").strip()
                p = path + [title] if title else path
                if role == "AXMenuItem" and title:
                    out.append((c, " > ".join(p), v["AXMenuItemCmdChar"], v["AXMenuItemCmdModifiers"], v["AXEnabled"]))
                if depth < 2 and v["AXChildren"]:
                    walk(c, p, depth + 1)

        if ax.is_element(bar):
            walk(bar, [], 0)
        self._menu_cache[pid] = (time.monotonic(), out)
        return out

    def _menu_for_shortcut(self, pid, mods, k):
        for el, path, ch, cm, en in self._menu_items(pid):
            if keys.menu_match(mods, k, ch, cm):
                if en is False:
                    return None  # menus are validated against the key window: let the key itself try
                return el, path
        return None

    def cmd_menu(self, pos, fl):
        if not pos:
            raise ArgError('menu "File > Save As…"   (menu "File" lists that menu)')
        path = [p.strip() for p in " ".join(pos).replace("→", ">").split(">") if p.strip()]
        r = self.read()
        bar = ax.attr(ax.app_element(r.pid), "AXMenuBar")
        if not ax.is_element(bar):
            raise Fail(f"{r.app} has no menu bar")
        node = bar
        for i, name in enumerate(path):
            kids = [c for c in ax.attr(node, "AXChildren") or [] if ax.is_element(c)]
            if i > 0:
                sub = [c for c in kids if ax.attr(c, "AXRole") == "AXMenu"]
                if sub:
                    kids = [c for c in ax.attr(sub[0], "AXChildren") or [] if ax.is_element(c)]
            titled = [(c, (ax.attr(c, "AXTitle") or "").strip()) for c in kids]
            want = norm(name).rstrip(".…")
            hit = next((c for c, t in titled if norm(t).rstrip(".…") == want), None) or \
                next((c for c, t in titled if t and norm(t).startswith(want)), None)
            if hit is None:
                opts = ", ".join(t for _, t in titled if t)[:400]
                raise Fail(f"no menu item '{name}' here; there is: {opts}")
            node = hit
        if len(path) == 1:  # list it
            sub = [c for c in ax.attr(node, "AXChildren") or [] if ax.is_element(c) and ax.attr(c, "AXRole") == "AXMenu"]
            items = []
            for c in (ax.attr(sub[0], "AXChildren") or []) if sub else []:
                v = ax.attrs(c, ["AXTitle", "AXEnabled", "AXMenuItemCmdChar", "AXMenuItemCmdModifiers"])
                if v["AXTitle"]:
                    sc = ""
                    if v["AXMenuItemCmdChar"]:
                        m = v["AXMenuItemCmdModifiers"] or 0
                        sc = ("ctrl+" if m & 4 else "") + ("alt+" if m & 2 else "") + ("shift+" if m & 1 else "") + \
                             ("" if m & 8 else "cmd+") + str(v["AXMenuItemCmdChar"]).lower()
                    items.append(v["AXTitle"] + (f" ({sc})" if sc else "") + (" [disabled]" if v["AXEnabled"] is False else ""))
            return f"{path[0]}: " + " · ".join(items)
        if ax.attr(node, "AXEnabled") is False:
            raise Fail(f"{' > '.join(path)} is disabled right now")
        if not self._press_item(node, " > ".join(path)):
            raise Fail(f"could not press {' > '.join(path)}")
        self.s.used.add("ax")
        return self._done(f"pressed menu {' > '.join(path)}", r, timeout=1.5)

    def cmd_select(self, pos, fl):
        if len(pos) < 2:
            raise ArgError("select <target> <option>")
        r = self.read()
        n, _ = self.resolve(pos[0], r)
        r = self._last_read
        opt = " ".join(pos[1:])
        if n is None:
            raise ArgError("select needs an element target")
        msg = f'selected "{opt}" in {render.short(n)}'
        if n.role == "combobox" and ax.settable(n.el, "AXValue"):
            ax.set_attr(n.el, "AXValue", opt)
            self.s.used.add("ax")
            return self._done(msg, r)
        if n.role in ("popup", "menubutton", "combobox"):
            if not (ax.perform(n.el, "AXPress") or ax.perform(n.el, "AXShowMenu")):
                raise Fail(f"could not open {line(n)}")
            self.s.used.add("ax")
            items = []
            for _ in range(10):
                time.sleep(0.08)
                items = self._menu_children(n.el) or [x for m in self._open_menus(r.pid) for x in self._menu_children(m, True)]
                if items:
                    break
            hit = self._pick(items, opt)
            if hit is None:
                ax.perform(n.el, "AXCancel") or inp.key(r.pid, (), keys.CODES["escape"])
                raise Fail(f'no option "{opt}"; options: ' + ", ".join(t for _, t in items)[:400])
            ax.perform(hit, "AXPress")
            return self._done(msg, r)
        if n.role in ("table", "outline", "list", "browser", "group"):
            kids = [d for d in render.descendants(n) if d.role in ("row", "radio", "tab", "item")]
            pool = [(d, d.label or render.row_label(d)) for d in kids]
            hit = self._pick([(d, t) for d, t in pool], opt)
            if hit is None:
                raise Fail(f'no option "{opt}" in {line(n)}')
            if hit.role == "row":
                self._select_row(hit)
            else:
                self._press_ax(hit)
            return self._done(msg, r)
        raise Fail(f"{line(n)} is not something to select from (a pop-up, combo box, list or radio group)")

    def _menu_children(self, el, is_menu=False):
        menus = [el] if is_menu else [c for c in ax.attr(el, "AXChildren") or [] if ax.is_element(c) and ax.attr(c, "AXRole") == "AXMenu"]
        out = []
        for m in menus:
            for c in ax.attr(m, "AXChildren") or []:
                if ax.is_element(c):
                    t = ax.attr(c, "AXTitle")
                    if t:
                        out.append((c, t))
        return out

    @staticmethod
    def _pick(items, opt):
        o = norm(opt)
        for test in (lambda t: norm(t) == o, lambda t: norm(t).startswith(o), lambda t: o in norm(t)):
            for el, t in items:
                if test(t or ""):
                    return el
        return None

    def cmd_check(self, pos, fl, want=True):
        if not pos:
            raise ArgError("check <target>")
        r = self.read()
        n, _ = self.resolve(pos[0], r)
        r = self._last_read
        if n is None:
            raise ArgError("check needs an element target")
        on = ax.attr(n.el, "AXValue") in (1, True)
        verb = "checked" if want else "unchecked"
        if on == want:
            return f"{line(n)} was already {verb}\nno change"
        if not self._press_ax(n):
            self._mouse(r, self._element_point(n))
        return self._done(f"{verb} {render.short(n)}", r)

    def cmd_uncheck(self, pos, fl):
        return self.cmd_check(pos, fl, want=False)

    def cmd_scroll(self, pos, fl):
        r = self.read()
        direction, target = "down", None
        for p in pos:
            if p.lower() in ("up", "down", "top", "bottom", "left", "right"):
                direction = p.lower()
            else:
                target = p
        until = fl.get("--until")
        n = self.resolve(target, r)[0] if target else None
        r = self._last_read if target else r
        if n is not None and n.role not in ("scrollarea", "table", "outline", "list", "webpage", "group") and not until:
            if "AXScrollToVisible" in ax.actions(n.el) and ax.perform(n.el, "AXScrollToVisible"):
                self.s.used.add("ax")
                return self._done(f"scrolled to {line(n)}", r)
        if until:
            return self._scroll_until(r, until, n, direction)
        area = self._scroll_area(r, n)
        if area is None:
            raise Fail("nothing to scroll in this window", vision=True)
        self._scroll_once(r, area, direction)
        return self._done(f"scrolled {direction}" + (f" in {line(area)}" if area.ref else ""), r)

    def _scroll_area(self, r, n=None):
        p = n
        while p is not None:
            if p.role == "scrollarea":
                return p
            p = p.parent
        areas = [x for x in r.nodes if x.role == "scrollarea" and x.frame and not x.hidden]
        if not areas:
            return None
        return max(areas, key=lambda a: a.frame[2] * a.frame[3])

    def _scroll_once(self, r, area, direction):
        bar = ax.attr(area.el, "AXVerticalScrollBar" if direction in ("up", "down", "top", "bottom") else "AXHorizontalScrollBar")
        if ax.is_element(bar) and ax.settable(bar, "AXValue"):
            cur = ax.attr(bar, "AXValue") or 0.0
            if direction in ("top", "bottom"):
                new = 0.0 if direction == "top" else 1.0
            else:
                content = ax.attr(area.el, "AXContents")
                page = 0.25
                if content and ax.is_element(content[0]) and area.frame:
                    cf = ax.frame(content[0])
                    if cf and cf[3] > area.frame[3]:
                        page = 0.85 * area.frame[3] / (cf[3] - area.frame[3])
                new = max(0.0, min(1.0, cur + (page if direction in ("down", "right") else -page)))
            if ax.set_attr(bar, "AXValue", float(new)):
                self.s.used.add("ax")
                return
        wid, wf = self._wid(r)
        amount = {"down": -8, "up": 8, "bottom": -400, "top": 400}.get(direction, -8)
        if self.fg:
            with self._front(r.pid, r.win):
                inp.scroll_wheel(r.pid, area.center, amount, fg=True)
            self.s.used.add("fg")
        else:
            inp.scroll_wheel(r.pid, area.center, amount, wid=wid, wframe=wf)
            self.s.used.add("pid")

    def _scroll_until(self, r, text, n, direction):
        q = norm(text)

        def visible(rr):
            return next((x for x in rr.nodes if x.ref and not x.hidden and q in norm(x.label + " " + (x.value or ""))), None)

        hit = visible(r)
        if hit is not None:
            return f'"{text}" is already in view: {line(hit)}'
        # Already in the tree, just scrolled out: bring that element into view directly.
        far = next((x for x in r.nodes if x.ref and x.hidden and q in norm(x.label + " " + (x.value or ""))), None)
        if far is not None and "AXScrollToVisible" in ax.actions(far.el) and ax.perform(far.el, "AXScrollToVisible"):
            self.s.used.add("ax")
            return self._done(f'scrolled to "{text}"', r)
        if far is not None and far.role == "row":
            row_parent = far.parent
            if row_parent is not None and ax.perform(row_parent.el, "AXScrollToVisible"):
                pass
        area = self._scroll_area(r, n)
        if area is None:
            raise Fail("nothing to scroll in this window", vision=True)
        cur = r
        for i in range(20):
            self._scroll_once(cur, area, direction)
            time.sleep(0.15)
            cur = self.read()
            hit = visible(cur)
            if hit is not None:
                ch = self.changes(cur)
                return f'scrolled {direction} {i + 1}x until "{text}": {line(hit)}\n' + ch
            area = self._scroll_area(cur, None) or area
        raise Fail(f'"{text}" did not come into view after 20 scrolls', vision=True)

    def cmd_wait(self, pos, fl):
        if not pos:
            raise ArgError("wait <ms> | text=<words> | gone=<words>")
        a = pos[0]
        timeout = float(fl.get("--timeout", 10))
        if re.fullmatch(r"\d+", a):
            time.sleep(min(int(a), 60000) / 1000)
            return self.changes(self.read())
        m = re.fullmatch(r"(text|gone)=(.+)", " ".join(pos))
        if not m:
            raise ArgError("wait <ms> | text=<words> | gone=<words>")
        q, gone = norm(m.group(2)), m.group(1) == "gone"
        end = time.monotonic() + timeout
        while True:
            r = self.read()
            there = any(q in norm(n.label + " " + (n.value or "")) for n in r.nodes if n.ref)
            if there != gone:
                return f'{"gone" if gone else "there"}: "{m.group(2)}"\n' + self.changes(r)
            if time.monotonic() > end:
                raise Fail(f'"{m.group(2)}" {"still there" if gone else "did not show up"} after {timeout:g}s', vision=True)
            time.sleep(0.25)

    # ------------------------------------------------------------------ batch / replay

    def cmd_batch(self, pos, fl):
        steps = list(pos)
        if len(steps) == 1 and steps[0].strip().startswith("["):
            steps = [" ".join(json.dumps(x) if " " in str(x) else str(x) for x in st) if isinstance(st, list) else st
                     for st in json.loads(steps[0])]
            steps = [s if isinstance(s, str) else " ".join(s) for s in steps]
        if not steps:
            raise ArgError('batch "<step>" "<step>" ...')
        fg_all = self.fg
        start = self.read()
        base, base_ctx = (self.s.seen, self.s.seen_ctx) if self.s.seen is not None else (dict(start.lines), start.context)
        out, recorded = [], []
        hold = None
        if fg_all:  # one trip to the foreground for the whole batch, not one per step
            hold = inp.Foreground(start.pid, start.win)
            hold.__enter__()
            self._holding = True
            self.s.used.add("fg")
        t0 = time.monotonic()
        try:
            self._batch_steps(steps, fg_all, out, recorded, start, fl)
        finally:
            if hold is not None:
                self._holding = False
                hold.__exit__(None, None, None)
                out.append(f"(in the foreground for {time.monotonic() - t0:.1f} s, then focus went back"
                           + (f"; {hold.note}" if hold.note else "") + ")")
        self.fg = fg_all
        end = self.read()
        ch = self.changes(end, base, base_ctx)
        return "\n".join(out) + "\n" + ch

    def _batch_steps(self, steps, fg_all, out, recorded, start, fl):
        for i, st in enumerate(steps, 1):
            argv = split_step(st) if isinstance(st, str) else list(st)
            cmd, p, f = parse(argv)
            if cmd in JOIN_TARGET and len(p) > 1 and p[0].startswith(("find=", "text=")):
                p = [" ".join(p)]
            if cmd in ("batch", "replay", "stop", "mcp"):
                out.append(f"{i}. error: {cmd} can't run inside a batch")
                break
            self.fg = fg_all or bool(f.get("--foreground"))
            fn = getattr(self, "cmd_" + cmd, None)
            if fn is None:
                out.append(f"{i}. error: unknown command '{cmd}'")
                break
            self.s.seen, self.s.seen_ctx = None, None  # inside a batch: no per-step diffs
            try:
                res = fn(p, f)
            except (Fail, ArgError, keys.KeyError_) as e:
                out.append(f"{i}. error: {e}")
                if isinstance(e, Fail) and e.vision:
                    v = self._vision("error")
                    if v:
                        out.append(v)
                break
            if cmd in ("find", "text", "windows") or (cmd == "snapshot" and "--goal" in f):
                out.append(f"{i}. {cmd} {' '.join(p)}".rstrip())
                out.extend("   " + l for l in res.split("\n") if l)
            else:
                nochange = "\nno change" in res and cmd not in ("wait", "snapshot")
                out.append(f"{i}. {res.split(chr(10), 1)[0]}" + (" (no change)" if nochange else ""))
            recorded.append(self._recordable(argv, start))
        else:
            if fl.get("--save"):
                self._save_replay(fl["--save"], recorded, fg_all)
                out.append(f'saved as "{fl["--save"]}" (replay {fl["--save"]})')

    def _recordable(self, argv, r):
        """A step with refs swapped for find=<label>, so a replay finds the same elements again."""
        out = []
        for a in argv:
            m = re.fullmatch(r"@?(e\d+)", a)
            if m:
                el, _ = self.s.refs.get(m.group(1))
                n = None
                if el is not None:
                    v = ax.attrs(el, ax.LINE_ATTRS)
                    n = tree.describe(el, v) if v.get("AXRole") else None
                if n is not None and n.label:
                    a = f"text={n.label}"
            out.append(a)
        return out

    def _replays_path(self):
        return os.path.join(HOME, "replays.json")

    def _load_replays(self):
        try:
            with open(self._replays_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_replay(self, name, steps, fg):
        os.makedirs(HOME, exist_ok=True)
        d = self._load_replays()
        app = apps.by_pid(self.s.pid)
        d[name] = {"app": apps.name_of(app) if app else "", "steps": steps, "foreground": fg, "saved": time.time()}
        with open(self._replays_path(), "w") as f:
            json.dump(d, f, indent=1)

    def cmd_replay(self, pos, fl):
        d = self._load_replays()
        if not pos:
            if not d:
                return 'no saved tasks (batch "<step>" ... --save <name>)'
            return "\n".join(f'{k}: {v["app"]} · {len(v["steps"])} steps' for k, v in d.items())
        t = d.get(pos[0])
        if t is None:
            raise Fail(f"no saved task {pos[0]!r} (replay lists them)")
        if t.get("app"):
            self._target_app(t["app"])
        steps = [" ".join(_q(a) for a in st) for st in t["steps"]]
        if t.get("foreground"):
            self.fg = True
        return f"replaying {pos[0]} ({len(steps)} steps)\n" + self.cmd_batch(steps, {})

    # ------------------------------------------------------------------ misc

    def cmd_status(self, pos, fl):
        from . import __version__
        lines = [f"provenance-cua {__version__} · pid {os.getpid()} · {len(self.sessions)} session(s)",
                 f"accessibility: {'ok' if ax.trusted() else 'MISSING'} · screen recording: "
                 f"{'ok' if capture.permitted() else 'missing (pictures/OCR only)'}",
                 f"permissions belong to: {_responsible()}"]
        if self.s.pid:
            a = apps.by_pid(self.s.pid)
            lines.append(f"target: {apps.name_of(a) if a else self.s.pid}")
        return "\n".join(lines)


def _q(a):
    return a if re.fullmatch(r"[\w@#=.,:/+-]+", a) else "'" + a.replace("'", "'\\''") + "'"


def _responsible():
    """The app macOS asks about (the terminal or agent app that started this), best effort."""
    import subprocess
    pid, seen = os.getppid(), []
    for _ in range(12):
        r = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True)
        if not r.stdout.strip():
            break
        ppid, comm = r.stdout.strip().split(None, 1)
        seen.append(comm)
        if ".app/" in comm:
            return comm.split(".app/")[0].rsplit("/", 1)[-1] + ".app"
        pid = int(ppid)
        if pid <= 1:
            break
    return seen[-1] if seen else "this process"
