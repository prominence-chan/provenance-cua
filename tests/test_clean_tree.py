"""Nothing private in the tracked files (scripts/check_clean.py)."""
import importlib.util
import os

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
spec = importlib.util.spec_from_file_location("check_clean", os.path.join(ROOT, "scripts", "check_clean.py"))
check_clean = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_clean)


@pytest.mark.skipif(not os.path.exists(os.path.join(ROOT, ".git")), reason="not a git checkout")
def test_tracked_files_are_clean():
    assert [(p, *hit) for p, data in check_clean.tracked() for hit in check_clean.scan(data)] == []


# Put together at run time, so this file passes its own check.
@pytest.mark.parametrize("kind,text", [
    ("home path", "/Users" + "/someone/notes.txt"),
    ("home path", "/var" + "/folders/ab/cd"),
    ("email", "someone" + "@mail.test.org"),
    ("token", "ghp_" + "a1" * 18),
    ("token", "sk-" + "ant-" + "x9" * 12),
    ("private key", "-----BEGIN RSA " + "PRIVATE KEY-----"),
    ("secret", "api_key" + ' = "abcd1234efgh"'),
])
def test_finds(kind, text):
    assert (kind, 2) in [h[:2] for h in check_clean.scan(f"ok\nx {text} y\n".encode())]


def test_leaves_ordinary_text_alone():
    ok = "click @x,y or shot#N@x,y in /Users/you/project, noreply@anthropic.com, someone@example.com"
    assert check_clean.scan(ok.encode()) == []
    assert check_clean.scan(b"\x89PNG\0\0")[0][0] == "binary file"
    assert check_clean.scan(b"by Some Name", ["some name"])[0][0] == "word"
