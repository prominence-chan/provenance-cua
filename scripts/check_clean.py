#!/usr/bin/env python3
"""Finds things that must not be published: home paths, email addresses, keys and tokens, binary files (which could
be screenshots). Looks at the tracked files, or with --history at every version of every file and every commit message
that HEAD can reach, and lists the commit identities.

usage: python3 scripts/check_clean.py [--history] [--words name,hostname,…]     exit code 1 when something is found"""
import argparse
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATTERNS = {
    "home path": r"/(?:Users|home)/(?!(?:you|USER|runner)\b)[\w.-]+|/var/folders/\w+",
    "email": r"[\w.%+-]+@(?!(?:[\w-]+\.)*(?:example\.com|noreply\.github\.com|anthropic\.com)\b)[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b",
    "token": r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|(?:AKIA|ASIA)[0-9A-Z]{16}|xox[abeprs]-[\w-]{10,}"
             r"|AIza[\w-]{30,}|pypi-[\w-]{20,}|hf_\w{20,}|glpat-[\w-]{16,}|npm_\w{30,}|eyJ[\w-]{10,}\.eyJ[\w-]+)",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "secret": r"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?token)[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']",
}


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, check=True).stdout


def scan(data, words=()):
    """[(kind, line number, matched text)] for one file's bytes."""
    if b"\0" in data:
        return [("binary file", 0, "")]
    pats = dict(PATTERNS)
    if words:
        pats["word"] = r"(?i)\b(?:" + "|".join(map(re.escape, words)) + r")\b"
    return [(kind, n, m.group(0)) for n, line in enumerate(data.decode("utf-8", "replace").split("\n"), 1)
            for kind, p in pats.items() for m in re.finditer(p, line)]


def tracked():
    for p in git("ls-files", "-z").decode().split("\0"):
        full = os.path.join(ROOT, p)
        if p and os.path.isfile(full):
            with open(full, "rb") as f:
                yield p, f.read()


def history():
    for row in git("rev-list", "--objects", "HEAD").decode().splitlines():
        sha, _, path = row.partition(" ")
        kind = git("cat-file", "-t", sha).decode().strip()
        if kind == "blob":
            yield f"{sha[:8]} {path}", git("cat-file", "blob", sha)
        elif kind == "commit":
            yield f"{sha[:8]} message", git("show", "-s", "--format=%B", sha)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--words", default="")
    a = ap.parse_args()
    words = [w for w in a.words.split(",") if w]
    found = 0
    for where, data in history() if a.history else tracked():
        for kind, line, text in scan(data, words):
            found += 1
            print(f"{where}:{line}: {kind}: {text}")
    if a.history:
        ids = sorted(set(git("log", "--format=%an <%ae>%n%cn <%ce>").decode().splitlines()))
        print("identities in the commits (public after a push):", *ids, sep="\n  ")
    print(f"{found} found" if found else "clean")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
