"""A fake accessibility world for engine tests: apps, windows and elements in plain Python, with the real engine on
top. Nothing real is read, posted or shown, and time is fake (sleeps return at once). Use the `world` fixture:

    app = world.app("Notes", world.window("Doc", world.button("Save"), world.field("Name", "old")))
    out = world.ok("click", "find=save")      # runs a command, asserts exit code 0, returns the reply
    out = world.fails("click", "find=nope")   # the same for a command that must fail
    assert world.did("AXPress") == ["Save"]

The first app is the session's target. Elements live in `el.a` (attribute name -> value) and can be changed between
commands. `on={"AXPress": fn}` runs fn(el) when pressed; it may return an AXError number (0 = fine). "click" works
there too, for mouse clicks that land on the element."""
import time as real_time
import types

import Quartz

from provenance_cua import apps, ax, capture, engine, input as inp, keys

TEXTY = ("AXTextField", "AXTextArea", "AXComboBox")
CODE_NAMES = {}
for _k, _c in keys.CODES.items():
    CODE_NAMES.setdefault(_c, _k)


class AXUIElementFake:
    """The class name matters: ax.is_element looks at it."""

    def __init__(self, role, title=None, kids=(), acts=(), settable=(), on=None, gone=False, **a):
        self.a = {"AXRole": role, "AXTitle": title, "AXChildren": list(kids), **a}
        self.acts, self.settable, self.on, self.gone = list(acts), set(settable), dict(on or {}), gone
        self.select_on_focus = True  # AppKit fields select their text when they get focus

    def __repr__(self):
        return f"<{self.a['AXRole']} {self.a['AXTitle']!r}>"

    @property
    def value(self):
        return self.a.get("AXValue")

    def below(self):
        yield self
        for k in self.a["AXChildren"] or []:
            yield from k.below()


class App:
    """Stands in for NSRunningApplication; `el` is its accessibility element."""

    def __init__(self, pid, name, windows, menubar, bundle):
        self.pid, self.name, self.bundle = pid, name, bundle
        first = windows[0] if windows else None
        self.el = AXUIElementFake("AXApplication", name, AXWindows=list(windows), AXFocusedWindow=first,
                                  AXMainWindow=first, AXFocusedUIElement=None, AXMenuBar=menubar)

    def processIdentifier(self):
        return self.pid

    def localizedName(self):
        return self.name

    def bundleIdentifier(self):
        return self.bundle

    def bundleURL(self):
        return None

    def activationPolicy(self):
        return 0

    @property
    def windows(self):
        return self.el.a["AXWindows"]


class Clock:
    """time for the engine: sleeping only moves the clock and runs what was planned with world.after()."""

    def __init__(self):
        self.t, self.plans = 1000.0, []
        self.time, self.strftime, self.localtime = real_time.time, real_time.strftime, real_time.localtime

    def monotonic(self):
        self.t += 0.0005
        return self.t

    def sleep(self, s):
        end = self.t + s
        while True:
            due = sorted((p for p in self.plans if p[0] <= end), key=lambda p: p[0])
            if not due:
                break
            self.plans.remove(due[0])
            self.t = max(self.t, due[0][0])
            due[0][1]()
        self.t = end


class World:
    def __init__(self, mp, home):
        self.apps, self.log = {}, []
        self.front = None           # the user's App in front
        self.deaf = False           # True: posted background events do nothing
        self.screen = False         # True: pictures work (grey images)
        self.on_key = None          # fn(app, "cmd+s") for every key posted
        self.clock = Clock()
        self._cells = 0
        self._wids = 10
        self._patch(mp, home)
        self.engine = engine.Engine()

    # -------------------------------------------------------- building

    def el(self, role, title=None, *kids, frame=None, **k):
        e = AXUIElementFake(role, title, kids=kids, **k)
        if frame is None and kids:
            fs = [x.a["AXPosition"] + x.a["AXSize"] for x in kids]
            x0, y0 = min(f[0] for f in fs), min(f[1] for f in fs)
            frame = (x0, y0, max(f[0] + f[2] for f in fs) - x0, max(f[1] + f[3] for f in fs) - y0)
        elif frame is None:  # every leaf gets a place of its own inside the window
            i = self._cells = self._cells + 1
            frame = (10.0 + 98 * (i % 8), 40.0 + 24 * (i // 8 % 23), 90.0, 20.0)
        e.a.setdefault("AXPosition", tuple(map(float, frame[:2])))
        e.a.setdefault("AXSize", tuple(map(float, frame[2:])))
        return e

    def button(self, title, **k):
        k.setdefault("acts", ["AXPress"])
        return self.el("AXButton", title, **k)

    def text(self, value, **k):
        return self.el("AXStaticText", None, AXValue=value, **k)

    def field(self, title, value="", role="AXTextField", **k):
        k.setdefault("settable", {"AXValue", "AXFocused", "AXSelectedTextRange"})
        return self.el(role, title, AXValue=value, AXSelectedTextRange=(len(value), 0), **k)

    def password(self, title, value="", **k):
        return self.field(title, value, AXSubrole="AXSecureTextField", **k)

    def row(self, *kids, **k):
        k.setdefault("settable", {"AXSelected"})
        return self.el("AXRow", None, self.el("AXCell", None, *kids), **k)

    def table(self, title, *rows, **k):
        return self.el("AXTable", title, *rows, **k)

    def window(self, title, *kids, frame=(0, 0, 800, 600), **k):
        k.setdefault("settable", {"AXMain"})
        k.setdefault("AXSubrole", "AXStandardWindow")
        w = self.el("AXWindow", title, *kids, frame=frame, **k)
        self._wids += 1
        w.wid = self._wids
        return w

    def menubar(self, **menus):
        """menubar(File=[("Save", "s", fn), "Close"]) -> a menu bar; fn(el) runs when the item is pressed."""
        tops = []
        for name, items in menus.items():
            out = []
            for it in items:
                title, ch, fn = (it if isinstance(it, tuple) else (it,)) + (None,) * (3 - (len(it) if isinstance(it, tuple) else 1))
                out.append(self.el("AXMenuItem", title, acts=["AXPress"], on={"AXPress": fn} if fn else {},
                                   AXMenuItemCmdChar=ch and ch.upper(), AXMenuItemCmdModifiers=0, AXEnabled=True))
            tops.append(self.el("AXMenuBarItem", name, self.el("AXMenu", None, *out)))
        return self.el("AXMenuBar", None, *tops)

    def app(self, name, *windows, menubar=None, focused=None, bundle=None, front=False, target=None):
        """A running app. The first one made becomes the session's target unless target=False (or front=True)."""
        a = App(100 + len(self.apps), name, windows, menubar, bundle or "x." + name.lower())
        first = not self.apps
        self.apps[a.pid] = a
        if focused is not None:
            self._focus(a, focused)
        if front:
            self.front = a
        if target or (target is None and first and not front):
            self.aim(a)
        return a

    def aim(self, app, window=None, session="default"):
        """Point a session at an app without running a command."""
        s = self.engine.sessions.setdefault(session, engine.Session(session))
        s.pid, s.window = app.pid, window

    def quit(self, app):
        """The app goes away: its elements die with it."""
        del self.apps[app.pid]
        for w in [app.el, *app.windows]:
            for e in w.below():
                e.gone = True

    def after(self, seconds, fn):
        """Run fn() that much later in fake time."""
        self.clock.plans.append((self.clock.t + seconds, fn))

    # -------------------------------------------------------- running

    def run(self, *argv, session="default"):
        """-> (reply, exit code). `log` starts empty for every command."""
        self.log.clear()
        return self.engine.run(list(argv), session)

    def ok(self, *argv, **k):
        out, code = self.run(*argv, **k)
        assert code == 0, out
        return out

    def fails(self, *argv, **k):
        out, code = self.run(*argv, **k)
        assert code != 0, out
        return out

    def did(self, what):
        """What happened in the last command, in order: element titles for actions ("AXPress") and settings
        ("set AXValue"), the details for events ("key", "text", "click", "wheel", "foreground")."""
        return [d for w, d in self.log if w == what]

    @property
    def events(self):
        """Every posted event of the last command, as (kind, detail)."""
        return [x for x in self.log if x[0] in ("key", "text", "click", "wheel", "foreground")]

    # -------------------------------------------------------- what the fakes do

    def owner(self, el):
        """(app, window) an element is in; (app, None) for menus and the like."""
        for a in self.apps.values():
            if el is a.el:
                return a, None
            for w in a.windows:
                if any(x is el for x in w.below()):
                    return a, w
            for top in [a.el.a["AXMenuBar"], *a.el.a["AXChildren"]]:
                if top is not None and any(x is el for x in top.below()):
                    return a, None
        return None, None

    def _attr(self, el, name):
        if el.gone:
            return None
        if name == "AXWindow" and name not in el.a:
            return self.owner(el)[1]
        return el.a.get(name)

    def _focus(self, app, el):
        old = app.el.a["AXFocusedUIElement"]
        if old is not None:
            old.a["AXFocused"] = False
        el.a["AXFocused"] = True
        app.el.a["AXFocusedUIElement"] = el
        w = self.owner(el)[1]
        if w is not None:
            app.el.a["AXFocusedWindow"] = app.el.a["AXMainWindow"] = w
        if old is not el and el.a["AXRole"] in TEXTY and el.select_on_focus:
            el.a["AXSelectedTextRange"] = (0, len(el.value or ""))

    def _insert(self, el, s):
        v = el.value or ""
        at, n = el.a.get("AXSelectedTextRange") or (len(v), 0)
        el.a["AXValue"] = v[:at] + s + v[at + n:]
        el.a["AXSelectedTextRange"] = (at + len(s), 0)

    def _set(self, el, name, value):
        self.log.append((f"set {name}", el.a["AXTitle"]))
        if el.gone or name not in el.settable:
            return False
        fn = el.on.get(f"set {name}")
        if fn is not None:
            return fn(el, value) is not False
        app, _ = self.owner(el)
        if name == "AXFocused" and value and app is not None and el.a["AXRole"] != "AXWindow":
            self._focus(app, el)
        elif name in ("AXMain", "AXFocused") and app is not None:
            app.el.a["AXFocusedWindow"] = app.el.a["AXMainWindow"] = el
            f = app.el.a["AXFocusedUIElement"]
            if f is not None and self.owner(f)[1] is not el:
                app.el.a["AXFocusedUIElement"] = None
        elif name == "AXSelectedText":
            self._insert(el, value)
        else:
            el.a[name] = value
        return True

    def _perform(self, el, act):
        self.log.append((act, el.a["AXTitle"]))
        if el.gone:
            return -25202
        if act not in el.acts:
            return -25206
        got = el.on[act](el) if act in el.on else 0
        return got if isinstance(got, int) and not isinstance(got, bool) else 0

    def _at(self, x, y, app=None):
        """The deepest element of the app's focused window at a point."""
        a = next((a for a in self.apps.values() if a.el is app), None) or self.front
        w = a.el.a["AXFocusedWindow"] if a else None
        hit = None
        for e in w.below() if w is not None else ():
            (ex, ey), (ew, eh) = e.a["AXPosition"], e.a["AXSize"]
            if ex <= x < ex + ew and ey <= y < ey + eh:
                hit = e
        return hit

    def _typist(self, pid, fg):
        """The element keys go to: real keys go to the app in front."""
        a = self.front if fg else self.apps.get(pid)
        return a, (a.el.a["AXFocusedUIElement"] if a is not None and (fg or not self.deaf) else None)

    def _key(self, pid, mods, code, fg=False, repeat=1, **k):
        name = "+".join([*mods, CODE_NAMES.get(code, str(code))])
        for _ in range(repeat):
            self.log.append(("key", name))
            a, el = self._typist(pid, fg)
            if name == "cmd+a" and el is not None and el.a["AXRole"] in TEXTY:
                el.a["AXSelectedTextRange"] = (0, len(el.value or ""))
            if self.on_key and a is not None and (fg or not self.deaf):
                self.on_key(a, name)

    def _text(self, pid, s, fg=False, **k):
        self.log.append(("text", s))
        _, el = self._typist(pid, fg)
        if el is not None and "text" in el.on:
            el.on["text"](el, s)
        elif el is not None and el.a["AXRole"] in TEXTY:
            self._insert(el, s)

    def _click(self, pid, point, fg=False, **k):
        self.log.append(("click", (round(point[0]), round(point[1]))))
        a = self.apps.get(pid)
        el = self._at(*point, a.el) if a is not None and (fg or not self.deaf) else None
        if el is not None and "click" in el.on:
            el.on["click"](el)

    def _wheel(self, pid, point, lines, *a, **k):
        self.log.append(("wheel", lines))

    def _cg_windows(self, pid=None, onscreen=True):
        return [{"wid": w.wid, "pid": a.pid, "layer": 0, "title": w.a["AXTitle"] or "", "onscreen": True, "alpha": 1,
                 "frame": w.a["AXPosition"] + w.a["AXSize"]}
                for a in self.apps.values() if pid in (None, a.pid) for w in a.windows]

    def _picture(self, wid, scale=1.0):
        from PIL import Image
        f = next((c["frame"] for c in self._cg_windows() if c["wid"] == wid), None)
        if f is None:
            raise RuntimeError("that window can't be captured")
        return Image.new("RGB", (int(f[2] * scale), int(f[3] * scale)), "grey"), f

    def _patch(self, mp, home):
        world = self

        class Foreground:
            replayed, ok = 0, True

            def __init__(self, pid, window=None):
                self.pid = pid

            def __enter__(self):
                world.log.append(("foreground", world.apps[self.pid].name))
                self.prev, world.front = world.front, world.apps[self.pid]
                return self

            def __exit__(self, *exc):
                world.front = self.prev
                return False

        def never(*a, **k):
            raise AssertionError("a test tried to post a real event")

        def put(where, **fns):
            for name, fn in fns.items():
                mp.setattr(where, name, fn)

        put(ax, attr=self._attr, attrs=lambda el, ns: {n: self._attr(el, n) for n in ns}, trusted=lambda: True,
            actions=lambda el: [] if el.gone else el.acts, settable=lambda el, n: not el.gone and n in el.settable,
            set_attr=self._set, element_at=self._at, key=id, same=lambda a, b: a is not None and a is b,
            app_element=lambda pid: self.apps[pid].el if pid in self.apps else AXUIElementFake(None, gone=True),
            pid_of=lambda el: getattr(self.owner(el)[0], "pid", None), window_number=lambda el: getattr(el, "wid", None))
        put(ax.AS, AXUIElementPerformAction=self._perform)  # below ax.perform, so error numbers are handled for real
        put(apps, running=lambda: list(self.apps.values()), by_pid=lambda p: self.apps.get(p), cg_windows=self._cg_windows)
        put(inp, key=self._key, text=self._text, click=self._click, scroll_wheel=self._wheel, Foreground=Foreground,
            frontmost=lambda: self.front)
        put(Quartz, CGEventPost=never, CGEventPostToPid=never)
        put(capture, permitted=lambda: self.screen, window_image=self._picture, to_pil=lambda img: img)
        mp.setattr(engine, "time", types.SimpleNamespace(**{n: getattr(self.clock, n) for n in (
            "monotonic", "sleep", "time", "strftime", "localtime")}))
        mp.setattr(engine, "HOME", str(home))
        mp.setattr(capture, "SHOT_DIR", str(home / "shots"))
        mp.delenv("PROVENANCE_CUA_DENY_APPS", raising=False)
