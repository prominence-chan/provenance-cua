from provenance_cua import mcp


class FakeHost:
    def __init__(self):
        self.calls = []

    def submit(self, argv, session="default"):
        self.calls.append((argv, session))
        return "clicked e3 button \"OK\"\nno change", 0


def test_initialize_and_list():
    h = FakeHost()
    r = mcp.handle(h, {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert r["serverInfo"]["name"] == "provenance-cua" and r["protocolVersion"] == "2025-03-26"
    tools = mcp.handle(h, {"id": 2, "method": "tools/list"})["tools"]
    assert [t["name"] for t in tools] == ["desktop", "desktop_batch"]
    # The fixed cost of the tool list stays small.
    import json
    assert len(json.dumps(tools)) < 2600


def test_calls_become_command_lines():
    h = FakeHost()
    r = mcp.handle(h, {"id": 3, "method": "tools/call", "params": {"name": "desktop", "arguments": {"command": "click 'find=all clear'"}}})
    assert h.calls[-1] == (["click", "find=all clear"], "mcp")
    assert r["content"][0]["text"].startswith("clicked") and not r["isError"]
    mcp.handle(h, {"id": 4, "method": "tools/call", "params": {"name": "desktop_batch", "arguments": {"steps": ["press cmd+s", "click e2"], "foreground": True}}})
    assert h.calls[-1][0] == ["batch", "--foreground", "press cmd+s", "click e2"]


def test_stop_is_not_reachable_over_mcp():
    h = FakeHost()
    r = mcp.handle(h, {"id": 5, "method": "tools/call", "params": {"name": "desktop", "arguments": {"command": "stop"}}})
    assert r["isError"] and not h.calls
