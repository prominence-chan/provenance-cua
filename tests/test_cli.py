import os
import subprocess
import sys
import tempfile

import pytest

from provenance_cua import __version__, cli

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_no_args_prints_short_help_without_a_daemon():
    r = subprocess.run([os.path.join(ROOT, "bin", "provenance-cua")], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0
    assert r.stdout.startswith("provenance-cua: text-first")
    assert len(r.stdout) < 1300  # short


def test_help_word_filters_the_reference():
    from provenance_cua.help import help_for
    assert "--until" in help_for("scroll")
    assert len(help_for("all")) > len(help_for(""))


def test_skill_file_is_shipped_and_short():
    p = os.path.join(ROOT, "skills", "provenance-cua", "SKILL.md")
    s = open(p).read()
    assert s.startswith("---\nname: provenance-cua")
    assert len(s) < 4500
    assert open(os.path.join(ROOT, "src", "provenance_cua", "SKILL.md")).read() == s


def test_skill_prints_the_packaged_file():
    out, code = cli.run(["skill"])
    path, _ = cli.run(["skill", "--path"])
    assert code == 0 and out + "\n" == open(path).read()
    assert os.path.samefile(path, os.path.join(ROOT, "src", "provenance_cua", "SKILL.md"))
    assert cli.run(["skill", "--nope"])[1] == 2


def test_version():
    assert cli.run(["--version"]) == (f"provenance-cua {__version__}", 0)
    pyproject = open(os.path.join(ROOT, "pyproject.toml")).read()
    assert 'dynamic = ["version"]' in pyproject  # __version__ is the only copy


@pytest.fixture
def no_daemon(monkeypatch):
    with tempfile.TemporaryDirectory(dir="/tmp") as d:  # tmp_path is too long for a unix socket
        monkeypatch.setattr(cli, "HOME", d)
        monkeypatch.setattr(cli, "SOCK", os.path.join(d, "s"))
        yield d


@pytest.mark.parametrize("argv", [["status"], ["mcp"]])
def test_other_systems_get_a_plain_error(argv, no_daemon, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(SystemExit, match="only runs on macOS"):
        cli.run(argv)


@pytest.mark.parametrize("argv", [["status"], ["mcp"]])
def test_missing_pyobjc_is_named(argv, no_daemon, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(cli, "NEEDS", ("json", "no_such_framework"))
    with pytest.raises(SystemExit, match="lacks no_such_framework"):
        cli.run(argv)


def test_a_daemon_that_dies_is_reported_at_once_with_its_log(no_daemon, monkeypatch):
    monkeypatch.setattr(cli, "_check", lambda: None)
    monkeypatch.setattr(cli, "DAEMON", "raise SystemExit('boom')")
    monkeypatch.setattr(cli, "START_TIMEOUT", 20)
    t = cli.time.monotonic()
    with pytest.raises(SystemExit, match="did not start"):
        cli.run(["status"])
    assert cli.time.monotonic() - t < 10
    assert "boom" in open(os.path.join(no_daemon, "daemon.log")).read()


def test_a_slow_first_start_is_waited_for(no_daemon, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(cli, "_check", lambda: None)
    monkeypatch.setattr(cli.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cli.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: type("P", (), {"poll": lambda self: None})())
    monkeypatch.setattr(cli.os.path, "exists", lambda p: clock[0] > 12)
    monkeypatch.setattr(cli, "_send", lambda argv, session, timeout=0: {"out": "up", "code": 0})
    assert cli._start()["out"] == "up"


@pytest.mark.parametrize("start", ["daemon", "bin"])
def test_modules_in_the_current_directory_are_not_loaded(start, tmp_path):
    (tmp_path / "json.py").write_text("raise SystemExit('planted json.py ran')")
    src = os.path.abspath(os.path.join(ROOT, "src"))
    if start == "daemon":
        code = cli.DAEMON.replace("serve; serve()", "json")
        cmd = [sys.executable, "-c", code]
    else:
        cmd = [os.path.abspath(os.path.join(ROOT, "bin", "provenance-cua")), "--version"]
    r = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, timeout=20,
                       env={**os.environ, "PYTHONPATH": src, "PROVENANCE_CUA_PYTHON": sys.executable})
    assert r.returncode == 0, r.stderr
