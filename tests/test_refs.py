from conftest import El, flatten, node

from provenance_cua import ax, refs


def patch(monkeypatch):
    monkeypatch.setattr(ax, "key", lambda el: id(el))
    monkeypatch.setattr(ax, "same", lambda a, b: a is b)


def test_same_element_keeps_its_ref(monkeypatch):
    patch(monkeypatch)
    t = refs.Refs()
    win = node("window", "w", kids=[node("button", "OK"), node("button", "Cancel")])
    nodes = flatten(win)
    t.assign(nodes, 1)
    first = [n.ref for n in nodes]
    t.assign(nodes, 1)
    assert [n.ref for n in nodes] == first


def test_new_objects_for_the_same_things_keep_refs(monkeypatch):
    patch(monkeypatch)
    t = refs.Refs()
    a = flatten(node("window", "w", kids=[node("group", kids=[node("button", "7"), node("button", "8")])]))
    t.assign(a, 1)
    b = flatten(node("window", "w", kids=[node("group", kids=[node("button", "7"), node("button", "8")])]))
    for n in b:
        n.el = El("fresh")
    t.assign(b, 1)
    assert [n.ref for n in a] == [n.ref for n in b]


def test_new_element_gets_a_new_ref_and_twins_stay_apart(monkeypatch):
    patch(monkeypatch)
    t = refs.Refs()
    a = flatten(node("window", "w", kids=[node("button", "Show Sidebar"), node("button", "Show Sidebar")]))
    t.assign(a, 1)
    assert a[1].ref != a[2].ref
    b = flatten(node("window", "w", kids=[node("button", "Show Sidebar"), node("button", "Show Sidebar"), node("text", "new")]))
    for n in b:
        n.el = El("x")
    t.assign(b, 1)
    assert [n.ref for n in b[:3]] == [n.ref for n in a]
    assert b[3].ref not in {n.ref for n in a}
