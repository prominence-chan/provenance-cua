"""Key names and combos ("cmd+shift+g", "Enter", "ArrowDown", "Meta+a") to macOS virtual key codes + modifiers.
Pure data and parsing (unit-tested); posting lives in input.py."""

CODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 51, "escape": 53, "esc": 53,
    "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121, "left": 123, "right": 124,
    "down": 125, "up": 126, "arrowleft": 123, "arrowright": 124, "arrowdown": 125, "arrowup": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
    "f11": 103, "f12": 111, "keypadenter": 76,
}
MODS = {"cmd": "cmd", "command": "cmd", "meta": "cmd", "super": "cmd", "⌘": "cmd", "shift": "shift", "⇧": "shift",
        "alt": "alt", "option": "alt", "opt": "alt", "⌥": "alt", "ctrl": "ctrl", "control": "ctrl", "⌃": "ctrl",
        "fn": "fn"}
MOD_KEYCODES = {"cmd": 55, "shift": 56, "alt": 58, "ctrl": 59}
# CGEventFlags bits.
MOD_FLAGS = {"cmd": 1 << 20, "shift": 1 << 17, "alt": 1 << 19, "ctrl": 1 << 18, "fn": 1 << 23}
# What menus show for a shortcut's key (AXMenuItemCmdChar) for keys that aren't a plain character.
MENU_GLYPHS = {"return": "\r", "enter": "\r", "tab": "\t", "escape": "\x1b", "backspace": "\x08", "delete": "\x08",
               "space": " "}
# kAXMenuItemModifier bits: shift 1, option 2, control 4, no-command 8.
SYSTEM_KEYS = {  # combos that act on the whole Mac, refused unless explicitly allowed; by key code, so no alias slips by
    (frozenset({"ctrl", "cmd"}), 12): "locks the screen",
    (frozenset({"shift", "cmd"}), 12): "logs out",
    (frozenset({"alt", "shift", "cmd"}), 12): "logs out",
    (frozenset({"shift", "cmd"}), 51): "empties the Trash",
    (frozenset({"alt", "shift", "cmd"}), 51): "empties the Trash",
}
SYSTEM_ITEMS = {  # the Apple menu's items without a shortcut, by accessibility identifier (the same in every language)
    "_sleeprequested:": "puts the Mac to sleep", "_restartrequested:": "restarts the Mac",
    "_restartnowrequested:": "restarts the Mac", "_shutdownrequested:": "shuts the Mac down",
    "_shutdownnowrequested:": "shuts the Mac down", "_lockscreenrequested:": "locks the screen",
    "_logoutrequested:": "logs out", "_logoutnowrequested:": "logs out",
}


class KeyError_(ValueError):
    pass


def parse(combo):
    """'cmd+shift+g' -> (('shift', 'cmd'), 'g', 5). A capital alone means shift ('G' = shift+g); in a shortcut it is
    only how menus write it ('cmd+S' = cmd+s)."""
    s = combo.strip()
    if not s:
        raise KeyError_("empty key")
    parts = [p for p in s.replace(" ", "").split("+")] if s != "+" else ["+"]
    if parts[-1] == "" and len(parts) > 1:  # "cmd++"
        parts = parts[:-2] + ["+"]
    mods, key = [], parts[-1]
    for p in parts[:-1]:
        m = MODS.get(p.lower())
        if not m:
            raise KeyError_(f"unknown modifier '{p}' (cmd, shift, alt/option, ctrl)")
        if m not in mods:
            mods.append(m)
    k = key.lower()
    if len(key) == 1 and key.isalpha() and key.isupper() and not mods:
        mods.append("shift")
    shifted = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
               "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";", '"': "'", "<": ",", ">": ".", "?": "/",
               "~": "`"}
    if k in shifted:
        k = shifted[k]
        if "shift" not in mods:
            mods.append("shift")
    if k not in CODES:
        raise KeyError_(f"unknown key '{key}' (letters, digits, Enter, Escape, Tab, Space, Backspace, ArrowUp, "
                        f"Home, PageDown, F1..F12)")
    order = ["ctrl", "alt", "shift", "cmd", "fn"]
    return tuple(sorted(mods, key=order.index)), k, CODES[k]


def flags(mods):
    f = 0
    for m in mods:
        f |= MOD_FLAGS[m]
    return f


def refused(mods, key):
    """Why this combo is refused, or None."""
    return SYSTEM_KEYS.get((frozenset(mods) - {"fn"}, CODES.get(key)))


def menu_mods(m):
    """AXMenuItemCmdModifiers as modifier names."""
    m = m if isinstance(m, int) else 0
    return {n for n, on in (("cmd", not m & 8), ("shift", m & 1), ("alt", m & 2), ("ctrl", m & 4)) if on}


def refused_item(ident, cmd_char, cmd_mods, code=None):
    """Why a menu item is refused: it does what a refused shortcut does. None if it is fine."""
    why = SYSTEM_ITEMS.get(ident.lower()) if isinstance(ident, str) else None
    if why is None and isinstance(cmd_char, str) and cmd_char:
        key = {"\x08": "backspace", "\x7f": "backspace", "⌫": "backspace"}.get(cmd_char, cmd_char.lower())
        why = refused(menu_mods(cmd_mods), key)
    if why is None and isinstance(code, int):
        why = SYSTEM_KEYS.get((frozenset(menu_mods(cmd_mods)), code))
    return why


def menu_match(mods, key, cmd_char, cmd_mods):
    """Does a menu item's shortcut (AXMenuItemCmdChar, AXMenuItemCmdModifiers) equal this combo?"""
    if not isinstance(cmd_char, str) or not cmd_char:
        return False
    want = MENU_GLYPHS.get(key, key)
    if cmd_char.lower() != want.lower():
        return False
    return menu_mods(cmd_mods) == set(mods) - {"fn"}
