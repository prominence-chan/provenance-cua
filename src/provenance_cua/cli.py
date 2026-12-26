"""`provenance-cua`: a thin client. No arguments prints the short help without starting anything; every other
command is one round trip to the daemon (started on demand). Only the standard library is imported here."""
import json
import os
import socket
import subprocess
import sys
import time

from . import __version__
from .daemon import HOME, SOCK
from .help import help_for

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "SKILL.md")
NEEDS = ("ApplicationServices", "Quartz", "AppKit", "ScreenCaptureKit", "Vision", "PIL")
START_TIMEOUT = 30
# Not `-m`: that puts the current directory on sys.path, so a json.py lying there would run inside the daemon.
DAEMON = "import sys; del sys.path[0]; from provenance_cua.daemon import serve; serve()"


def _send(argv, session, timeout=120):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(SOCK)
    with s:
        s.sendall(json.dumps({"argv": argv, "session": session}).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    if not buf:
        raise ConnectionRefusedError("daemon went away")
    return json.loads(buf)


def _check():
    """Say what is wrong with the platform or the install before a daemon or MCP server dies on an import."""
    if sys.platform != "darwin":
        raise SystemExit(f"error: provenance-cua only runs on macOS (this is {sys.platform})")
    from importlib.util import find_spec
    missing = [m for m in NEEDS if find_spec(m) is None]
    if missing:
        raise SystemExit(f"error: this Python lacks {', '.join(missing)} ({sys.executable}). Reinstall provenance-cua, "
                         "or from a checkout: python3 -m pip install -e . (PROVENANCE_CUA_PYTHON picks the interpreter "
                         "for bin/provenance-cua)")


def _start():
    _check()
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    log = open(os.path.join(HOME, "daemon.log"), "ab")
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.pathsep.join([src, *filter(None, [os.environ.get("PYTHONPATH")])])
    proc = subprocess.Popen([sys.executable, "-c", DAEMON], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                            start_new_session=True, env={**os.environ, "PYTHONPATH": path})
    end = time.monotonic() + START_TIMEOUT  # the first start after an install took 3-4 s here
    while time.monotonic() < end and proc.poll() is None:
        if os.path.exists(SOCK):
            try:
                return _send(["status"], "default", timeout=10)
            except OSError:
                pass
        time.sleep(0.05)
    raise SystemExit(f"error: the provenance-cua daemon did not start (see {log.name})")


def run(argv):
    session = os.environ.get("PROVENANCE_CUA_SESSION", "default")
    if "--session" in argv:
        i = argv.index("--session")
        if i + 1 < len(argv):
            session = argv[i + 1]
            argv = argv[:i] + argv[i + 2:]
    if not argv:
        return help_for(""), 0
    if argv[0] in ("help", "-h", "--help"):
        return help_for(argv[1] if len(argv) > 1 else "all"), 0
    if argv[0] in ("version", "-V", "--version"):
        return f"provenance-cua {__version__}", 0
    if argv[0] == "skill":
        if argv[1:] == ["--path"]:
            return SKILL, 0
        if argv[1:]:
            return "error: skill [--path]", 2
        with open(SKILL, encoding="utf-8") as f:
            return f.read().rstrip("\n"), 0
    if argv[0] == "mcp":
        _check()
        from .mcp import serve
        serve()
        return "", 0
    if argv[0] == "batch" and argv[1:2] == ["-"]:
        argv = ["batch"] + [l.strip() for l in sys.stdin if l.strip()] + argv[2:]
    if argv[0] == "stop":
        if not os.path.exists(SOCK):
            return "not running", 0
        try:
            r = _send(argv, session, timeout=10)
        except OSError:
            return "not running", 0
        return r["out"], r["code"]
    try:
        r = _send(argv, session)
    except (FileNotFoundError, ConnectionRefusedError):
        _start()
        r = _send(argv, session)
    return r["out"], r["code"]


def entry():
    out, code = run(sys.argv[1:])
    if out:
        print(out)
    sys.exit(code)


if __name__ == "__main__":
    entry()
