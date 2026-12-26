"""Thin layer over the macOS accessibility C API (through pyobjc): reading attributes in one IPC round trip per
element, setting values, performing actions, hit tests. Everything returns plain Python values or None."""
import ctypes

import ApplicationServices as AS
import CoreFoundation as CF
import objc

# One read per element: the attributes a snapshot line needs.
LINE_ATTRS = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXEnabled", "AXFocused", "AXPosition",
              "AXSize", "AXChildren", "AXSelected", "AXExpanded", "AXPlaceholderValue", "AXHelp", "AXIdentifier",
              "AXRoleDescription", "AXTitleUIElement"]
TIMEOUT = 1.5  # seconds an unresponsive app may hold one call


def trusted():
    return bool(AS.AXIsProcessTrusted())


def app_element(pid):
    el = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(el, TIMEOUT)
    return el


SYSTEM = None


def system_wide():
    global SYSTEM
    if SYSTEM is None:
        SYSTEM = AS.AXUIElementCreateSystemWide()
        AS.AXUIElementSetMessagingTimeout(SYSTEM, TIMEOUT)
    return SYSTEM


def is_element(v):
    return v is not None and type(v).__name__.startswith("AXUIElement")


def _plain(v):
    """AXValue structs to tuples, CF arrays to lists, errors to None."""
    if v is None:
        return None
    t = type(v).__name__
    if t.startswith("AXValue"):
        kind = AS.AXValueGetType(v)
        if kind == AS.kAXValueCGPointType:
            ok, p = AS.AXValueGetValue(v, kind, None)
            return (p.x, p.y) if ok else None
        if kind == AS.kAXValueCGSizeType:
            ok, s = AS.AXValueGetValue(v, kind, None)
            return (s.width, s.height) if ok else None
        if kind == AS.kAXValueCFRangeType:
            ok, r = AS.AXValueGetValue(v, kind, None)
            return (r.location, r.length) if ok else None
        if kind == AS.kAXValueCGRectType:
            ok, r = AS.AXValueGetValue(v, kind, None)
            return (r.origin.x, r.origin.y, r.size.width, r.size.height) if ok else None
        return None  # an AXError value
    if isinstance(v, (str, int, float, bool)):
        return v
    if is_element(v):
        return v
    if hasattr(v, "__len__") and hasattr(v, "__iter__") and not hasattr(v, "keys"):
        return [_plain(x) for x in v]
    try:
        return str(v)
    except Exception:
        return None


def attr(el, name):
    err, v = AS.AXUIElementCopyAttributeValue(el, name, None)
    return _plain(v) if err == 0 else None


def attrs(el, names):
    """{name: value} in one round trip; missing ones are None."""
    err, vals = AS.AXUIElementCopyMultipleAttributeValues(el, names, 0, None)
    if err != 0 or vals is None:
        return dict.fromkeys(names)
    return {n: _plain(v) for n, v in zip(names, vals)}


def names(el):
    err, v = AS.AXUIElementCopyAttributeNames(el, None)
    return list(v) if err == 0 and v else []


def actions(el):
    err, v = AS.AXUIElementCopyActionNames(el, None)
    return list(v) if err == 0 and v else []


def perform(el, action):
    return AS.AXUIElementPerformAction(el, action) == 0


def settable(el, name):
    err, ok = AS.AXUIElementIsAttributeSettable(el, name, None)
    return err == 0 and bool(ok)


def set_attr(el, name, value):
    if isinstance(value, tuple) and len(value) == 2 and name == "AXSelectedTextRange":
        value = AS.AXValueCreate(AS.kAXValueCFRangeType, CF.CFRangeMake(*value))
    return AS.AXUIElementSetAttributeValue(el, name, value) == 0


def pid_of(el):
    err, pid = AS.AXUIElementGetPid(el, None)
    return pid if err == 0 else None


try:  # not in the public headers; without it windows are matched by their frame and title
    _get_window = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")._AXUIElementGetWindow
    _get_window.argtypes, _get_window.restype = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)], ctypes.c_int32
except (OSError, AttributeError):
    _get_window = None


def window_number(el):
    """The window-server number of a window element, or None."""
    if _get_window is None or el is None:
        return None
    wid = ctypes.c_uint32(0)
    err = _get_window(objc.pyobjc_id(el), ctypes.byref(wid))
    return wid.value if err == 0 and wid.value else None


def element_at(x, y, app=None):
    err, el = AS.AXUIElementCopyElementAtPosition(app or system_wide(), float(x), float(y), None)
    return el if err == 0 else None


def same(a, b):
    return a is not None and b is not None and bool(CF.CFEqual(a, b))


def key(el):
    return CF.CFHash(el)


def frame(el):
    v = attrs(el, ["AXPosition", "AXSize"])
    p, s = v["AXPosition"], v["AXSize"]
    return (p[0], p[1], s[0], s[1]) if p and s else None
