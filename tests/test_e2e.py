"""Drives real apps. Opt in: PROVENANCE_CUA_E2E=1 pytest tests/test_e2e.py (needs Accessibility; uses only
Calculator and a temp folder in Finder, and quits/closes what it opened)."""
import os
import shutil
import subprocess
import tempfile
import time

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
CLI = os.path.join(ROOT, "bin", "provenance-cua")
pytestmark = [pytest.mark.mac, pytest.mark.skipif(os.environ.get("PROVENANCE_CUA_E2E") != "1", reason="set PROVENANCE_CUA_E2E=1")]


def run(*args):
    r = subprocess.run([CLI, "--session", "e2e", *args], capture_output=True, text=True, timeout=60)
    return r.stdout.strip(), r.returncode


def front():
    return subprocess.run(["osascript", "-e", 'tell application "System Events" to get name of first process whose frontmost is true'],
                          capture_output=True, text=True).stdout.strip()


def test_calculator_in_the_background():
    before = front()
    out, code = run("open", "Calculator")
    assert code == 0 and "buttons:" in out
    out, code = run("batch", "click find=all clear", "click find=7", "click find=multiply", "click find=6", "click find=equals")
    assert code == 0 and "42" in out, out
    assert front() == before  # nothing came forward
    out, _ = run("click", "find=equals")
    assert "no change" in out or "42" in out
    out, _ = run("find", "multiply")
    assert out.startswith("e") and "Multiply" in out
    subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'])


def test_finder_rename_in_the_background():
    d = tempfile.mkdtemp(prefix="pcua-e2e-", dir="/tmp")
    open(os.path.join(d, "draft.txt"), "w").write("x")
    try:
        before = front()
        out, code = run("open", d)
        assert code == 0 and "draft.txt" in out
        out, code = run("batch", "click find=draft", "press Enter", "type renamed", "press Enter")
        assert code == 0, out
        time.sleep(0.5)
        assert os.path.exists(os.path.join(d, "renamed.txt")), os.listdir(d)
        assert front() == before
    finally:
        name = os.path.basename(d)
        subprocess.run(["osascript", "-e", f'tell application "Finder" to close (every window whose name is "{name}")'])
        shutil.rmtree(d, ignore_errors=True)


def test_text_grep_and_ocr():
    run("open", "Calculator")
    run("batch", "click find=all clear", "click find=1", "click find=2", "click find=3")
    out, _ = run("text", "--grep", "123")
    assert "123" in out
    out, code = run("find", "--ocr", "123")
    assert code == 0 and "xy=" in out
    subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'])
