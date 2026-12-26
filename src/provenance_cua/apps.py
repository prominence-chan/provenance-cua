"""Apps and windows: finding a running app by name or bundle id, listing windows, matching an accessibility window
to its window-server number, opening apps/files/URLs without bringing them forward."""
import os
import subprocess
import time

import Quartz
from AppKit import NSRunningApplication, NSWorkspace

from . import ax


def running():
    return list(NSWorkspace.sharedWorkspace().runningApplications())


def regular_apps():
    return [a for a in running() if a.activationPolicy() == 0]


def name_of(app):
    return str(app.localizedName() or app.bundleIdentifier() or app.processIdentifier())


def find_app(name):
    """Running app by pid:N, exact name, bundle id, then case-insensitive name prefix. None if not running."""
    if not name:
        return None
    if name.startswith("pid:") and name[4:].isdigit():
        return by_pid(int(name[4:]))
    apps = running()
    low = name.lower().removesuffix(".app")
    for test in (lambda a: (a.localizedName() or "").lower() == low,
                 lambda a: (a.bundleIdentifier() or "").lower() == low,
                 lambda a: a.activationPolicy() == 0 and (a.localizedName() or "").lower().startswith(low)):
        hits = [a for a in apps if test(a)]
        if hits:
            hits.sort(key=lambda a: a.activationPolicy())
            return hits[0]
    return None


def by_pid(pid):
    return NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)


def denied(app):
    """Apps listed in PROVENANCE_CUA_DENY_APPS are never read or driven."""
    deny = [x.strip().lower() for x in os.environ.get("PROVENANCE_CUA_DENY_APPS", "").split(",") if x.strip()]
    n = (app.localizedName() or "").lower(), (app.bundleIdentifier() or "").lower()
    return any(d in n for d in deny)


def cg_windows(pid=None, onscreen=True):
    opt = (Quartz.kCGWindowListOptionOnScreenOnly if onscreen else Quartz.kCGWindowListOptionAll) | \
        Quartz.kCGWindowListExcludeDesktopElements
    out = []
    for i in Quartz.CGWindowListCopyWindowInfo(opt, Quartz.kCGNullWindowID) or []:
        if pid is not None and i.get("kCGWindowOwnerPID") != pid:
            continue
        b = i.get("kCGWindowBounds") or {}
        out.append({"wid": int(i["kCGWindowNumber"]), "pid": int(i.get("kCGWindowOwnerPID", 0)),
                    "layer": int(i.get("kCGWindowLayer", 0)), "title": i.get("kCGWindowName") or "",
                    "frame": (b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0)),
                    "onscreen": bool(i.get("kCGWindowIsOnscreen")), "alpha": i.get("kCGWindowAlpha", 1)})
    return out


def _close(a, b, tol=3):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def window_id(pid, frame):
    """The window-server number of the window with this frame (points)."""
    if not frame:
        return None
    for w in cg_windows(pid, onscreen=False):
        if _close(w["frame"], frame):
            return w["wid"]
    return None


def ax_windows(pid):
    return [w for w in (ax.attr(ax.app_element(pid), "AXWindows") or []) if ax.is_element(w)]


def main_window(pid):
    """The window an app would act on: focused, else main, else the first standard one."""
    el = ax.app_element(pid)
    for a in ("AXFocusedWindow", "AXMainWindow"):
        w = ax.attr(el, a)
        if ax.is_element(w):
            return w
    ws = ax_windows(pid)
    return ws[0] if ws else None


def list_windows():
    """Every window of every regular app: on-screen ones front to back, then minimized ones."""
    front = NSWorkspace.sharedWorkspace().frontmostApplication()
    fpid = front.processIdentifier() if front else None
    rows, seen = [], set()
    cache = {}

    def axw(pid):
        if pid not in cache:
            got = []
            for w in ax_windows(pid):
                v = ax.attrs(w, ["AXTitle", "AXPosition", "AXSize", "AXMinimized", "AXSubrole"])
                f = (v["AXPosition"] + v["AXSize"]) if v["AXPosition"] and v["AXSize"] else None
                got.append((w, v["AXTitle"] or "", f, bool(v["AXMinimized"])))
            cache[pid] = got
        return cache[pid]

    for w in cg_windows():
        if w["layer"] != 0 or w["frame"][2] < 60 or w["frame"][3] < 40 or not w["alpha"]:
            continue
        app = by_pid(w["pid"])
        if app is None or app.activationPolicy() != 0 or w["pid"] == os.getpid() or denied(app):
            continue
        hit = next((x for x in axw(w["pid"]) if x[2] and _close(x[2], w["frame"])), None)
        title = hit[1] if hit else w["title"]
        if hit is None and not title:
            continue
        seen.add((w["pid"], title))
        rows.append({"id": f"w{w['wid']}", "app": name_of(app), "pid": w["pid"], "title": title,
                     "front": w["pid"] == fpid and not any(r["pid"] == fpid for r in rows)})
    for app in regular_apps():
        if denied(app):
            continue
        for (_, title, _, mini) in axw(app.processIdentifier()):
            if mini and (app.processIdentifier(), title) not in seen:
                rows.append({"id": "", "app": name_of(app), "pid": app.processIdentifier(), "title": title,
                             "minimized": True})
    return rows


def ax_window_for_wid(pid, wid):
    for w in cg_windows(pid, onscreen=False):
        if w["wid"] == wid:
            for aw in ax_windows(pid):
                if _close(ax.frame(aw) or (0, 0, 0, 0), w["frame"]):
                    return aw
    return None


def launch(target, fg=False):
    """Open an app (name / bundle id / .app path), a file or folder, or a URL. Background unless fg.
    Returns (app pid or None, what was opened)."""
    flag = [] if fg else ["-g"]
    t = os.path.expanduser(target)
    if "://" in t or t.startswith(("mailto:", "x-apple")):
        r = subprocess.run(["open", *flag, t], capture_output=True, text=True, timeout=20)
        return None, r.stderr.strip()
    if os.path.exists(t) and not t.rstrip("/").endswith(".app"):
        r = subprocess.run(["open", *flag, t], capture_output=True, text=True, timeout=20)
        return None, r.stderr.strip()
    if t.rstrip("/").endswith(".app") or "/" in t:
        r = subprocess.run(["open", *flag, "-a", t], capture_output=True, text=True, timeout=20)
    elif "." in t and " " not in t and t.count(".") >= 2:
        r = subprocess.run(["open", *flag, "-b", t], capture_output=True, text=True, timeout=20)
    else:
        r = subprocess.run(["open", *flag, "-a", t], capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        return None, (r.stderr.strip() or f"could not open {target}")
    for _ in range(60):
        a = find_app(os.path.basename(t).removesuffix(".app"))
        if a is not None:
            return a.processIdentifier(), ""
        time.sleep(0.1)
    return None, ""
