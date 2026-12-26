#!/usr/bin/env python3
"""Token benchmark: five everyday Mac tasks, measured as the text an agent reads back from the tool.

  provenance-cua   run for real through the CLI (warm daemon, fresh session per task); background unless a step
                   says --foreground. "background" = no foreground step and the task's app never came forward.
  stock axline     the real stock axline MCP server (installed separately, outside this repo; never imported),
                   driven through its own observe/act tools with refs read from its own replies. It brings the
                   app forward and uses real input (that is how it is built); the user's keystrokes are held back
                   meanwhile and the previously front app is restored after each task.
  naive loop       one full-screen screenshot per action (+1 to start), at Claude's image-token rate.

Only temp dirs under /tmp/pcua-bench are touched; System Settings is only read.
usage: STOCK_AXLINE_DIR=/path/to/axline STOCK_AXLINE_BIN=/path/to/axline-mac python3 bench/run.py [task ids]
       (no STOCK_AXLINE_DIR: the stock column is skipped). Then: python3 bench/tokens.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
CLI = os.path.join(ROOT, "bin", "provenance-cua")
TMP = "/tmp/pcua-bench"
OUT = os.path.join(ROOT, "bench", "out")


def sh(*a, **kw):
    kw.setdefault("timeout", 60)
    try:
        return subprocess.run(list(a), capture_output=True, text=True, **kw)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(list(a), 124, "", "timed out")


def running(app):
    """Checked outside AppleScript: `tell application "X"` launches X while the script compiles."""
    return sh("pgrep", "-x", app).returncode == 0


def front():
    return sh("osascript", "-e", 'tell application "System Events" to get name of first process whose frontmost is true').stdout.strip()


def quit_app(app):
    if running(app):
        sh("osascript", "-e", f'tell application "{app}" to quit', timeout=15)


def close_bench_docs():
    """TextEdit documents this benchmark made (Untitled…, pcua-note): closed without saving (through
    provenance-cua itself, in the background), then TextEdit quits if nothing else is open in it. AppleScript is
    avoided here: a TextEdit stuck on a save prompt never answers it."""
    if not running("TextEdit"):
        return
    c = [CLI, "--session", "cleanup"]
    for _ in range(6):
        rows = [l for l in sh(*c, "windows").stdout.splitlines() if " TextEdit " in l]
        ours = [l for l in rows if re.search(r'TextEdit "(Untitled|pcua-note|save|Save)', l)]
        if not ours:
            break
        wid = ours[0].split()[0]
        sh(*c, "focus", wid)
        for _ in range(3):  # sheets first (go-to folder, save): their cancel/close buttons
            out = sh(*c, "snapshot", "-i").stdout
            if "· sheet" not in out:
                break
            sh(*c, "click", "find=cancel")
        out = sh(*c, "press", "cmd+w").stdout + sh(*c, "snapshot", "-i").stdout
        if re.search(r'button "Delete"', out):
            sh(*c, "click", "find=delete")
        time.sleep(0.5)
    if not [l for l in sh(*c, "windows").stdout.splitlines() if " TextEdit " in l]:
        sh("osascript", "-e", 'tell application "TextEdit" to quit', timeout=15)
    time.sleep(0.5)


def close_finder(name):
    for _ in range(6):  # one at a time: Finder refuses "close every window whose name is …" with some windows open
        if name not in sh("osascript", "-e", 'tell application "Finder" to get name of every Finder window').stdout.strip().split(", "):
            return
        sh("osascript", "-e", f'tell application "Finder" to close Finder window "{name}"')
        time.sleep(0.3)


def activate(app):
    if app:
        sh("osascript", "-e", f'tell application "{app}" to activate')


def key_idle():
    import Quartz
    st = Quartz.kCGEventSourceStateHIDSystemState
    return min(Quartz.CGEventSourceSecondsSinceLastEventType(st, Quartz.kCGEventKeyDown),
               Quartz.CGEventSourceSecondsSinceLastEventType(st, Quartz.kCGEventFlagsChanged))


def polite(need=4.0, at_most=90):
    """Before anything that takes the foreground: wait (bounded) until the user hasn't typed for a few seconds."""
    end = time.time() + at_most
    while key_idle() < need and time.time() < end:
        time.sleep(0.5)


def fresh_dir(name, files=()):
    d = os.path.join(TMP, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for f, body in files:
        with open(os.path.join(d, f), "w") as fh:
            fh.write(body)
    return d


# ------------------------------------------------------------------------------------------- stock axline

class Stock:
    """The stock axline MCP server, spoken to over stdio."""

    def __init__(self, d, binary):
        env = {**os.environ, "AXLINE_MAC_BIN": binary, "AXLINE_OVERLAY": "0", "AXLINE_SHELL_ENV": "0"}
        self.p = subprocess.Popen(["bun", os.path.join(d, "core/src/mcp.ts")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "bench", "version": "0"}})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.p.stdin.flush()
        self.replies = []

    def rpc(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("stock axline exited")
            m = json.loads(line)
            if m.get("id") == self.n:
                return m

    def act(self, **a):
        r = self.rpc("tools/call", {"name": "act", "arguments": a})
        t = "\n".join(c.get("text", "") for c in r["result"]["content"])
        self.replies.append(t)
        return t

    def observe(self, app=None):
        r = self.rpc("tools/call", {"name": "observe", "arguments": {"app": app} if app else {}})
        t = "\n".join(c.get("text", "") for c in r["result"]["content"])
        self.replies.append(t)
        return t

    def close(self):
        self.p.kill()


def ref(text, pattern, role=None):
    """The ref of the last screen line whose label matches `pattern` (and role)."""
    hit = None
    for m in re.finditer(r'^(e\d+) (\w+) "([^"]*)"', text, re.M):
        if (role is None or m.group(2) == role) and re.search(pattern, m.group(3), re.I):
            hit = m.group(1)
    if hit is None:
        raise RuntimeError(f"stock: no element like {pattern!r} ({role})")
    return hit


def stock_calculator(s):
    t = s.act(action="open_app", name="Calculator")
    keys = [ref(t, r"^(All Clear|Clear)$", "Button")] + [ref(t, f"^{k}$", "Button") for k in ["7", "8", "9", "Multiply", "3", "6", "Equals"]]
    s.act(action="press", ref=keys[0], then=[{"action": "press", "ref": k} for k in keys[1:]])


def stock_finder_rename(s):
    t = s.act(action="open_url", url=f"file://{TMP}/finder/")
    s.act(action="press", ref=ref(t, "draft-notes"), then=[{"action": "key", "key": "return"},
                                                          {"action": "type", "text": "final-notes"}, {"action": "key", "key": "return"}])


def stock_new_folder(s):
    s.act(action="open_url", url=f"file://{TMP}/folder/")
    s.act(action="key", key="cmd+shift+n", then=[{"action": "type", "text": "Invoices 2026"}, {"action": "key", "key": "return"}])


def stock_textedit(s):
    s.act(action="open_app", name="TextEdit")
    s.act(action="key", key="cmd+n")
    s.act(action="type", text="Hello from provenance-cua")
    s.act(action="key", key="cmd+s")  # the name field comes up focused with "Untitled" selected
    t = s.act(action="type", text="pcua-note", then=[{"action": "key", "key": "cmd+shift+g"}])
    if not re.search(r"^e\d+ TextField ", t, re.M) or '"Go to' not in t and "/" not in t.split("TextField", 1)[-1][:80]:
        t = s.observe()  # the go-to sheet isn't in the reply: look again, as an agent would
    # The go-to field may come up pre-filled: replace its value rather than insert.
    t = s.act(action="set_value", ref=ref(t, ".*", "TextField"), text=f"{TMP}/textedit", then=[{"action": "key", "key": "return"}])
    s.act(action="press", ref=ref(t, "^Save$", "Button"))
    s.act(action="key", key="cmd+w")


def stock_settings(s):
    t = s.act(action="open_app", name="System Settings")
    r = ref(t, "^Appearance$")
    t2 = s.act(action="press", ref=r)
    if not re.search(r'"(Auto|Light|Dark)"', t2):  # selecting the row didn't switch panes: what an agent tries next
        s.act(action="open", ref=r)


# ------------------------------------------------------------------------------------------- tasks

def pcua(*argv):
    return list(argv)


TASKS = [
    {"id": "calculator", "title": "Calculator: compute 789 × 36", "app": "Calculator", "naive": 2,
     "setup": lambda: (sh(CLI, "--session", "setup", "open", "Calculator", "--no-snap"), sh(CLI, "--session", "setup", "click", "find=clear")),
     "steps": [pcua("open", "Calculator"),
               pcua("batch", "click find=all clear", "click find=7", "click find=8", "click find=9", "click find=multiply",
                    "click find=3", "click find=6", "click find=equals")],
     "verify": lambda outs: "28,404" in outs[-1] or "28404" in outs[-1],
     "stock": stock_calculator, "stock_verify": lambda r: "28,404" in r[-1] or "28404" in r[-1],
     "cleanup": lambda: quit_app("Calculator")},
    {"id": "finder-rename", "title": "Finder: rename a file in a temp folder", "app": "Finder", "naive": 5,
     "setup": lambda: fresh_dir("finder", [("draft-notes.txt", "hi\n"), ("other.txt", "x\n")]),
     "steps": [pcua("open", f"{TMP}/finder"), pcua("batch", "click find=draft-notes", "press Enter", "type final-notes", "press Enter")],
     "verify": lambda outs: os.path.exists(f"{TMP}/finder/final-notes.txt"),
     "stock": stock_finder_rename, "stock_verify": lambda r: os.path.exists(f"{TMP}/finder/final-notes.txt"),
     "cleanup": lambda: close_finder("finder")},
    {"id": "finder-new-folder", "title": "Finder: new folder with a name", "app": "Finder", "naive": 4,
     "setup": lambda: fresh_dir("folder"),
     "steps": [pcua("open", f"{TMP}/folder"), pcua("batch", "--foreground", "press cmd+shift+n", "type 'Invoices 2026'", "press Enter")],
     "verify": lambda outs: os.path.isdir(f"{TMP}/folder/Invoices 2026"),
     "stock": stock_new_folder, "stock_verify": lambda r: os.path.isdir(f"{TMP}/folder/Invoices 2026"),
     "cleanup": lambda: close_finder("folder")},
    {"id": "textedit-save", "title": "TextEdit: type text, save to a temp folder", "app": "TextEdit", "naive": 10,
     "setup": lambda: (close_bench_docs(), time.sleep(1.0), fresh_dir("textedit")),
     "steps": [pcua("open", "TextEdit"), pcua("press", "cmd+n"), pcua("type", "Hello from provenance-cua"),
               pcua("batch", "--foreground", "press cmd+s", "type 'find=save as' pcua-note", "press cmd+shift+g",
                    f"type 'find=go to' {TMP}/textedit", "press Enter", "click find=save button"),
               pcua("press", "cmd+w")],
     "verify": lambda outs: os.path.exists(f"{TMP}/textedit/pcua-note.rtf"),
     "stock": stock_textedit, "stock_verify": lambda r: os.path.exists(f"{TMP}/textedit/pcua-note.rtf"),
     "cleanup": close_bench_docs},
    {"id": "settings-read", "title": "System Settings: read the Appearance mode (read-only)", "app": "System Settings", "naive": 2,
     # Start from another pane (navigation only, nothing is changed), as a person would find it.
     "setup": lambda: (sh("open", "-g", "x-apple.systempreferences:com.apple.Date-Time-Settings.extension"), time.sleep(2.5)),
     "steps": [pcua("open", "System Settings"), pcua("click", "find=appearance")],
     "verify": lambda outs: bool(re.search(r"(Auto|Light|Dark) \[selected\]", "\n".join(outs))),
     "stock": stock_settings, "stock_verify": lambda r: bool(re.search(r'"(Auto|Light|Dark)".*selected', "\n".join(r))),
     "cleanup": lambda: quit_app("System Settings")},
]


def run_pcua(t):
    t["setup"]()
    sh(CLI, "stop")
    outs, fg, came_forward = [], False, False
    t0 = time.time()
    for argv in t["steps"]:
        if "--foreground" in argv:
            fg = True
        r = sh(CLI, "--session", "bench", *argv, timeout=180)
        outs.append(r.stdout.rstrip())
        if "--foreground" not in argv and front() == t["app"]:
            came_forward = True
    secs = time.time() - t0
    ok = bool(t["verify"](outs))
    return {"ok": ok, "background": not fg and not came_forward, "foreground_steps": fg, "came_forward": came_forward,
            "calls": len(outs), "seconds": round(secs, 1), "texts": outs,
            "visions": sum(len(re.findall(r"^vision \(", o, re.M)) for o in outs)}


def run_stock(t, d, binary):
    from provenance_cua.input import KeyGuard
    t["setup"]()
    polite()
    before = front()
    s = Stock(d, binary)
    guard = KeyGuard()  # holds only real keyboard events: stock's synthetic input passes
    guard.start()
    t0 = time.time()
    err = ""
    try:
        t["stock"](s)
    except Exception as e:
        err = str(e)
    finally:
        secs = time.time() - t0
        replies = s.replies
        s.close()
        activate(before)
        time.sleep(0.3)
        guard.stop()
        guard.replay()
    ok = not err and bool(t["stock_verify"](replies))
    return {"ok": ok, "error": err, "background": False, "calls": len(replies), "seconds": round(secs, 1), "texts": replies}


def main():
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    stock_dir, stock_bin = os.environ.get("STOCK_AXLINE_DIR"), os.environ.get("STOCK_AXLINE_BIN")
    os.makedirs(OUT, exist_ok=True)
    import Quartz
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    screen = {"w": int(b.size.width), "h": int(b.size.height)}
    rows = []
    for t in TASKS:
        if only and t["id"] not in only:
            continue
        if any("--foreground" in st for st in t["steps"]):
            polite()
        p = run_pcua(t)
        t["cleanup"]()
        time.sleep(0.8)
        row = {"id": t["id"], "title": t["title"], "naive_actions": t["naive"], "pcua": p}
        msg = f"{t['id']}: pcua {'ok' if p['ok'] else 'FAILED'} · {'background' if p['background'] else 'foreground steps'} · {sum(map(len, p['texts']))} chars · {p['seconds']} s"
        if stock_dir and stock_bin:
            st = run_stock(t, stock_dir, stock_bin)
            t["cleanup"]()
            time.sleep(0.8)
            row["stock"] = st
            msg += f" | stock {'ok' if st['ok'] else 'FAILED ' + st['error']} · {sum(map(len, st['texts']))} chars · {st['seconds']} s"
        print(msg, flush=True)
        rows.append(row)
    sh(CLI, "stop")
    with open(os.path.join(OUT, "raw.json"), "w") as f:
        json.dump({"screen": screen, "rows": rows}, f, indent=1)
    print("raw outputs: bench/out/raw.json (holds screen text: keep it local). Next: python3 bench/tokens.py")


if __name__ == "__main__":
    main()
