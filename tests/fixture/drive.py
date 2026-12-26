"""Runs tests/fixture/app.py and an engine aimed at it. Guards the person at this Mac: while a live test runs, no event,
press or value may leave for an app that isn't one of ours, whatever the engine does, and none of our windows may ever
touch a display. A decoy fixture plays the app in front, so "it went to the front app" is something a test can see."""
import json
import os
import subprocess
import sys
import threading
import time

import ApplicationServices as AS
import Quartz
from AppKit import NSRunningApplication

from provenance_cua import input as inp

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
OURS = set()        # pids of running fixtures
ALL = []            # running Fixtures
STRAYS = []         # what the guard stopped, or saw on a display


def _owner(el):
    err, pid = AS.AXUIElementGetPid(el, None)
    if err == 0 and pid not in OURS:  # a web view's elements live in WebKit's process; their window is ours
        err, win = AS.AXUIElementCopyAttributeValue(el, "AXWindow", None)
        err, pid = AS.AXUIElementGetPid(win, None) if err == 0 and win is not None else (err, pid)
    return pid


def _gone(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return True
    return False


def install_guard(monkeypatch, decoy_pid=None):
    post, act, put = Quartz.CGEventPostToPid, AS.AXUIElementPerformAction, AS.AXUIElementSetAttributeValue

    def post_to_pid(pid, ev):
        if pid in OURS:
            return post(pid, ev)
        STRAYS.append(f"event {Quartz.CGEventGetType(ev)} to pid {pid}")

    def perform(el, action):
        pid = _owner(el)
        if pid in OURS or _gone(pid):
            return act(el, action)
        STRAYS.append(f"{action} in pid {pid}")
        return -25200

    def set_value(el, name, value):
        pid = _owner(el)
        if pid in OURS or _gone(pid):
            return put(el, name, value)
        STRAYS.append(f"{name} in pid {pid}")
        return -25200

    monkeypatch.setattr(Quartz, "CGEventPostToPid", post_to_pid)
    monkeypatch.setattr(Quartz, "CGEventPost", lambda tap, ev: STRAYS.append("a real input event"))
    monkeypatch.setattr(Quartz, "CGWarpMouseCursorPosition", lambda p: STRAYS.append("moved the cursor"))
    monkeypatch.setattr(AS, "AXUIElementPerformAction", perform)
    monkeypatch.setattr(AS, "AXUIElementSetAttributeValue", set_value)
    monkeypatch.setattr(inp, "frontmost", lambda: decoy_pid and
                        NSRunningApplication.runningApplicationWithProcessIdentifier_(decoy_pid))


def strays():
    """Everything that went where it shouldn't since the last call, and any fixture that became the active app."""
    out = STRAYS[:]
    STRAYS.clear()
    for f in ALL:
        if any(e["on"] for e in f.log("active")):
            out.append(f"fixture {f.pid} was brought forward")
    return out


def _watch():
    """Reports any window of ours that is on a display and not fully transparent."""
    while OURS:
        n = Quartz.CGGetActiveDisplayList(16, None, None)[1]
        screens = [Quartz.CGDisplayBounds(d) for d in n]
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []:
            if w.get("kCGWindowOwnerPID") in OURS and w.get("kCGWindowAlpha", 1) > 0:
                b = w["kCGWindowBounds"]
                if b["Width"] < 1:
                    continue  # Mission Control is open
                r = Quartz.CGRectMake(b["X"], b["Y"], b["Width"], b["Height"])
                if any(Quartz.CGRectIntersectsRect(r, s) for s in screens):
                    STRAYS.append(f"a fixture window on a display: {dict(b)}")
        time.sleep(0.03)


class Fixture:
    """The running app plus an engine of its own aimed at it."""

    def __init__(self, tmp, *args, focus=True):
        from provenance_cua.engine import Engine
        self.log_path = os.path.join(str(tmp), "log.jsonl")
        self.proc = subprocess.Popen([sys.executable, APP, "--log", self.log_path, "--life", "120", *args])
        self.pid = self.proc.pid
        self.up = self.wait(lambda: self.log("up"))[0]
        if not OURS:
            OURS.add(self.pid)
            threading.Thread(target=_watch, daemon=True).start()
        OURS.add(self.pid)
        ALL.append(self)
        self.engine = Engine()
        if focus:
            self.focus()
            self.wait(lambda: self("snapshot", "--text") == self("snapshot", "--text"))  # AppKit adds some parts late

    def focus(self, session="default"):
        return self("focus", f"pid:{self.pid}", session=session)

    def __call__(self, *argv, ok=True, session="default"):
        """Run a command; ok=None accepts success and failure."""
        out, code = self.engine.run([*argv, "--vision", "off"], session)
        if ok is not None:
            assert (code == 0) == ok, out
        return out

    def log(self, what=None):
        try:
            with open(self.log_path) as f:
                return [e for e in (json.loads(l) for l in f if l.endswith("\n")) if what in (None, e["what"])]
        except OSError:
            return []

    def mark(self):
        """-> since(what): entries of that kind logged after this point."""
        start = len(self.log())
        return lambda what=None: [e for e in self.log()[start:] if what in (None, e["what"])]

    def wait(self, cond, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            got = cond()
            if got:
                return got
            time.sleep(0.02)
        raise AssertionError("timed out")

    def ref(self, target):
        """The ref of the first element `find` lists for these words."""
        out = self("find", target)
        assert out.startswith("e"), out
        return out.split(" ", 1)[0]

    def close(self):
        OURS.discard(self.pid)
        ALL.remove(self)
        if self.proc.poll() is None:
            self.proc.terminate()
        self.proc.wait(5)
