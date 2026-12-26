"""The foreground code, with every system call faked: no event tap, no real event, no app comes forward here."""
import os
import signal
import subprocess
import threading
import time

import pytest
import Quartz

from provenance_cua import input as inp

USER, OURS, THIRD = 111, 222, 333


class App:
    def __init__(self, pid):
        self.pid = pid

    def processIdentifier(self):
        return self.pid

    def localizedName(self):
        return {USER: "UserApp", OURS: "OurApp"}.get(self.pid, "Third")


class Guard:
    """KeyGuard without the tap: finish() is the real one."""
    can_start = True

    def __init__(self):
        self.on = False
        self.real = inp_KeyGuard()
        World.guard = self

    def start(self):
        self.on = self.can_start
        self.real.deadline = time.monotonic() + 100
        return self.on

    def type(self, *codes):
        for c in codes:
            self.real.held.append(Quartz.CGEventCreateKeyboardEvent(None, c, True))

    def finish(self, theirs):
        self.on = False
        return self.real.finish(theirs)


inp_KeyGuard = inp.KeyGuard


class World:
    guard = None

    def __init__(self):
        self.front, self.posted, self.log = USER, [], []
        self.works = True  # does our app come forward?

    def activate(self, app):
        self.log.append(app.pid)
        if app.pid == OURS and not self.works:
            return False
        self.front = app.pid
        return True

    def post(self, tap, ev):
        self.posted.append((self.front, Quartz.CGEventGetIntegerValueField(ev, Quartz.kCGKeyboardEventKeycode),
                            Quartz.CGEventGetType(ev)))


@pytest.fixture
def w(monkeypatch):
    w = World()
    World.guard = None
    monkeypatch.setattr(Guard, "can_start", True)
    monkeypatch.setattr(inp, "KeyGuard", Guard)
    monkeypatch.setattr(inp, "_activate", w.activate)
    monkeypatch.setattr(inp, "in_front", lambda pid: w.front == pid)
    monkeypatch.setattr(inp, "frontmost", lambda: App(w.front))
    monkeypatch.setattr(inp, "wait_for_pause", lambda: None)
    monkeypatch.setattr(inp, "cursor", lambda: (5, 5))
    monkeypatch.setattr(inp, "_alive", lambda pid: True)
    monkeypatch.setattr(inp, "_active", None)

    class Apps:
        @staticmethod
        def runningApplicationWithProcessIdentifier_(pid):
            return App(pid)

    monkeypatch.setattr(inp, "NSRunningApplication", Apps)

    def no(*a):
        raise AssertionError("a real event tap")

    monkeypatch.setattr(Quartz, "CGEventTapCreate", no)
    monkeypatch.setattr(Quartz, "CGEventPost", w.post)
    monkeypatch.setattr(Quartz, "CGWarpMouseCursorPosition", lambda p: w.log.append(p))
    monkeypatch.setattr(Quartz, "CGAssociateMouseAndMouseCursorPosition", lambda b: None)
    return w


def downs(w, pid):
    return [c for p, c, t in w.posted if p == pid and t == Quartz.kCGEventKeyDown]


def test_a_step_types_in_front_and_gives_everything_back(w):
    with inp.Foreground(OURS) as f:
        inp.key(OURS, ("cmd",), 1, fg=True)
        w.guard.type(10, 11, 12)
        assert w.guard.on
    assert downs(w, OURS) == [1]
    assert downs(w, USER) == [10, 11, 12]  # in order, and only once their app is back
    assert (w.front, w.guard.on, w.log[-1]) == (USER, False, (5, 5))
    assert f.note == "3 keystrokes typed meanwhile were held and replayed"


def test_nothing_is_sent_when_the_app_does_not_come_forward(w):
    w.works = False
    with pytest.raises(inp.InputRefused, match="could not bring OurApp forward; nothing was sent"):
        with inp.Foreground(OURS):
            raise AssertionError("the step ran")
    assert not w.posted and not w.guard.on and w.front == USER


@pytest.mark.parametrize("where", ["_activate", "frontmost", "cursor"])
def test_an_error_on_the_way_in_frees_the_keyboard(w, monkeypatch, where):
    def boom(*a):
        raise subprocess.TimeoutExpired("open", 5)
    monkeypatch.setattr(inp, where, boom)
    with pytest.raises(subprocess.TimeoutExpired):
        inp.Foreground(OURS).__enter__()
    assert not w.guard.on and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL


def test_an_error_on_the_way_out_frees_the_keyboard(w, monkeypatch):
    f = inp.Foreground(OURS).__enter__()
    w.guard.type(10)
    monkeypatch.setattr(inp, "_activate", lambda app: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        f.__exit__(None, None, None)
    assert not w.guard.on and f.done
    assert downs(w, OURS) == [] and f.dropped == 1  # their keys never land in our app
    assert "dropped: UserApp did not have the keyboard" in f.note


def test_the_time_limit_gives_the_keyboard_back_and_refuses_the_rest(w, monkeypatch):
    monkeypatch.setattr(inp, "HOLD_LIMIT", 0.4)
    with pytest.raises(inp.InputRefused, match="given back after"):
        with inp.Foreground(OURS) as f:
            w.guard.type(10)
            end = time.monotonic() + 3
            while not f.done and time.monotonic() < end:
                time.sleep(0.01)
            assert not w.guard.on and w.front == USER
            inp.key(OURS, (), 1, fg=True)
    assert downs(w, USER) == [10] and downs(w, OURS) == []


def test_input_stops_when_another_app_takes_the_front(w):
    with pytest.raises(inp.InputRefused, match="no longer in front"):
        with inp.Foreground(OURS):
            w.guard.type(10)
            w.front = THIRD
            inp.text(OURS, "secret", fg=True)
    assert w.front == THIRD  # the user went there: no pulling them back, and no keys meant for elsewhere
    assert not w.posted


def test_modifiers_are_released_when_a_shortcut_is_cut_short(w, monkeypatch):
    real = w.post

    def post(tap, ev):
        real(tap, ev)
        w.front = THIRD  # right after cmd went down
    monkeypatch.setattr(Quartz, "CGEventPost", post)
    with pytest.raises(inp.InputRefused):
        with inp.Foreground(OURS):
            inp.key(OURS, ("cmd",), 12, fg=True)
    assert [c for _, c, _ in w.posted] == [55, 55]


def test_no_real_input_outside_a_foreground_step(w):
    for send in (lambda: inp.key(OURS, (), 1, fg=True), lambda: inp.click(OURS, (1, 1), fg=True),
                 lambda: inp.scroll_wheel(OURS, (1, 1), 3, fg=True)):
        with pytest.raises(inp.InputRefused):
            send()
    assert not w.posted


def test_refused_when_the_keyboard_cannot_be_held(w, monkeypatch):
    monkeypatch.setattr(Guard, "can_start", False)
    with pytest.raises(inp.InputRefused, match="can't be held"):
        inp.Foreground(OURS).__enter__()
    assert w.front == USER and w.log == []


def test_sigterm_gives_everything_back_first(w):
    seen = []
    old = signal.signal(signal.SIGTERM, lambda *a: seen.append((w.guard.on, w.front)))
    try:
        with inp.Foreground(OURS):
            w.guard.type(10)
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.01)
            assert seen == [(False, USER)] and downs(w, USER) == [10]
            with pytest.raises(inp.InputRefused):
                inp.key(OURS, (), 1, fg=True)
    finally:
        signal.signal(signal.SIGTERM, old)


# The guard itself, its callback called by hand.

def ev(code, down=True, pid=0):
    e = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    Quartz.CGEventSetIntegerValueField(e, Quartz.kCGEventSourceUnixProcessID, pid)
    return e


def test_guard_holds_only_the_keyboard_and_only_until_its_limit():
    g = inp_KeyGuard()
    g.deadline = time.monotonic() + 5
    assert g._cb(None, Quartz.kCGEventKeyDown, ev(1), None) is None
    e = ev(2, pid=4242)
    assert g._cb(None, Quartz.kCGEventKeyDown, e, None) is e
    g.deadline = time.monotonic() - 1
    assert g._cb(None, Quartz.kCGEventKeyDown, ev(3), None) is not None
    assert len(g.held) == 1


def test_keys_typed_during_the_replay_come_after_the_older_ones(monkeypatch):
    g = inp_KeyGuard()
    g.deadline = time.monotonic() + 5
    out = []

    def post(tap, e):
        assert g._cb(None, Quartz.kCGEventKeyDown, e, None) is e  # our own replay passes the guard
        out.append(Quartz.CGEventGetIntegerValueField(e, Quartz.kCGKeyboardEventKeycode))
        if len(out) == 1:
            g._cb(None, Quartz.kCGEventKeyDown, ev(9), None)  # the user presses another key now
    monkeypatch.setattr(Quartz, "CGEventPost", post)
    for c in (1, 2, 3):
        g._cb(None, Quartz.kCGEventKeyDown, ev(c), None)
    assert g.finish(lambda: True) == (4, 0)
    assert out == [1, 2, 3, 9]


def test_guard_ends_by_itself_and_drops_what_is_too_old(monkeypatch):
    made = threading.Event()
    calls = []
    monkeypatch.setattr(inp, "GUARD_LIMIT", 0.1)
    monkeypatch.setattr(inp, "_hi", None)
    monkeypatch.setattr(Quartz, "CGEventTapCreate", lambda *a: made.set() or "tap")
    monkeypatch.setattr(Quartz, "CFMachPortCreateRunLoopSource", lambda *a: "src")
    monkeypatch.setattr(Quartz, "CFRunLoopAddSource", lambda *a: None)
    monkeypatch.setattr(Quartz, "CFRunLoopRunInMode", lambda *a: time.sleep(0.01))
    monkeypatch.setattr(Quartz, "CGEventTapEnable", lambda t, on: calls.append(on))
    monkeypatch.setattr(Quartz, "CFMachPortInvalidate", lambda t: calls.append("gone"))
    g = inp_KeyGuard()
    assert g.start() and made.is_set() and calls == [True]
    g._cb(None, Quartz.kCGEventKeyDown, ev(1), None)
    end = time.monotonic() + 3
    while "gone" not in calls and time.monotonic() < end:
        time.sleep(0.01)
    assert g.expired and calls[1:3] == [False, "gone"]
    assert g.finish(lambda: True) == (0, 1)


def test_activate_survives_a_hanging_open(monkeypatch):
    class Refuses(App):
        def activateWithOptions_(self, o):
            pass

        def bundleIdentifier(self):
            return "x.y"

    def hang(*a, **k):
        raise subprocess.TimeoutExpired("open", 2)
    monkeypatch.setattr(inp, "in_front", lambda pid: False)
    monkeypatch.setattr(inp.subprocess, "run", hang)
    assert inp._activate(Refuses(OURS)) is False
