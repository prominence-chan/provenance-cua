import pytest

from provenance_cua import keys
from provenance_cua.args import ArgError, parse


def test_parse_combos():
    assert keys.parse("cmd+shift+g") == (("shift", "cmd"), "g", 5)
    assert keys.parse("Enter") == ((), "enter", 36)
    assert keys.parse("Meta+a")[0] == ("cmd",)
    assert keys.parse("G") == (("shift",), "g", 5)
    assert keys.parse("cmd+?")[0] == ("shift", "cmd")
    assert keys.parse("ArrowDown")[2] == 125
    with pytest.raises(keys.KeyError_):
        keys.parse("hyper+x")
    with pytest.raises(keys.KeyError_):
        keys.parse("nokey")


def test_menu_match():
    assert keys.menu_match(("cmd",), "s", "S", 0)
    assert keys.menu_match(("shift", "cmd"), "n", "N", 1)
    assert not keys.menu_match(("cmd",), "n", "N", 1)
    assert keys.menu_match(("alt", "cmd"), "w", "W", 2)
    assert keys.menu_match(("ctrl",), "a", "A", 4 | 8)
    assert not keys.menu_match(("cmd",), "s", None, 0)


def test_system_keys_refused():
    assert keys.refused(("ctrl", "cmd"), "q")
    assert keys.refused(("shift", "cmd"), "backspace")
    assert keys.refused(("cmd",), "s") is None
    for spelling in ("cmd+shift+delete", "alt+cmd+shift+delete", "fn+cmd+shift+q", "fn+ctrl+cmd+Q"):
        mods, k, _ = keys.parse(spelling)
        assert keys.refused(mods, k), spelling
    assert keys.parse("cmd+Q") == (("cmd",), "q", 12) and keys.refused(("cmd",), "q") is None


def test_system_menu_items_refused():
    assert keys.refused_item("_logOutRequested:", "Q", 1) == "logs out"
    assert keys.refused_item("_restartRequested:", None, 0)  # no shortcut to go by
    assert keys.refused_item("_NS:413", "", 1, 51) and keys.refused_item(None, "\x08", 1)  # Finder's Empty Trash
    assert keys.refused_item(None, "Q", 0) is None and keys.refused_item("_sleepy:", None, 0) is None


def test_menu_commands_check_the_item(monkeypatch):
    from provenance_cua import engine
    pressed = []
    monkeypatch.setattr(engine.ax, "attrs", lambda el, names: dict(zip(names, el)))
    monkeypatch.setattr(engine.ax, "perform", lambda el, a: pressed.append(el) or True)
    monkeypatch.delenv("PROVENANCE_CUA_ALLOW_SYSTEM_KEYS", raising=False)
    e = engine.Engine()
    with pytest.raises(engine.Fail, match="refused: menu Apple > Lock Screen locks the screen"):
        e._press_item(("_lockScreenRequested:", "Q", 4, None), "Apple > Lock Screen")
    assert not pressed and e._press_item((None, "S", 0, 1), "File > Save")


def test_args():
    assert parse(["click", "e12", "--double"]) == ("click", ["e12"], {"--double": True})
    assert parse(["snapshot", "-i", "--max", "500"]) == ("snapshot", [], {"--interactive": True, "--max": "500"})
    assert parse(["text", "--grep=total"]) == ("text", [], {"--grep": "total"})
    with pytest.raises(ArgError):
        parse(["snapshot", "--root"])
