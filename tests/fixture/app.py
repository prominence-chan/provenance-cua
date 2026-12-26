"""A small AppKit app the live tests drive. Nobody sees it: accessory policy, never activated, and its window sits far
outside every display (someone may be using this Mac, and a visible window gets clicked or closed). Everything that reaches a control is appended to a JSON-lines log, so a test
checks what the app really received instead of trusting the tool's own reply.

    python tests/fixture/app.py --log /tmp/x/log.jsonl [--scene main|dense|sparse|parts|busy|edge|twins|stack|fresh] [--title "Fixture"] [--life 300]
"""
import argparse
import json
import os
import sys
import threading
import time

import objc
from AppKit import (NSAlert, NSApplication, NSBackingStoreBuffered, NSBezierPath, NSButton, NSColor, NSComboBox, NSMakeRect,
                    NSMenu, NSMenuItem, NSPopUpButton, NSScreen, NSScrollView, NSSearchField, NSSecureTextField, NSSlider,
                    NSOutlineView, NSProgressIndicator, NSTableColumn, NSTableView, NSTabView, NSTabViewItem, NSTextField,
                    NSTextView, NSView, NSWindow)
from Foundation import NSMakePoint, NSObject, NSString, NSTimer

ap = argparse.ArgumentParser()
ap.add_argument("--log", required=True)
ap.add_argument("--scene", default="main")
ap.add_argument("--title", default="Fixture")
ap.add_argument("--rows", type=int, default=200)
ap.add_argument("--life", type=float, default=300)  # quits by itself, so a crashed test leaves nothing behind
A = ap.parse_args()
W, H = 640, 620
FAR = -9000
QUIET = 1 << 3 | 1 << 6  # transient, not in the window cycle: Mission Control leaves it out


def log(what, **kw):
    with open(A.log, "a") as f:
        f.write(json.dumps({"t": round(time.time(), 3), "what": what, **kw}) + "\n")


class Win(NSWindow):
    def canBecomeKeyWindow(self):
        return True

    home = None  # where it stays: a sheet makes AppKit glide its window onto a display, step by step

    def constrainFrameRect_toScreen_(self, r, screen):
        return r  # AppKit would pull it back onto a display

    def setFrame_display_(self, r, display):
        x, y = self.home or (min(r.origin.x, FAR + 500), min(r.origin.y, FAR + 500))
        objc.super(Win, self).setFrame_display_(NSMakeRect(x, y, r.size.width, r.size.height), display)

    def setFrameOrigin_(self, p):
        objc.super(Win, self).setFrameOrigin_(self.home or (min(p.x, FAR + 500), min(p.y, FAR + 500)))

    def noResponderFor_(self, sel):
        pass  # AppKit would beep

    def sendEvent_(self, ev):
        t = ev.type()
        if t in (1, 2, 3, 4, 10, 11, 22):
            log("event", type={1: "down", 2: "up", 3: "rdown", 4: "rup", 10: "keydown", 11: "keyup", 22: "wheel"}[t],
                at=list(ev.locationInWindow()), **({"chars": ev.characters()} if t in (10, 11) else {}))
        objc.super(Win, self).sendEvent_(ev)


def hide_helper_windows():
    """AppKit pulls pop-up menus, combo lists and tooltips of an off-screen window back onto a display. Every window
    that isn't a Win is made transparent and kept far away instead."""
    old = {s: NSWindow.instanceMethodForSelector_(s)
           for s in (b"setAlphaValue:", b"setFrame:display:", b"setFrameOrigin:", b"orderWindow:relativeTo:",
                     b"constrainFrameRect:toScreen:")}

    def alpha(self, a):
        old[b"setAlphaValue:"](self, a if isinstance(self, Win) else 0.0)

    def frame(self, r, display):
        if not isinstance(self, Win):
            r = NSMakeRect(FAR - r.size.width, FAR, r.size.width, r.size.height)
        old[b"setFrame:display:"](self, r, display)

    def origin(self, p):
        old[b"setFrameOrigin:"](self, p if isinstance(self, Win) else NSMakePoint(FAR, FAR))

    def order(self, how, other):
        if not isinstance(self, Win):
            old[b"setAlphaValue:"](self, 0.0)
            self.setCollectionBehavior_(QUIET)
            old[b"setFrameOrigin:"](self, NSMakePoint(FAR - self.frame().size.width, FAR))
        old[b"orderWindow:relativeTo:"](self, how, other)

    def constrain(self, r, screen):
        return r

    objc.classAddMethods(NSWindow, [objc.selector(f, selector=s, signature=old[s].signature)
                                    for f, s in zip((alpha, frame, origin, order, constrain), old)])


class Canvas(NSView):
    """Custom-drawn, no accessibility actions: only a real or posted mouse event reaches it."""
    hits = 0

    def drawRect_(self, r):
        (NSColor.systemGreenColor() if self.hits % 2 else NSColor.systemRedColor()).set()
        NSBezierPath.fillRect_(self.bounds())

    def acceptsFirstMouse_(self, ev):
        return True

    def mouseDown_(self, ev):
        self.hits += 1
        p = self.convertPoint_fromView_(ev.locationInWindow(), None)
        log("canvas", x=round(p.x), y=round(p.y), count=ev.clickCount())
        self.setNeedsDisplay_(True)
        D.status_(f"canvas {self.hits}")


class Delegate(NSObject):
    def status_(self, s):
        self.label.setStringValue_(s)

    def pressed_(self, b):
        log("press", title=b.title(), tag=b.tag(), state=int(b.state()))
        self.status_(f"pressed {b.title()} {b.tag()}")

    def undo_(self, s):
        self.undos = getattr(self, "undos", 0) + 1
        log("undo", n=self.undos)
        self.status_(f"undone {self.undos}")

    def menuPick_(self, s):
        log("menu", title=s.title())
        self.status_(f"menu {s.title()}")

    def picked_(self, p):
        log("popup", title=p.titleOfSelectedItem())

    def slid_(self, s):
        log("slider", value=s.doubleValue())

    def entered_(self, f):
        log("enter", field=f.placeholderString() or "", value=f.stringValue())
        self.status_(f"entered {f.stringValue()}")

    def slow_(self, b):
        log("press", title=b.title(), tag=0, state=0)
        NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1.0, False, lambda t: self.status_("slow done"))

    def noop_(self, b):
        log("press", title=b.title(), tag=0, state=0)

    def sheet_(self, b):
        sh = Win.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, 320, 120), 1, NSBackingStoreBuffered, False)
        v = sh.contentView()
        v.addSubview_(label("Discard the draft?", 20, 80))
        for title, x, key in (("Keep", 110, "\x1b"), ("Discard", 210, "\r")):
            k = button(title, x, 20, "sheetDone:")
            k.setKeyEquivalent_(key)
            v.addSubview_(k)
        self.sheet = sh
        self.win.beginSheet_completionHandler_(sh, None)

    def alert_(self, b):  # the press doesn't return before the alert is answered
        self.alerts = getattr(self, "alerts", 0) + 1
        log("press", title=b.title(), tag=0, state=0, n=self.alerts)
        self.status_(f"alerts {self.alerts}")
        a = NSAlert.alloc().init()
        a.setMessageText_("Erase the disk?")
        for t in ("Erase", "Cancel"):
            a.addButtonWithTitle_(t)
        a.layout()
        w = a.window()
        w.setAlphaValue_(0)
        w.setIgnoresMouseEvents_(True)
        w.setFrameOrigin_((FAR, FAR))
        got = "Erase" if a.runModal() == 1000 else "Cancel"
        log("alert", title=got)
        self.status_(f"alert {got}")

    def reload_(self, b):
        """The same rows (plus one on top for Insert) in a brand new table: every element is a new object."""
        log("press", title=b.title(), tag=0, state=0)
        if b.title() == "Insert":
            self.added = getattr(self, "added", 0) + 1
            self.rows.insert(0, f"new {self.added:03d}")
        self.holder.setDocumentView_(rows_table())

    def validateMenuItem_(self, item):
        return item.title() != "Key Only" or bool(self.win.isKeyWindow())

    # who is active and which window is key, as the app sees it
    def applicationDidBecomeActive_(self, n):
        log("active", on=True)

    def applicationDidResignActive_(self, n):
        log("active", on=False)

    def windowDidBecomeKey_(self, n):
        log("key", title=n.object().title(), on=True)

    def windowDidResignKey_(self, n):
        log("key", title=n.object().title(), on=False)

    def windowDidBecomeMain_(self, n):
        log("mainwin", title=n.object().title(), on=True)

    def sheetDone_(self, b):
        log("sheet", title=b.title())
        self.win.endSheet_(self.sheet)
        self.sheet.orderOut_(None)
        self.status_(f"sheet {b.title()}")

    def removeRow_(self, b):
        row = self.table.rowForView_(b)
        log("remove", row=int(row), name=self.rows[row])
        del self.rows[row]
        self.table.reloadData()

    def hang_(self, b):  # the press itself doesn't return for 5 s
        log("press", title=b.title(), tag=0, state=0)
        time.sleep(5)
        log("awake")
        self.status_("awake")

    def stall_(self, b):  # the press returns, then the app stops answering
        log("press", title=b.title(), tag=0, state=0)

        def stop(t):
            log("stalled")
            time.sleep(5)
            log("awake")
            self.status_("awake")
        NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.02, False, stop)

    def die_(self, b):
        log("press", title=b.title(), tag=0, state=0)
        os._exit(0)

    def opened_(self, t):
        r = t.clickedRow() if t.clickedRow() >= 0 else t.selectedRow()
        log("open", row=int(r), name=self.rows[r] if 0 <= r < len(self.rows) else "")

    def tabView_didSelectTabViewItem_(self, t, item):
        log("tab", title=item.label())

    # outline data: TREE's keys, then their children
    def outlineView_numberOfChildrenOfItem_(self, o, item):
        return len(TREE) if item is None else len(TREE.get(str(item), ()))

    def outlineView_isItemExpandable_(self, o, item):
        return str(item) in TREE

    def outlineView_child_ofItem_(self, o, i, item):
        return self.names[list(TREE)[i] if item is None else TREE[str(item)][i]]

    def outlineView_viewForTableColumn_item_(self, o, col, item):
        return label(str(item), 0, 0)

    def outlineViewItemDidExpand_(self, n):
        log("expand", name=str(n.userInfo()["NSObject"]))

    def outlineViewItemDidCollapse_(self, n):
        log("collapse", name=str(n.userInfo()["NSObject"]))

    def outlineViewSelectionDidChange_(self, n):
        o = n.object()
        log("outline", name=str(o.itemAtRow_(o.selectedRow())) if o.selectedRow() >= 0 else "")

    def userContentController_didReceiveScriptMessage_(self, c, m):
        b = m.body()
        log("web", **{str(k): (v if isinstance(v, (int, float)) else str(v)) for k, v in b.items()})

    # table data
    def numberOfRowsInTableView_(self, t):
        return len(self.rows)

    def tableView_viewForTableColumn_row_(self, t, col, row):
        if col.identifier() == "reused":  # the same few view objects are handed out again and again
            f = t.makeViewWithIdentifier_owner_("reused", self)
            if f is None:
                f = label("", 0, 0)
                f.setIdentifier_("reused")
            f.setStringValue_(self.rows[row])
            return f
        if col.identifier() == "name":
            f = label(self.rows[row], 0, 0)
            f.setAccessibilityIdentifier_("name")
            return f
        return button("Delete", 0, 0, "removeRow:")

    def tableViewSelectionDidChange_(self, n):
        r = self.table.selectedRow()
        log("select", row=int(r), name=self.rows[r] if 0 <= r < len(self.rows) else "")

    def controlTextDidChange_(self, n):
        log("text", value=n.object().stringValue() if not isinstance(n.object(), NSSecureTextField) else "secret")

    def textDidChange_(self, n):
        log("textarea", value=n.object().string())


D = Delegate.alloc().init()
TREE = {"Fruit": ["Apple", "Pear"], "Greens": ["Kale", "Leek"]}
D.names = {n: NSString.stringWithString_(n) for n in [*TREE, *TREE["Fruit"], *TREE["Greens"]]}  # items need identity


def label(s, x, y, w=200):
    f = NSTextField.labelWithString_(s)
    f.setFrame_(NSMakeRect(x, y, w, 18))
    return f


def button(title, x, y, action="pressed:", tag=0, w=90):
    b = NSButton.buttonWithTitle_target_action_(title, D, action)
    b.setFrame_(NSMakeRect(x, y, w, 26))
    b.setTag_(tag)
    return b


def field(cls, placeholder, x, y, w=180):
    f = cls.alloc().initWithFrame_(NSMakeRect(x, y, w, 24))
    f.setPlaceholderString_(placeholder)
    f.setDelegate_(D)
    f.setTarget_(D)
    f.setAction_("entered:")
    return f


def menus():
    bar = NSMenu.alloc().init()
    for name, items in (("Fixture", (("Quit Fixture", "q"),)), ("Edit", (("Undo", "z"), ("Mark", "m"), ("Never", "n"),
                                                                ("Key Only", "k")))):
        top = NSMenuItem.alloc().init()
        m = NSMenu.alloc().initWithTitle_(name)
        for t, k in items:
            it = m.addItemWithTitle_action_keyEquivalent_(t, {"Undo": "undo:", "Never": None}.get(t, "menuPick:"), k)
            it.setTarget_(D)
        top.setSubmenu_(m)
        bar.addItem_(top)
    return bar


def rows_table():
    """D.rows with a Delete button each; double-click opens, right-click has a menu."""
    t = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 580, 310))
    for ident, w in (("name", 380), ("act", 120)):
        c = NSTableColumn.alloc().initWithIdentifier_(ident)
        c.setWidth_(w)
        c.headerCell().setStringValue_(ident.title())
        t.addTableColumn_(c)
    t.setDataSource_(D)
    t.setDelegate_(D)
    t.setRowHeight_(26)
    D.table = t
    t.setTarget_(D)
    t.setDoubleAction_("opened:")
    m = NSMenu.alloc().initWithTitle_("Row")
    for title in ("Duplicate", "Rename"):
        m.addItemWithTitle_action_keyEquivalent_(title, "menuPick:", "").setTarget_(D)
    t.setMenu_(m)
    return t


def scene_main(v):
    add = v.addSubview_
    D.label = label("ready", 20, 590, 300)
    add(D.label)
    add(button("Save", 20, 550))
    add(button("Open Sheet", 115, 550, "sheet:", w=110))
    add(button("Slow", 230, 550, "slow:"))
    add(button("Silent", 325, 550, "noop:"))
    off = button("Locked", 420, 550)
    off.setEnabled_(False)
    add(off)
    for i, t in enumerate(("Bold", "Italic")):
        c = NSButton.checkboxWithTitle_target_action_(t, D, "pressed:")
        c.setFrame_(NSMakeRect(20 + 90 * i, 520, 85, 20))
        add(c)
    for i, t in enumerate(("Left", "Center", "Right")):
        r = NSButton.radioButtonWithTitle_target_action_(t, D, "pressed:")
        r.setFrame_(NSMakeRect(220 + 90 * i, 520, 85, 20))
        r.setTag_(i)
        add(r)
    p = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(20, 485, 140, 26), False)
    p.addItemsWithTitles_(["Small", "Medium", "Large"])
    p.setTarget_(D)
    p.setAction_("picked:")
    p.setAccessibilityLabel_("Size")
    add(p)
    cb = NSComboBox.alloc().initWithFrame_(NSMakeRect(180, 485, 140, 26))
    cb.addItemsWithObjectValues_(["Red", "Green", "Blue"])
    cb.setAccessibilityLabel_("Color")
    cb.setDelegate_(D)
    add(cb)
    s = NSSlider.sliderWithValue_minValue_maxValue_target_action_(20, 0, 100, D, "slid:")
    s.setFrame_(NSMakeRect(340, 485, 150, 24))
    s.setAccessibilityLabel_("Volume")
    add(s)
    add(field(NSTextField, "Name", 20, 450))
    add(field(NSSearchField, "Search", 220, 450))
    add(field(NSSecureTextField, "Password", 420, 450))
    sv = NSScrollView.alloc().initWithFrame_(NSMakeRect(20, 350, 290, 90))
    tv = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, 290, 90))
    tv.setDelegate_(D)
    tv.setString_("first line\nsecond line")
    tv.setAccessibilityLabel_("Notes")
    sv.setDocumentView_(tv)
    add(sv)
    cv = Canvas.alloc().initWithFrame_(NSMakeRect(330, 350, 270, 90))
    D.canvas = cv
    add(cv)
    D.rows = [f"item {i:03d}" for i in range(A.rows)]
    ts = NSScrollView.alloc().initWithFrame_(NSMakeRect(20, 20, 580, 310))
    ts.setHasVerticalScroller_(True)
    ts.setDocumentView_(rows_table())
    add(ts)


def scene_dense(v):
    """A toolbar-heavy window: many plain controls, long captions, repeated labels."""
    D.label = label("ready", 20, 590, 300)
    v.addSubview_(D.label)
    for i in range(140):
        v.addSubview_(button(f"Tool {i}", 10 + (i % 7) * 88, 560 - (i // 7) * 27, tag=i, w=86))


def scene_sparse(v):
    """Nothing but custom drawing: the case where only a picture helps."""
    D.label = label("", 0, 0, 1)
    cv = Canvas.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
    D.canvas = cv
    v.addSubview_(cv)


PAGE = """<!doctype html><title>Page</title><h1>Orders</h1><p id=out>nothing yet</p>
<button onclick="say('button','Buy')">Buy</button> <a href="#more" onclick="say('link','More')">More info</a>
<input id=q aria-label="Coupon" oninput="say('input',this.value)" onkeydown="if(event.key=='Enter')say('enter',this.value)">
<label><input type=checkbox onchange="say('checkbox',this.checked)"> Gift wrap</label>
<div style="height:1500px"></div><button onclick="say('button','Bottom')">Bottom</button>
<script>function say(what,value){document.getElementById('out').textContent=what+' '+value;
webkit.messageHandlers.log.postMessage({kind:what,value:String(value)})}</script>"""


def scroller(doc, x, y, w, h):
    s = NSScrollView.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
    s.setHasVerticalScroller_(True)
    s.setDocumentView_(doc)
    return s


def scene_parts(v):
    """Tabs, an outline, a table whose cells are reused, a web page."""
    D.label = label("ready", 20, 590, 300)
    v.addSubview_(D.label)
    tabs = NSTabView.alloc().initWithFrame_(NSMakeRect(10, 440, 300, 140))
    for name in ("General", "Advanced", "About"):
        it = NSTabViewItem.alloc().initWithIdentifier_(name)
        it.setLabel_(name)
        it.view().addSubview_(button(f"{name} button", 10, 20, w=160))
        tabs.addTabViewItem_(it)
    tabs.setDelegate_(D)
    v.addSubview_(tabs)
    o = NSOutlineView.alloc().initWithFrame_(NSMakeRect(0, 0, 290, 130))
    c = NSTableColumn.alloc().initWithIdentifier_("tree")
    c.setWidth_(270)
    o.addTableColumn_(c)
    o.setOutlineTableColumn_(c)
    o.setAccessibilityLabel_("Food")
    o.setDataSource_(D)
    o.setDelegate_(D)
    v.addSubview_(scroller(o, 320, 440, 300, 140))
    D.rows = [f"entry {i:03d}" for i in range(A.rows)]
    t = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 290, 400))
    c = NSTableColumn.alloc().initWithIdentifier_("reused")
    c.setWidth_(270)
    t.addTableColumn_(c)
    t.setAccessibilityLabel_("Entries")
    t.setDataSource_(D)
    t.setDelegate_(D)
    t.setRowHeight_(24)
    D.table = t
    v.addSubview_(scroller(t, 10, 20, 300, 400))
    from WebKit import WKWebView, WKWebViewConfiguration
    conf = WKWebViewConfiguration.alloc().init()
    conf.userContentController().addScriptMessageHandler_name_(D, "log")
    w = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(320, 20, 300, 400), conf)
    w.loadHTMLString_baseURL_(PAGE, None)
    v.addSubview_(w)


def scene_busy(v):
    """Something changes all the time: a clock and a progress bar next to controls that work."""
    D.label = label("ready", 20, 590, 300)
    clock = label("tick 0", 340, 590)
    p = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(20, 500, 300, 20))
    p.setIndeterminate_(False)
    for x in (D.label, clock, p, button("Save", 20, 550), field(NSTextField, "Name", 20, 450)):
        v.addSubview_(x)

    def tick(t):
        D.ticks = getattr(D, "ticks", 0) + 1
        clock.setStringValue_(f"tick {D.ticks}")
        p.setDoubleValue_(D.ticks % 100)
    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.03, True, tick)


def scene_edge(v):
    """An app that stops answering, or goes away."""
    D.label = label("ready", 20, 590, 300)
    for x in (D.label, button("Save", 20, 550), button("Hang", 115, 550, "hang:"), button("Stall", 210, 550, "stall:"),
              button("Vanish", 305, 550, "die:"), field(NSTextField, "Name", 20, 450)):
        v.addSubview_(x)


def scene_stack(v):
    """An alert, and two windows with the same frame and different titles (this one lies behind)."""
    D.label = label("ready", 20, 590, 300)
    for x in (D.label, button("Erase Disk", 20, 550, "alert:"), button("Save", 115, 550, tag=1),
              field(NSTextField, "Name", 20, 450)):
        v.addSubview_(x)
    w = window("Notes")
    w.contentView().addSubview_(button("Save", 20, 550, tag=2))
    w.contentView().addSubview_(field(NSTextField, "Name", 20, 450))
    w.home = (FAR, FAR)
    w.setFrameOrigin_(w.home)
    w.orderBack_(None)
    D.more = [w]


def scene_fresh(v):
    """A list that hands out new objects for the same rows."""
    D.label = label("ready", 20, 590, 300)
    for x in (D.label, button("Reload", 20, 550, "reload:"), button("Insert", 115, 550, "reload:")):
        v.addSubview_(x)
    D.rows = [f"item {i:03d}" for i in range(min(A.rows, 8))]
    D.holder = scroller(rows_table(), 20, 20, 580, 310)
    v.addSubview_(D.holder)


def scene_twins(v):
    """Three windows with one title: two side by side, the third exactly on top of the second."""
    D.label = label("ready", 20, 590, 300)
    v.addSubview_(D.label)
    v.addSubview_(button("Save", 20, 550, tag=1))
    D.more = []
    for tag in (2, 3):
        w = window()
        w.contentView().addSubview_(label(f"twin {tag}", 20, 590))
        w.contentView().addSubview_(button("Save", 20, 550, tag=tag))
        w.home = (FAR + 40, FAR - 40)
        w.setFrameOrigin_(w.home)
        w.orderBack_(None)
        D.more.append(w)


def window(title=None):
    win = Win.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(FAR, FAR, W, H), 1 | 2 | 4 | 8,
                                                                  NSBackingStoreBuffered, False)
    win.setTitle_(title or A.title)
    win.setDelegate_(D)
    win.setReleasedWhenClosed_(False)
    win.setCollectionBehavior_(QUIET)
    return win


def main():
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(1)  # accessory: no Dock icon, never activated
    app.setDelegate_(D)
    app.setMainMenu_(menus())
    hide_helper_windows()
    D.win = win = window()
    globals()["scene_" + A.scene](win.contentView())
    win.home = (FAR, FAR)
    win.setFrameOrigin_(win.home)
    win.orderBack_(None)
    f = win.frame()
    if any(s.frame().origin.x < f.origin.x + W and f.origin.x < s.frame().origin.x + s.frame().size.width
           for s in NSScreen.screens()):
        sys.exit("fixture window would be visible")
    log("up", pid=os.getpid(), wid=int(win.windowNumber()),
        more=[int(w.windowNumber()) for w in getattr(D, "more", [])])

    def watch():  # the parent went away, or time is up
        end, parent = time.time() + A.life, os.getppid()
        while time.time() < end and os.getppid() == parent:
            time.sleep(0.5)
        os._exit(0)

    threading.Thread(target=watch, daemon=True).start()
    app.run()


if __name__ == "__main__":
    sys.exit(main())
