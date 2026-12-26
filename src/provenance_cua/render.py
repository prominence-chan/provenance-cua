"""From nodes to the text an agent reads: which elements are worth a line, one short line each, folded runs,
the sheet-first view, the character budget, the skeleton, goal ranking and the change list after an action.
Pure functions over tree.Node lists (no accessibility calls), so all of it is unit-tested with fake nodes."""
import re
import unicodedata

from .tree import CONTAINERS, INTERACTIVE, TEXTUAL, one_line

BUDGET = 3500
FOLDABLE = {"button", "radio", "tab", "menuitem", "link", "checkbox", "switch", "item", "menubar", "image", "row"}
# Structural containers: never a line of their own in a normal view, their children are listed instead.
STRUCTURAL = {"group", "split", "scrollarea", "other", "cell", "toolbar", "tabs", "list", "table", "outline",
              "browser", "grid", "webpage", "popover", "drawer", "menu", "window"}


CHROME = {"AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"}
UNNAMED_SKIP = {"menuitem", "button", "menubutton", "disclosure", "link", "item", "image", "row", "cell"}


def norm(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cf").lower()
    s = re.sub(r"(?<=\d)[,  '](?=\d{3}\b)", "", s)  # 28,404 == 28404
    return " ".join(s.split())


def words(s):
    return [w for w in re.split(r"[^\w]+", norm(s)) if w]


# ---------------------------------------------------------------- lines

def line(n, value_len=60):
    s = f"{n.ref} {n.role}"
    if n.label:
        s += f' "{one_line(n.label, 60)}"'
    if n.value is not None and n.value != "":
        s += f' = "{one_line(n.value, value_len)}"'
    if n.states:
        s += f" [{','.join(n.states)}]"
    return s


def short(n):
    """How an action line names its element: ref, role, label (no value or state: the diff shows those)."""
    return f"{n.ref} {n.role}" + (f' "{one_line(n.label, 40)}"' if n.label else "")


def bare(n):
    return line(n)[len(n.ref) + 1:]


def _plain(n):
    if n.role == "field" and not n.label and n.value and len(n.value) <= 32 and not n.states:
        return True  # names in a file browser: short values, no label
    return (n.role in FOLDABLE and n.label and len(n.label) <= 44 and not n.value and
            not (set(n.states) - {"selected", "checked"}))


def _short(n):
    return one_line(n.label or n.value or "", 44)


def _plural(r):
    return r + ("es" if r.endswith(("x", "s", "ch")) else "s")


def fold(items, min_run=3):
    """items: nodes or note strings. Runs of >= min_run plain same-role nodes share one line."""
    out, run = [], []

    def flush():
        if len(run) >= min_run:
            parts = [f"{n.ref} {_short(n)}" + (f" [{','.join(n.states)}]" if n.states else "") for n in run]
            head, cur = f"{_plural(run[0].role)}: ", []
            for p in parts:  # long runs wrap, so the character budget still applies line by line
                if cur and sum(len(x) + 3 for x in cur) + len(p) > 400:
                    out.append(head + " · ".join(cur))
                    cur = []
                cur.append(p)
            out.append(head + " · ".join(cur))
        else:
            out.extend(line(n) for n in run)
        run.clear()

    for it in items:
        if not isinstance(it, str) and _plain(it):
            if run and run[0].role != it.role:
                flush()
            run.append(it)
            continue
        flush()
        out.append(it if isinstance(it, str) else line(it))
    flush()
    return _captions(out)


def _captions(lines):
    """A text line right before a folded run is that run's caption: `Show scroll bars: radios e6 A · e7 B`."""
    out = []
    for l in lines:
        m = re.fullmatch(r'e\d+ text "([^"]*[^\W\d_][^"]*)"', out[-1]) if out else None
        m = m if m and len(m.group(1)) <= 40 else None
        if m and re.match(r"[a-z]+s: e\d+ ", l):
            out[-1] = f"{m.group(1)}: {l}"
            continue
        out.append(l)
    return out


# ---------------------------------------------------------------- what gets a line

def _in_row(n):
    p = n.parent
    while p is not None:
        if p.role == "row":
            return p
        if p.role in ("table", "outline", "list", "window", "sheet"):
            return None
        p = p.parent
    return None


def row_label(row):
    """A row is read as one line: the texts of its cells joined."""
    parts = []
    has_text = any(d.role in ("text", "field", "heading", "link") and d.label for d in descendants(row))
    for d in descendants(row):
        if d.role == "image" and has_text:
            continue
        if d.role in ("text", "field", "heading", "link", "image", "cell") and d.label:
            t = one_line(d.value or d.label if d.role == "field" else d.label, 50)
            if t not in parts:
                parts.append(t)
        if len(parts) >= 5:
            break
    return " · ".join(parts)


def descendants(n):
    st = list(reversed(n.kids))
    while st:
        d = st.pop()
        yield d
        st.extend(reversed(d.kids))


def find_sheet(nodes):
    """The dialog that owns the window's attention: a sheet, a dialog window or a popover."""
    for n in nodes:
        if n.role in ("sheet", "dialog") and n.parent is not None:
            return n
    return None


def shown(nodes, *, interactive=False, all_=False, root=None):
    """The nodes that get a line, in order. Rows absorb their texts; duplicates of a neighbour's label go."""
    out = []
    start = root or (nodes[0] if nodes else None)
    if start is None:
        return out
    subtree = [start] + list(descendants(start))
    for n in subtree:
        if n.role is None or (n.hidden and not all_):
            continue
        if n.role == "row":
            n.label = n.label or row_label(n)
            out.append(n)
            continue
        r = _in_row(n)
        if r is not None and (n.role in ("text", "cell", "image", "heading") or
                              (n.role == "field" and "focused" not in n.states) or
                              (n.role == "disclosure" and not n.label)):
            continue
        if n.role in STRUCTURAL or (n is start and n.role in ("sheet", "dialog", "panel")):
            continue
        if interactive and n.role not in INTERACTIVE:
            continue
        if n.role == "image" and not n.label:
            continue
        if n.subrole in CHROME and not all_:
            continue  # close/minimize/zoom: press cmd+w, or find=close window
        if not n.label and not n.value and not all_ and n.role in UNNAMED_SKIP:
            continue  # separators, icon-only buttons nobody can tell apart in text (screenshot --marks shows them)
        if not n.label and n.value is None and n.parent is not None and n.parent.role == n.role:
            continue  # the unnamed inner half of a control (a toolbar menu button's button)
        if n.role in TEXTUAL and not n.label:
            continue
        if n.role == "other" and not n.label:
            continue
        out.append(n)
    # A text that repeats a neighbour's (or its parent's) label is the same thing read twice.
    keep = []
    for i, n in enumerate(out):
        if n.role in TEXTUAL and keep and keep[-1].role in TEXTUAL and norm(keep[-1].label) == norm(n.label):
            continue
        if n.role in TEXTUAL:
            t = norm(n.label)
            near = [out[j] for j in (i - 2, i - 1, i + 1) if 0 <= j < len(out)]
            if n.parent is not None and n.parent.label:
                near.append(n.parent)
            if any(m is not n and m.role not in TEXTUAL and t in (norm(m.label), norm(m.value or "")) for m in near):
                continue
        keep.append(n)
    return keep


def clip_text_runs(items, keep=6):
    """More than `keep` texts in a row: the rest becomes one pointer to `text --grep`."""
    out, i = [], 0
    while i < len(items):
        n = items[i]
        if n.role in TEXTUAL:
            j = i
            while j < len(items) and items[j].role in TEXTUAL:
                j += 1
            run = items[i:j]
            if len(run) > keep + 2:
                out.extend(run[:keep])
                out.append(f"… {len(run) - keep} more text lines (text --grep <words> reads them)")
            else:
                out.extend(run)
            i = j
            continue
        out.append(n)
        i += 1
    return out


# ---------------------------------------------------------------- views

def container_of(n, stop):
    """The outermost labelled-or-big container below `stop` that holds n (for budget summaries)."""
    best = None
    p = n.parent
    while p is not None and p is not stop:
        if p.role in CONTAINERS:
            best = p
        p = p.parent
    return best


def header(app, win, sheet=None):
    title = win.label if win is not None else ""
    h = f'{app} · "{one_line(title, 60)}"' if title else app
    if sheet is not None:
        h += f" · {sheet.role} {sheet.ref}" + (f' "{one_line(sheet.label, 40)}"' if sheet.label else "")
    return h


def view(nodes, app, *, interactive=False, compact=False, root=None, goal=None, top=10, budget=BUDGET, all_=False,
         text=False):
    """The text of a snapshot (without the menu bar, which read() already left out unless asked for).
    Default: interactive elements and headings. Plain texts are listed with text=True, inside a dialog, or when the
    window has hardly any controls; otherwise one line says how many there are (diffs still report them)."""
    if not nodes:
        return f"{app}: no window (open one, or `windows` to pick one)"
    win = nodes[0]
    sheet = None if (root is not None or all_) else find_sheet(nodes)
    base = root or sheet or win
    head = header(app, win, sheet)
    if root is not None:
        head += f" · inside {line(root)}"
    if compact:
        return "\n".join([head] + skeleton(base, interactive=interactive, budget=budget))
    items = shown(nodes, interactive=interactive, all_=all_, root=base)
    if goal:
        ranked = rank(goal, items, top)
        keep = {id(n) for n, _ in ranked}
        items = [n for n in items if id(n) in keep]
        lines = [line(n) for n in items] or [f'nothing matches "{goal}"']
        return "\n".join([head] + lines)
    hidden = sum(1 for n in descendants(base) if n.hidden and n.role in INTERACTIVE)
    texts_left = 0
    if not (text or all_ or sheet is not None or root is not None):
        if sum(1 for n in items if n.role in INTERACTIVE) >= 3:
            texts_left = sum(1 for n in items if n.role == "text")
            items = [n for n in items if n.role != "text"]
    items = clip_text_runs(items) if not all_ else items
    lines = fold(items)
    out, used = [head], len(head)
    rest_from = None
    for i, l in enumerate(lines):
        if used + len(l) + 1 > budget and i > 0:
            rest_from = i
            break
        out.append(l)
        used += len(l) + 1
    if rest_from is not None:
        out.extend(_summary(items, out, base))
    if texts_left:
        out.append(f"(+{texts_left} texts: snapshot --text)")
    if sheet is not None:
        out.append("(the window behind the dialog: snapshot --all)")
    if hidden and not all_:
        out.append(f"(+{hidden} scrolled out: scroll, find)")
    return "\n".join(out)


def _summary(items, shown_lines, base):
    """After the budget: how many elements were left out, by container, with the ref to drill into."""
    printed = set()
    for l in shown_lines:
        printed.update(re.findall(r"\be\d+\b", l))
    left = [n for n in items if not isinstance(n, str) and n.ref not in printed]
    groups = {}
    for n in left:
        c = container_of(n, base) or base
        groups.setdefault(id(c), [c, 0])[1] += 1
    out = []
    for c, k in groups.values():
        what = f'{c.ref} {c.role}' + (f' "{one_line(c.label, 40)}"' if c.label else "")
        out.append(f"… {k} more in {what} (snapshot --root {c.ref})")
    return out


def skeleton(base, interactive=False, budget=BUDGET, big=6):
    """One line per container with a preview of what is inside; small groups and loose controls as lines."""
    out = []

    def visit(n, depth):
        kids = [k for k in n.kids if k.role is not None and not k.hidden]
        for k in kids:
            inner = shown([k] + list(descendants(k)), interactive=interactive, root=k) if k.kids else []
            if k.role in CONTAINERS and len(inner) >= big:
                labels = [one_line(m.label, 24) for m in inner if m.label][:5]
                out.append("  " * depth + f"{k.ref} {k.role}" + (f' "{one_line(k.label, 40)}"' if k.label else "") +
                           f" ({len(inner)}): " + " · ".join(labels) + (" …" if len(inner) > 5 else ""))
            elif k.kids and k.role in CONTAINERS | {"cell", "other"}:
                visit(k, depth)
            else:
                if k.role is not None and (k.role in INTERACTIVE or (k.role in TEXTUAL and k.label and not interactive)):
                    out.append("  " * depth + line(k))
                elif k.kids:
                    visit(k, depth)

    visit(base, 0)
    lines, used = [], 0
    for l in out:
        if used + len(l) > budget:
            lines.append(f"… {len(out) - len(lines)} more lines (snapshot --root eN)")
            break
        lines.append(l)
        used += len(l) + 1
    return lines


# ---------------------------------------------------------------- fuzzy matching

ROLE_WORDS = {
    "button": {"button", "menubutton", "popup"}, "btn": {"button"}, "field": {"field", "search", "textarea", "combobox", "password"},
    "box": {"field", "search", "textarea", "combobox", "checkbox"}, "input": {"field", "search", "textarea", "combobox"},
    "textbox": {"field", "textarea", "search"}, "search": {"search"}, "checkbox": {"checkbox", "switch"},
    "check": {"checkbox"}, "switch": {"switch", "checkbox"}, "toggle": {"switch", "checkbox", "toggle"},
    "radio": {"radio"}, "dropdown": {"popup", "combobox", "menubutton"}, "popup": {"popup"}, "menu": {"menubutton", "popup", "menuitem"},
    "tab": {"tab", "radio"}, "link": {"link"}, "row": {"row"}, "file": {"row", "image"}, "folder": {"row", "image"},
    "item": {"menuitem", "row", "item"}, "slider": {"slider"}, "password": {"password"}, "text": {"text", "textarea"},
    "area": {"textarea"}, "label": {"text"}, "heading": {"heading"}, "title": {"heading", "text"},
}


def score(query, n):
    q, qn = words(query), norm(query)
    if not q:
        return 0.0
    lab = norm(n.label)
    full = norm(f"{n.label} {n.value or ''}")
    lw = words(full)
    s, hits, role_hit = 0.0, 0, False
    if lab == qn:
        s += 10
    elif qn and lab.startswith(qn) and len(qn) >= 2:
        s += 5
    elif len(qn) >= 3 and qn in full:
        s += 3
    for w in q:
        if w in lw:
            s += 3
            hits += 1
        elif n.role in ROLE_WORDS.get(w, ()) or w == n.role:
            s += 1.5
            role_hit = True
        elif len(w) >= 2 and any(x.startswith(w) for x in lw):
            s += 2
            hits += 1
        elif len(w) >= 3 and w in full:
            s += 1
            hits += 1
    if hits == 0 and s < 5 and not (role_hit and len(q) == 1):
        return 0.0
    s *= (hits + role_hit) / len(q)
    if n.role in INTERACTIVE:
        s += 0.4
    if "disabled" in n.states:
        s -= 0.6
    if n.hidden:
        s -= 0.3
    return round(s, 2)


def rank(query, nodes, top=8):
    scored = [(n, score(query, n)) for n in nodes if not isinstance(n, str) and n.ref]
    scored = [x for x in scored if x[1] > 0]
    scored.sort(key=lambda x: -x[1])
    return scored[:top]


def best(query, nodes):
    """(node, candidates): node is the one clear winner, else None and the candidates to choose from."""
    r = rank(query, nodes, 6)
    if not r:
        return None, []
    if len(r) == 1:
        return r[0][0], r
    (a, sa), (b, sb) = r[0], r[1]
    if (sa >= 10 > sb) or sa >= sb * 1.35 or sa - sb >= 2:
        return a, r
    # A control and its caption (a row "Appearance" and the pane's title "Appearance"): the control.
    top = [n for n, sc in r if sc >= sa - 0.5]
    acts = [n for n in top if n.role in INTERACTIVE]
    if len(acts) == 1:
        return acts[0], r
    return None, r


# ---------------------------------------------------------------- changes

def lines_by_ref(items):
    return {n.ref: line(n) for n in items if not isinstance(n, str)}


def diff(before, after, max_lines=40, nodes=None):
    """before/after: {ref: line} in order. Returns change lines ([] = nothing changed), or None when there is
    so much change that the whole view is shorter to read. With `nodes` (the shown nodes, in order), runs of new
    plain controls are folded onto one + line."""
    if before is None:
        return None
    gone = [r for r in before if r not in after]
    new = [r for r in after if r not in before]
    changed = [r for r in after if r in before and before[r] != after[r]]
    # An element swapped for an identical one (a list reload) is no change.
    gb = {}
    for r in gone:
        gb.setdefault(before[r].split(" ", 1)[1], []).append(r)
    same_new = set()
    for r in new:
        b = after[r].split(" ", 1)[1]
        if gb.get(b):
            gb[b].pop()
            same_new.add(r)
    gone_set = {r for v in gb.values() for r in v}
    gone = [r for r in gone if r in gone_set]
    new = [r for r in new if r not in same_new]
    if nodes is not None:
        newset = set(new)
        added = ["+ " + l for l in fold([n for n in nodes if not isinstance(n, str) and n.ref in newset])]
    else:
        added = [f"+ {after[r]}" for r in new]
    out = added + [f"~ {after[r]}" for r in changed]
    if len(gone) > 4:
        names = [one_line(_name(before[r]), 24) for r in gone[:3]]
        out.append(f"- {len(gone)} gone: " + ", ".join(names) + " …")
    else:
        out += [f"- {before[r]}" for r in gone]
    if len(out) > max_lines:
        return None
    return out


def _name(l):
    m = re.search(r'"([^"]*)"', l)
    return m.group(1) if m else l.split(" ", 2)[1]
