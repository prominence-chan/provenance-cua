"""MCP server over stdio (newline-delimited JSON-RPC 2.0), no SDK needed. Two tools keep the fixed cost small:
`desktop` runs one command line, `desktop_batch` several steps with one diff. Pictures (screenshot, view) come
back as image content; everything else is text."""
import base64
import json
import re
import shlex
import sys
import threading

from . import __version__
from .help import SHORT

PROTOCOL = "2024-11-05"
TOOLS = [
    {"name": "desktop",
     "description": "Control a Mac app in the background through its accessibility tree. One provenance-cua command "
                    "line, e.g. `open Calculator`, `snapshot -i`, `click e12`, `click find=save`, `type e5 'hi' --submit`, "
                    "`press cmd+s`, `text --grep total`, `find --ocr \"Total\"`, `screenshot`. Replies list only what "
                    "changed. Add --foreground to a step only when it fails with 'needs foreground'.\n" + SHORT,
     "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "desktop_batch",
     "description": "Several provenance-cua steps in one call (stops at the first failure): one line per step and one "
                    "diff at the end. Steps are command lines, e.g. [\"click find=7\", \"click find=plus\"].",
     "inputSchema": {"type": "object", "properties": {
         "steps": {"type": "array", "items": {"type": "string"}},
         "foreground": {"type": "boolean", "description": "allow real cursor/keyboard for every step"}},
         "required": ["steps"]}},
]


def _content(out):
    parts = [{"type": "text", "text": out}]
    m = re.search(r"shot#\d+: (\S+\.jpg)", out)
    if m:
        try:
            with open(m.group(1), "rb") as f:
                parts.append({"type": "image", "data": base64.b64encode(f.read()).decode(), "mimeType": "image/jpeg"})
        except OSError:
            pass
    return parts


def handle(host, msg):
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", PROTOCOL), "capabilities": {"tools": {}},
                "serverInfo": {"name": "provenance-cua", "version": __version__}}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "ping":
        return {}
    if method == "tools/call":
        name, a = params.get("name"), params.get("arguments") or {}
        if name == "desktop":
            try:
                argv = shlex.split(a.get("command", ""))
            except ValueError as e:
                return {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
        elif name == "desktop_batch":
            argv = ["batch", *(["--foreground"] if a.get("foreground") else []), *a.get("steps", [])]
        else:
            raise LookupError(f"unknown tool {name}")
        if argv[:1] in (["mcp"], ["stop"]):
            return {"content": [{"type": "text", "text": "error: not available over MCP"}], "isError": True}
        out, code = host.submit(argv, "mcp")
        return {"content": _content(out), "isError": code != 0}
    if mid is None:
        return None
    raise LookupError(f"method not found: {method}")


def serve():
    from .host import Host
    host = Host()
    write_lock = threading.Lock()

    def reply(obj):
        with write_lock:
            sys.stdout.write(json.dumps(obj) + "\n")
            sys.stdout.flush()

    def worker(msg):
        try:
            res = handle(host, msg)
            if msg.get("id") is not None:
                reply({"jsonrpc": "2.0", "id": msg["id"], "result": res})
        except LookupError as e:
            reply({"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32601, "message": str(e)}})
        except Exception as e:
            reply({"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32603, "message": str(e)}})

    def reader():
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                reply({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
                continue
            threading.Thread(target=worker, args=(msg,), daemon=True).start()
        host.stop()

    threading.Thread(target=reader, daemon=True).start()
    host.loop()
