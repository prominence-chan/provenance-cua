"""Reading one window into a flat list of nodes (document order, with parent links). Pure data afterwards: the
renderer, the diff and target matching work on nodes and never touch the accessibility API."""
import time

from . import ax

# AX role -> the short word an agent reads. Roles mapped to None are never listed (their children may be).
ROLES = {
    "AXButton": "button", "AXStaticText": "text", "AXTextField": "field", "AXTextArea": "textarea",
    "AXCheckBox": "checkbox", "AXRadioButton": "radio", "AXPopUpButton": "popup", "AXComboBox": "combobox",
    "AXMenuButton": "menubutton", "AXSlider": "slider", "AXIncrementor": "stepper", "AXLink": "link", "AXRow": "row",
    "AXCell": "cell", "AXImage": "image", "AXMenuItem": "menuitem", "AXMenuBarItem": "menubar",
    "AXDisclosureTriangle": "disclosure", "AXHeading": "heading", "AXList": "list", "AXTable": "table",
    "AXOutline": "outline", "AXScrollArea": "scrollarea", "AXGroup": "group", "AXToolbar": "toolbar",
    "AXSheet": "sheet", "AXWindow": "window", "AXSplitGroup": "split", "AXTabGroup": "tabs", "AXBrowser": "browser",
    "AXWebArea": "webpage", "AXColorWell": "color", "AXDateField": "date", "AXLevelIndicator": "level",
    "AXProgressIndicator": "progress", "AXBusyIndicator": "busy", "AXRadioGroup": "group", "AXMenu": "menu",
    "AXMenuBar": "menubar", "AXPopover": "popover", "AXDrawer": "drawer", "AXSegmentedControl": "group",
    "AXLayoutArea": "group", "AXLayoutItem": "item", "AXGrid": "grid", "AXRuler": None, "AXScrollBar": None,
    "AXValueIndicator": None, "AXSplitter": None, "AXColumn": None, "AXUnknown": None, "AXGrowArea": None,
    "AXMatte": None, "AXRelevanceIndicator": None, "AXHandle": None, "AXDockItem": "item",
}
SUBROLES = {"AXSearchField": "search", "AXSecureTextField": "password", "AXSwitch": "switch", "AXTabButton": "tab",
            "AXToggle": "toggle", "AXDialog": "dialog", "AXSystemDialog": "dialog", "AXFloatingWindow": "panel",
            "AXSortButton": "button", "AXOutlineRow": "row", "AXTableRow": "row", "AXCloseButton": "button",
            "AXMinimizeButton": "button", "AXZoomButton": "button", "AXFullScreenButton": "button"}
WINDOW_BUTTONS = {"AXCloseButton": "close window", "AXMinimizeButton": "minimize window", "AXZoomButton": "zoom window",
                  "AXFullScreenButton": "full screen"}
# What an agent can act on.
INTERACTIVE = {"button", "field", "textarea", "search", "password", "checkbox", "switch", "toggle", "radio", "tab",
               "popup", "combobox", "menubutton", "slider", "stepper", "link", "row", "menuitem", "menubar",
               "disclosure", "color", "date", "item"}
TEXTUAL = {"text", "heading"}
# Containers that get a line of their own in the skeleton and the budget summary.
CONTAINERS = {"table", "outline", "list", "browser", "scrollarea", "toolbar", "tabs", "sheet", "webpage", "grid",
              "popover", "drawer", "group", "menu", "split", "dialog", "panel", "window"}
VALUED = {"field", "textarea", "search", "combobox", "slider", "stepper", "popup", "date", "level", "progress",
          "color", "menubutton"}


class Node:
    __slots__ = ("el", "role", "axrole", "subrole", "label", "value", "states", "frame", "parent", "depth", "kids",
                 "ref", "ident", "index", "hidden")

    def __init__(self):
        self.ref = None
        self.kids = []
        self.states = []
        self.hidden = False

    @property
    def interactive(self):
        return self.role in INTERACTIVE

    @property
    def center(self):
        x, y, w, h = self.frame
        return (x + w / 2, y + h / 2)

    def sig(self):
        """What identifies an element when the app hands out new objects for the same thing."""
        return (self.role, self.label, self.ident or "")

    def __repr__(self):
        return f"<{self.ref} {self.role} {self.label!r}>"


def one_line(s, n=80):
    s = " ".join(str(s).replace("‎", "").replace("‏", "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _role(v):
    sub = v.get("AXSubrole")
    if isinstance(sub, str) and sub in SUBROLES:
        r = SUBROLES[sub]
        if r != "button" or v.get("AXRole") == "AXButton":
            if v.get("AXRole") == "AXWindow" and r not in ("dialog", "panel"):
                return "window"
            return r
    return ROLES.get(v.get("AXRole"), "other" if v.get("AXRole") else None)


def describe(el, v):
    """A node from one attribute read (no children yet)."""
    n = Node()
    n.el = el
    n.axrole = v.get("AXRole") or ""
    n.subrole = v.get("AXSubrole") if isinstance(v.get("AXSubrole"), str) else ""
    n.role = _role(v)
    n.ident = v.get("AXIdentifier") if isinstance(v.get("AXIdentifier"), str) else ""
    title = v.get("AXTitle") if isinstance(v.get("AXTitle"), str) else ""
    desc = v.get("AXDescription") if isinstance(v.get("AXDescription"), str) else ""
    val = v.get("AXValue")
    label = title.strip() or desc.strip()
    if not label and ax.is_element(v.get("AXTitleUIElement")):
        label = ax.attr(v["AXTitleUIElement"], "AXValue")
        label = label if isinstance(label, str) else ""
    if n.role in TEXTUAL and not label and isinstance(val, str):
        label = val
    if not label and n.subrole in WINDOW_BUTTONS:
        label = WINDOW_BUTTONS[n.subrole]
    if not label:
        for k in ("AXPlaceholderValue", "AXHelp"):
            if isinstance(v.get(k), str) and v[k].strip():
                label = v[k].strip()
                break
    n.label = one_line(label, 120)
    n.value = None
    if n.role == "password":
        n.value = "•••" if val else None  # never read a secret
    elif n.role in VALUED:
        if isinstance(val, bool):
            val = int(val)
        if isinstance(val, (int, float)) and n.role not in ("slider", "stepper", "level", "progress"):
            val = str(val)
        if isinstance(val, float):
            val = f"{val:g}"
        if isinstance(val, (str, int)) and str(val) != n.label:
            n.value = str(val)
    st = []
    if v.get("AXEnabled") is False and n.role in INTERACTIVE:
        st.append("disabled")
    if n.role in ("checkbox", "switch", "toggle", "radio", "tab", "disclosure") and val in (1, True):
        st.append("checked" if n.role not in ("tab", "radio", "disclosure") else ("selected" if n.role != "disclosure" else "expanded"))
    if n.role in ("checkbox",) and val == 2:
        st.append("mixed")
    if v.get("AXSelected") is True and n.role not in ("radio", "tab"):
        st.append("selected")
    if v.get("AXExpanded") is True and "expanded" not in st:
        st.append("expanded")
    if v.get("AXFocused") is True and n.role in ("field", "textarea", "search", "password", "combobox"):
        st.append("focused")
    n.states = st
    p, s = v.get("AXPosition"), v.get("AXSize")
    n.frame = (p[0], p[1], s[0], s[1]) if p and s else None
    return n


def read(root, *, max_nodes=5000, deadline=3.0, skip=None, max_hidden=150):
    """Walk `root` (a window or any element) depth first. `skip(node)` -> True leaves a subtree out (menu bar).
    Scrolled-out elements are read too (find and scroll --until use them), up to `max_hidden` of them: a file
    browser with thousands of items would otherwise cost seconds per read."""
    nodes = []
    stop = time.monotonic() + deadline
    truncated = False
    hidden_left = max_hidden

    def walk(el, parent, depth, clip):
        nonlocal truncated, hidden_left
        if len(nodes) >= max_nodes or time.monotonic() > stop or depth > 80:
            truncated = True
            return
        v = ax.attrs(el, ax.LINE_ATTRS)
        if v.get("AXRole") is None:
            return
        n = describe(el, v)
        n.parent = parent
        n.depth = depth
        n.index = len(nodes)
        # Off the visible part of a scroll area (or a zero-size element): kept for find/scroll, hidden in views.
        if n.frame and clip:
            x, y, w, h = n.frame
            cx, cy, cw, ch = clip
            if w <= 0 or h <= 0 or x + w < cx or y + h < cy or x > cx + cw or y > cy + ch:
                n.hidden = True
        if parent is not None and parent.hidden:
            n.hidden = True
        if n.hidden:
            if hidden_left <= 0:
                truncated = True
                return
            hidden_left -= 1
        nodes.append(n)
        if parent is not None:
            parent.kids.append(n)
        if skip and skip(n):
            return
        kids = v.get("AXChildren") or []
        if not isinstance(kids, list):
            return
        sub_clip = clip
        if n.role in ("scrollarea", "webpage") and n.frame:
            sub_clip = _intersect(clip, n.frame) if clip else n.frame
        for c in kids:
            if ax.is_element(c):
                walk(c, n, depth + 1, sub_clip)

    walk(root, None, 0, None)
    return nodes, truncated


def _intersect(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x0, y0, max(0, x1 - x0), max(0, y1 - y0))


def text_of(n):
    """The readable text of one node (labels, values; never a password)."""
    if n.role == "password":
        return ""
    parts = [n.label] if n.label else []
    if n.value and n.value != n.label:
        parts.append(n.value)
    return " ".join(parts)
