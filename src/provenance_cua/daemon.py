"""The warm daemon the CLI talks to: one per user, a unix socket, one JSON line in and one out per command.
Keeps sessions (targets, refs, what each agent last saw) between CLI calls. Exits after 30 idle minutes."""
import json
import os
import socket
import sys
import threading

HOME = os.path.expanduser(os.environ.get("PROVENANCE_CUA_HOME", "~/.provenance-cua"))
SOCK = os.path.join(HOME, "daemon.sock")
IDLE = float(os.environ.get("PROVENANCE_CUA_IDLE", 1800))


def serve():
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    from .host import Host
    host = Host(idle_exit=IDLE)
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(16)

    def handle(conn):
        with conn:
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
            try:
                req = json.loads(buf)
            except ValueError:
                return
            argv = req.get("argv") or []
            if argv[:1] == ["stop"]:
                host.stop()
                srv.close()
                try:
                    os.unlink(SOCK)
                except FileNotFoundError:
                    pass
                conn.sendall(json.dumps({"out": "stopped", "code": 0}).encode() + b"\n")
                return
            if host.stopping:
                return
            out, code = host.submit(argv, req.get("session") or "default")
            conn.sendall(json.dumps({"out": out, "code": code}).encode() + b"\n")

    def accept():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(c,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    try:
        host.loop()
    finally:
        srv.close()
        try:
            os.unlink(SOCK)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    sys.exit(serve())
