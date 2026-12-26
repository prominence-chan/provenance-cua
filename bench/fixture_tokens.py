#!/usr/bin/env python3
"""Tokens an agent reads per task on the off-screen fixture app (tests/fixture/app.py), plus the fixed costs.
Nothing on screen is touched. Compare two checkouts with --src:

    python bench/fixture_tokens.py [--src other/checkout/src] [--show] [--json out.json]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("--src", default=os.path.join(HERE, "..", "src"))
ap.add_argument("--show", action="store_true", help="print the replies")
ap.add_argument("--json")
A = ap.parse_args()
sys.path.insert(0, os.path.abspath(A.src))

from provenance_cua import mcp  # noqa: E402
from provenance_cua.engine import Engine  # noqa: E402

try:
    import tiktoken
    _enc = tiktoken.get_encoding("cl100k_base")
    tok = lambda s: len(_enc.encode(s))  # noqa: E731
except Exception:
    tok = lambda s: len(s) // 4  # noqa: E731

# (task, scene, steps). Each task gets a new session; FOCUS stands for `focus pid:N`.
FOCUS = ["focus"]
TASKS = [
    ("look at the window", "main", [FOCUS]),
    ("press a button", "main", [FOCUS, ["click", "find=save"]]),
    ("sheet: open, answer", "main", [FOCUS, ["click", "text=Open Sheet"], ["press", "Enter"]]),
    ("sheet twice", "main", [FOCUS, ["click", "text=Open Sheet"], ["press", "Escape"], ["click", "text=Open Sheet"],
                             ["click", "text=Discard"]]),
    ("fill a form", "main", [FOCUS, ["type", "text=Name", "Ada"], ["select", "text=Size", "Large"],
                             ["check", "text=Bold"], ["type", "text=Notes", "a longer note " * 12]]),
    ("form as one batch", "main", [FOCUS, ["batch", "type text=Name Bob", "select text=Size Small",
                                           "uncheck text=Bold", "click text=Save"]]),
    ("a button that does nothing", "main", [FOCUS, ["click", "text=Silent"], ["click", "text=Silent"]]),
    ("ambiguous, then a row", "main", [FOCUS, ["click", "find=delete"], ["click", "find=item 003"]]),
    ("find and read", "main", [FOCUS, ["find", "volume"], ["text", "--grep", "line"]]),
    ("scroll the table", "main", [FOCUS, ["scroll", "down"], ["scroll", "top"]]),
    ("snapshots", "main", [["snapshot"], ["snapshot", "--compact"], ["snapshot", "-i"]]),
    ("dense: look", "dense", [FOCUS]),
    ("dense: press two", "dense", [FOCUS, ["click", "text=Tool 77"], ["click", "text=Tool 3"]]),
    ("dense: compact, find", "dense", [["snapshot", "--compact"], ["find", "tool 12"]]),
]


class App:
    def __init__(self, scene, tmp):
        log = os.path.join(tmp, scene + ".jsonl")
        self.proc = subprocess.Popen([sys.executable, os.path.join(HERE, "..", "tests", "fixture", "app.py"), "--log", log,
                                      "--life", "120", "--scene", scene, "--rows", "40"])
        end = time.monotonic() + 10
        while time.monotonic() < end and not (os.path.exists(log) and os.path.getsize(log)):
            time.sleep(0.05)
        self.target = f"pid:{self.proc.pid}"

    def close(self):
        self.proc.terminate()
        self.proc.wait(5)


def main():
    rows = []
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        live = {s: App(s, tmp) for s in ("main", "dense")}
        try:
            eng = Engine()
            for name, scene, steps in TASKS:
                replies, codes = [], []
                for st in steps:
                    argv = ["focus", live[scene].target] if st == FOCUS else [*st, "--app", live[scene].target]
                    out, code = eng.run(argv, session=name)
                    replies.append(out)
                    codes.append(code)
                    if A.show:
                        print(f"--- {name}: {' '.join(argv)} -> {code} ({tok(out)})\n{out}")
                rows.append({"task": name, "steps": [tok(r) for r in replies], "tokens": sum(map(tok, replies)),
                             "codes": codes})
        finally:
            for a in live.values():
                a.close()
    skill = open(os.path.join(os.path.abspath(A.src), "provenance_cua", "SKILL.md")).read()
    fixed = {"mcp tools": tok(json.dumps(mcp.TOOLS)), "SKILL.md": tok(skill)}
    print("| task | tokens | per reply | exit codes |\n|---|---|---|---|")
    for r in rows:
        print(f"| {r['task']} | {r['tokens']} | {' + '.join(map(str, r['steps']))} | {' '.join(map(str, r['codes']))} |")
    print(f"| **total** | **{sum(r['tokens'] for r in rows)}** | | |")
    for k, v in fixed.items():
        print(f"| fixed: {k} | {v} | | |")
    if A.json:
        with open(A.json, "w") as f:
            json.dump({"rows": rows, "fixed": fixed}, f, indent=1)


main()
