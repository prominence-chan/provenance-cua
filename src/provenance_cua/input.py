"""Synthetic input in two tiers.

Background (default): events go to one process only (CGEventPostToPid). Mouse events carry the target window's
number in the window-under-pointer fields and a window-relative location, so the real cursor never moves and
nothing is activated. Whether an app accepts such events differs per app (keys usually land; many AppKit views
ignore background clicks), so callers check the effect afterwards.

Foreground (--foreground, per step): the app is brought forward, real HID events are posted, and the app that was
in front and the cursor position are restored right after. Before it starts, it waits briefly for a pause in the
user's own typing so the two don't interleave."""
import ctypes
import os
import signal
import subprocess
import threading
import time

import Quartz
from AppKit import NSRunningApplication, NSWorkspace

from . import ax, keys

_cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")


class _Pt(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


try:
    _set_wloc = _cg.CGEventSetWindowLocation
    _set_wloc.argtypes = [ctypes.c_void_p, _Pt]
    _set_wloc.restype = None
except AttributeError:  # not on this macOS
    _set_wloc = None


def _load(path, *names):
    """A framework with all of these symbols, else None: private ones may go away with any macOS version."""
    try:
        lib = ctypes.CDLL(path)
        for n in names:
            getattr(lib, n)
        return lib
    except (OSError, AttributeError):
        return None


_hi = _load("/System/Library/Frameworks/Carbon.framework/Carbon", "GetProcessForPID", "GetProcessPID",
            "IsSecureEventInputEnabled")
_skylight = _hi and _load("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", "_SLPSGetFrontProcess")

WINDOW_NUMBER = 51                   # the NSEvent window number; no public name
WINDOW_UNDER_POINTER = 91            # kCGMouseEventWindowUnderMousePointer
WINDOW_THAT_CAN_HANDLE = 92          # kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent


HOLD_LIMIT = 8.0    # seconds one trip to the foreground may take: then focus and keyboard go back by themselves
GUARD_LIMIT = 10.0  # seconds after which the keyboard is free again, whatever else is stuck
MARK = 0x70637561   # in the user-data field of keystrokes we type back, so the guard lets them pass

_active = None      # the Foreground that holds the screen now: real input goes out only through it


class InputRefused(keys.KeyError_):
    """Input that was not sent, for the user's safety. (A KeyError_, so a step reports it as its own error.)"""


def _post(ev, pid, fg, up=False):
    """Send one event. Real ones only while `pid` holds the foreground and is really in front; the release of a key
    or button always goes out, so nothing stays pressed."""
    if not fg:
        Quartz.CGEventPostToPid(pid, ev)
        return
    f = _active
    if up:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return
    if f is None:
        raise InputRefused("real input is only sent while its app holds the foreground; nothing was sent")
    with f.lock:
        f.check()
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def key(pid, mods, code, fg=False, repeat=1):
    """Press a key with modifiers. Modifier keys go down and up around it so no modifier stays latched."""
    for _ in range(max(1, repeat)):
        held, down = 0, []
        try:
            for m in mods:
                if m in keys.MOD_KEYCODES:
                    held |= keys.MOD_FLAGS[m]
                    ev = Quartz.CGEventCreateKeyboardEvent(None, keys.MOD_KEYCODES[m], True)
                    Quartz.CGEventSetFlags(ev, held)
                    _post(ev, pid, fg)
                    down.append(m)
            for press in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, code, press)
                Quartz.CGEventSetFlags(ev, held)
                _post(ev, pid, fg, up=not press)
                time.sleep(0.008)
        finally:
            for m in reversed(down):
                held &= ~keys.MOD_FLAGS[m]
                ev = Quartz.CGEventCreateKeyboardEvent(None, keys.MOD_KEYCODES[m], False)
                Quartz.CGEventSetFlags(ev, held)
                _post(ev, pid, fg, up=True)
        time.sleep(0.01)


def text(pid, s, fg=False):
    """Type a string as unicode key events (layout-independent). Newlines are Return presses."""
    for i, chunk in enumerate(s.split("\n")):
        if i:
            key(pid, (), keys.CODES["return"], fg)
        for ch in chunk:
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                if down:  # on the release too, Electron apps insert it twice
                    Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
                Quartz.CGEventSetFlags(ev, 0)
                _post(ev, pid, fg, up=not down)
            time.sleep(0.004)


def _stamp(ev, pid, point, wid, wframe):
    """Aim a mouse or wheel event at one window of a background app. AppKit finds the window through field 51 and the
    place in it through the window location; without both, the event is dropped or lands in the wrong spot."""
    Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventTargetUnixProcessID, pid)
    Quartz.CGEventSetFlags(ev, 0)  # else a modifier the user is holding right now would count
    if wid:
        for f in (WINDOW_NUMBER, WINDOW_UNDER_POINTER, WINDOW_THAT_CAN_HANDLE):
            Quartz.CGEventSetIntegerValueField(ev, f, wid)
        if _set_wloc and wframe:
            _set_wloc(ev.__c_void_p__(), _Pt(point[0] - wframe[0], point[1] - wframe[1]))


def click(pid, point, *, wid=None, wframe=None, count=1, right=False, fg=False):
    """A mouse click at a screen point (points, top-left origin)."""
    down_t, up_t, btn = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)
                         if right else (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft))
    if fg:
        _post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, point, Quartz.kCGMouseButtonLeft), pid, fg)
        time.sleep(0.03)
    for n in range(1, count + 1):
        for t in (down_t, up_t):
            ev = Quartz.CGEventCreateMouseEvent(None, t, point, btn)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n)
            if not fg:
                _stamp(ev, pid, point, wid, wframe)
            _post(ev, pid, fg, up=t == up_t)
            time.sleep(0.028)  # an up right behind its down can get lost
        if n < count:
            time.sleep(0.05)


def scroll_wheel(pid, point, lines, fg=False, wid=None, wframe=None):
    ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, int(lines))
    Quartz.CGEventSetLocation(ev, point)
    if not fg:
        _stamp(ev, pid, point, wid, wframe)
    _post(ev, pid, fg)


def cursor():
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return (p.x, p.y)


def user_idle():
    """Seconds since the user last pressed a key (typing is what a foreground step could collide with)."""
    st = Quartz.kCGEventSourceStateHIDSystemState
    return min(Quartz.CGEventSourceSecondsSinceLastEventType(st, Quartz.kCGEventKeyDown),
               Quartz.CGEventSourceSecondsSinceLastEventType(st, Quartz.kCGEventFlagsChanged))


def wait_for_pause(quiet=0.6, at_most=2.0):
    """Before taking the foreground: let the user's current burst of typing finish (bounded)."""
    end = time.monotonic() + at_most
    while user_idle() < quiet and time.monotonic() < end:
        time.sleep(0.1)


def frontmost():
    """The app in front, asked fresh (NSWorkspace's answer only updates when a run loop turns)."""
    el = ax.attr(ax.system_wide(), "AXFocusedApplication")
    pid = ax.pid_of(el) if ax.is_element(el) else None
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None
    return app or NSWorkspace.sharedWorkspace().frontmostApplication()


def front_pid():
    """The front process as the window server has it now, or None."""
    if _skylight is None:
        return None
    psn, pid = (ctypes.c_uint32 * 2)(), ctypes.c_int32(0)
    if _skylight._SLPSGetFrontProcess(psn) or _hi.GetProcessPID(psn, ctypes.byref(pid)):
        return None
    return pid.value


def in_front(pid):
    """Is this app in front? Two sources, because an open or save panel has its keyboard focus in another process."""
    if front_pid() == pid:
        return True
    f = frontmost()
    return f is not None and f.processIdentifier() == pid


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _activate(app):
    """Bring an app forward. Cooperative activation may refuse a background caller; `open -b` never does."""
    pid = app.processIdentifier()
    app.activateWithOptions_(1 << 1)  # NSApplicationActivateIgnoringOtherApps
    for _ in range(15):
        if in_front(pid):
            return True
        time.sleep(0.03)
    bid = app.bundleIdentifier()
    if bid:
        try:
            subprocess.run(["open", "-b", bid], capture_output=True, timeout=2)
        except (subprocess.TimeoutExpired, OSError):
            return in_front(pid)
    for _ in range(20):
        if in_front(pid):
            return True
        time.sleep(0.03)
    return False


class OnTerminate:
    """While active, SIGTERM and SIGHUP run `cleanup` first and then do what they did before. `cleanup` returns False
    when it is already running further up the stack; the signal then waits for the end of the block."""

    def __init__(self, cleanup):
        self.cleanup, self.old, self.pending = cleanup, {}, None

    def start(self):
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(sig) not in (signal.SIG_IGN, None):
                    self.old[sig] = signal.signal(sig, self._handle)

    def _handle(self, sig, frame):
        if self.cleanup() is False:
            self.pending = sig
            return
        old = self.old.get(sig, signal.SIG_DFL)
        self.stop()
        if callable(old):
            old(sig, frame)
        else:
            os.kill(os.getpid(), sig)

    def stop(self):
        if threading.current_thread() is threading.main_thread():
            for sig, old in self.old.items():
                signal.signal(sig, old)
            self.old = {}
            if self.pending is not None:
                sig, self.pending = self.pending, None
                os.kill(os.getpid(), sig)


class KeyGuard:
    """While a foreground step runs, the user's own keystrokes are held back (a session event tap drops key events
    that come from the keyboard itself, source pid 0; synthetic ones from any process pass) and typed again after
    focus has gone back to their app, so the two never mix. After GUARD_LIMIT the tap ends by itself."""

    def __init__(self):
        self.held = []
        self.tap = None
        self.loop = None
        self.thread = None
        self.stopping = False
        self.expired = False
        self.deadline = 0.0
        self.timer = None

    def _cb(self, proxy, etype, ev, refcon):
        over = self.stopping or time.monotonic() > self.deadline
        if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            if etype == Quartz.kCGEventTapDisabledByTimeout and self.tap is not None and not over:
                Quartz.CGEventTapEnable(self.tap, True)
            return ev
        if over or Quartz.CGEventGetIntegerValueField(ev, Quartz.kCGEventSourceUserData) == MARK:
            return ev
        if Quartz.CGEventGetIntegerValueField(ev, Quartz.kCGEventSourceUnixProcessID) != 0:
            return ev  # posted by some process (ours, or another tool): only the keyboard itself is held
        self.held.append(Quartz.CGEventCreateCopy(ev))
        return None

    def start(self):
        """-> True once the keyboard is held. False when it can't be: no tap, or a password field somewhere has
        secure input on, which hides keystrokes from taps."""
        if _hi is not None and _hi.IsSecureEventInputEnabled():
            return False
        mask = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp) |
                Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged))
        ready = threading.Event()
        self.deadline = time.monotonic() + GUARD_LIMIT

        def run():
            tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                          Quartz.kCGEventTapOptionDefault, mask, self._cb, None)
            if tap is None:
                ready.set()
                return
            src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            self.loop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(self.loop, src, Quartz.kCFRunLoopCommonModes)
            self.tap = tap
            if not self.stopping:  # stop() may have come first when creating the tap was slow
                Quartz.CGEventTapEnable(tap, True)
            ready.set()
            while not self.stopping and time.monotonic() < self.deadline + 1:
                Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.25, False)
            Quartz.CGEventTapEnable(tap, False)
            Quartz.CFMachPortInvalidate(tap)

        self.timer = threading.Timer(GUARD_LIMIT, self._expire)
        self.timer.daemon = True
        self.timer.start()
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        ready.wait(1.0)
        if self.tap is None:
            self.stop()
            return False
        return True

    def _expire(self):
        self.expired = True
        self.stop()

    def stop(self):
        """Remove the tap for good: a tap left enabled with nobody serving it would stall every keystroke."""
        self.stopping = True
        if self.timer is not None:
            self.timer.cancel()
        tap, self.tap = self.tap, None
        if tap is not None:
            Quartz.CGEventTapEnable(tap, False)
            Quartz.CFMachPortInvalidate(tap)
        if self.loop is not None:
            Quartz.CFRunLoopStop(self.loop)
        if self.thread is not None:
            self.thread.join(0.5)

    def finish(self, theirs):
        """End the hold. What was held is typed again, oldest first, as long as `theirs()` says the user's app has the
        keyboard; new keystrokes queue up behind it until the tap is gone. -> (typed, dropped) key presses."""
        typed = dropped = 0
        end = time.monotonic() + 2.0

        def flush():
            nonlocal typed
            while self.held and not self.expired and time.monotonic() < end and theirs():
                ev = self.held.pop(0)
                typed += Quartz.CGEventGetType(ev) == Quartz.kCGEventKeyDown
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, MARK)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
                time.sleep(0.004)

        try:
            flush()
        finally:
            self.stop()
            flush()
            dropped = sum(1 for e in self.held if Quartz.CGEventGetType(e) == Quartz.kCGEventKeyDown)
            self.held = []
        return typed, dropped


class Foreground:
    """with Foreground(pid, window): the app is in front for the block; afterwards the previous app gets focus back
    and the cursor returns to where it was. Entering fails, with everything put back, if the app doesn't come forward.
    The end also comes on an exception, on SIGTERM, and from a timer after HOLD_LIMIT; input after that is refused."""

    def __init__(self, pid, window=None):
        self.pid, self.window = pid, window
        self.prev = None
        self.cursor = None
        self.guard = None
        self.lock = threading.RLock()
        self.done = self.busy = self.timed_out = False
        self.replayed = self.dropped = 0
        self.timer = None
        self.term = OnTerminate(self.release)

    def _name(self, app):
        return str(app.localizedName() or "the app") if app is not None else "the app"

    @property
    def note(self):
        """What became of keystrokes the user typed meanwhile, or ''."""
        out = []
        if self.replayed:
            out.append(f"{self.replayed} keystrokes typed meanwhile were held and replayed")
        if self.dropped:
            out.append(f"{self.dropped} keystrokes typed meanwhile were dropped: "
                       f"{self._name(self.prev)} did not have the keyboard again in time")
        return "; ".join(out)

    def _refuse(self, msg):
        return InputRefused(msg + (f" ({self.note})" if self.note else ""))

    def check(self):
        """Raise unless real input would reach our app now."""
        if self.done:
            raise self._refuse(f"the foreground was given back after {HOLD_LIMIT:g} s; the rest was not sent"
                               if self.timed_out else "the foreground was given back; the rest was not sent")
        if not in_front(self.pid):
            raise self._refuse("the app is no longer in front; the rest was not sent")

    def __enter__(self):
        global _active
        if _active is not None and not _active.done:
            raise InputRefused("another foreground step is still running")
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.pid)
        if app is None:
            raise InputRefused("the app has quit; nothing was sent")
        wait_for_pause()
        try:
            self.term.start()
            self.timer = threading.Timer(HOLD_LIMIT, self._time_out)
            self.timer.daemon = True
            self.timer.start()
            if not os.environ.get("PROVENANCE_CUA_NO_KEYGUARD"):
                self.guard = KeyGuard()
                if not self.guard.start():
                    raise InputRefused("the user's keyboard can't be held back now (a password field may be in use), so "
                                       "nothing was sent (PROVENANCE_CUA_NO_KEYGUARD=1 does it without holding it)")
            self.prev = frontmost()
            self.cursor = cursor()
            self._raise_window()
            if not _activate(app):
                raise InputRefused(f"could not bring {self._name(app)} forward; nothing was sent")
            self._make_key()
            time.sleep(0.06)
            with self.lock:
                self.check()
                _active = self
        except BaseException as e:
            self.release()
            if self.timed_out:  # the timer was first, and we may have come forward after it
                self._give_back()
            self.term.stop()
            if isinstance(e, InputRefused) and self.note and self.note not in str(e):
                raise self._refuse(str(e)) from None
            raise
        return self

    def _raise_window(self):
        if self.window is not None:
            if ax.attr(self.window, "AXMinimized"):
                ax.set_attr(self.window, "AXMinimized", False)
            ax.set_attr(self.window, "AXMain", True)
            ax.perform(self.window, "AXRaise")

    def _make_key(self):
        """Activation brings back whichever window the app had in front last: make ours the key window again."""
        if self.window is None:
            return
        appel = ax.app_element(self.pid)
        for _ in range(10):
            if self.done:
                break
            ax.set_attr(self.window, "AXMain", True)
            ax.set_attr(self.window, "AXFocused", True)
            ax.perform(self.window, "AXRaise")
            time.sleep(0.04)
            if ax.same(ax.attr(appel, "AXFocusedWindow"), self.window):
                break

    def _time_out(self):
        self.timed_out = True
        self.release()

    def _give_back(self):
        """Put the previous app in front again. Not when the user went to a third app meanwhile."""
        if self.prev is None:
            return
        pid = self.prev.processIdentifier()
        if pid == self.pid or in_front(pid):
            return
        if in_front(self.pid) or not _alive(self.pid):
            _activate(self.prev)

    def release(self):
        """Give focus, cursor and keyboard back, once. Any thread. -> False if this very thread is already at it."""
        with self.lock:
            if self.done:
                return True
            if self.busy:
                return False
            self.busy = True
            try:
                time.sleep(0.12)  # let the last events land before focus moves away
                self._give_back()
            finally:
                try:
                    if self.cursor is not None:
                        Quartz.CGWarpMouseCursorPosition(self.cursor)
                        Quartz.CGAssociateMouseAndMouseCursorPosition(True)
                finally:
                    if self.timer is not None:
                        self.timer.cancel()
                    try:
                        if self.guard is not None:
                            prev = self.prev.processIdentifier() if self.prev is not None else None
                            self.replayed, self.dropped = self.guard.finish(lambda: prev is not None and in_front(prev))
                    finally:
                        self.done = True
        return True

    def __exit__(self, *exc):
        global _active
        try:
            self.release()
        finally:
            _active = None
            self.term.stop()
        return False
