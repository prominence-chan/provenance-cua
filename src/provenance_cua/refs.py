"""Stable refs. An element keeps its ref (e12) for as long as the session lasts: found again by element identity,
or, when the app hands out new objects for the same thing (SwiftUI, web views, reloaded lists), by what it is
(role, label, identifier) and where it is (its parents and its place among same-looking siblings)."""
from . import ax


def path_sig(n):
    """Role/label of the node and its first three ancestors, plus its rank among same-looking siblings."""
    chain = []
    p = n.parent
    for _ in range(3):
        if p is None:
            break
        chain.append((p.role, p.label))
        p = p.parent
    rank = 0
    if n.parent is not None:
        for s in n.parent.kids:
            if s is n:
                break
            if s.role == n.role and s.label == n.label:
                rank += 1
    return (n.role, n.label, n.ident or "", tuple(chain), rank)


class Refs:
    def __init__(self):
        self.n = 0
        self.el = {}        # ref -> element
        self.pid = {}       # ref -> pid
        self.sig = {}       # ref -> path signature
        self.by_hash = {}   # CFHash -> [ref]
        self.by_sig = {}    # (pid, path signature) -> ref

    def _new(self):
        self.n += 1
        return f"e{self.n}"

    def _remember(self, ref, n, pid, sig):
        self.el[ref] = n.el
        self.pid[ref] = pid
        old = self.sig.get(ref)
        if old is not None and self.by_sig.get((pid, old)) == ref:
            del self.by_sig[(pid, old)]
        self.sig[ref] = sig
        self.by_sig[(pid, sig)] = ref
        h = ax.key(n.el)
        lst = self.by_hash.setdefault(h, [])
        if ref not in lst:
            lst.append(ref)

    def assign(self, nodes, pid):
        claimed = set()
        for n in nodes:
            if n.role is None:
                continue
            sig = path_sig(n)
            ref = None
            for r in self.by_hash.get(ax.key(n.el), ()):
                if r not in claimed and ax.same(self.el.get(r), n.el):
                    ref = r
                    break
            if ref is None:
                r = self.by_sig.get((pid, sig))
                if r is not None and r not in claimed:
                    ref = r
            if ref is None:
                ref = self._new()
            claimed.add(ref)
            n.ref = ref
            self._remember(ref, n, pid, sig)
        return nodes

    def get(self, ref):
        return self.el.get(ref), self.pid.get(ref)

    def known(self, ref):
        return ref in self.el
