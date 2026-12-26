import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from fakeworld import World  # noqa: E402
from provenance_cua.tree import Node  # noqa: E402


@pytest.fixture
def world(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


class El:
    """Stands in for an AXUIElement in pure tests."""
    def __init__(self, name):
        self.name = name


def node(role, label="", value=None, states=(), kids=(), frame=(0, 0, 10, 10), hidden=False, ref=None):
    n = Node()
    n.el, n.role, n.label, n.value, n.states = El(label), role, label, value, list(states)
    n.frame, n.hidden, n.ref, n.ident, n.axrole, n.subrole = frame, hidden, ref, "", "", ""
    n.parent, n.depth = None, 0
    for k in kids:
        k.parent = n
        n.kids.append(k)
    return n


def flatten(root):
    out = []

    def walk(n, d):
        n.depth, n.index = d, len(out)
        out.append(n)
        for k in n.kids:
            walk(k, d + 1)

    walk(root, 0)
    return out


def number(nodes, start=1):
    for i, n in enumerate(nodes, start):
        n.ref = f"e{i}"
    return nodes
