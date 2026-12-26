"""Splitting a command line (argv list or one step string) into command, positionals and flags."""
import shlex

VALUE_FLAGS = {"--app", "--root", "--goal", "--top", "--max", "--grep", "--until", "--region", "--ref", "--vision",
               "--session", "--repeat", "--timeout", "--save", "--quality"}
SHORT = {"-i": "--interactive"}
GLOBAL = {"--foreground", "--app", "--vision", "--session", "--quiet", "--no-snap"}


class ArgError(ValueError):
    pass


def split_step(step):
    try:
        return shlex.split(step)
    except ValueError as e:
        raise ArgError(f"can't parse step {step!r}: {e}")


def parse(argv):
    """-> (command, [positionals], {flag: value-or-True})"""
    pos, flags = [], {}
    i = 0
    while i < len(argv):
        a = argv[i]
        a = SHORT.get(a, a)
        if a.startswith("--") and len(a) > 2:
            name, eq, val = a.partition("=")
            if eq:
                flags[name] = val
            elif name in VALUE_FLAGS:
                if i + 1 >= len(argv):
                    raise ArgError(f"{name} needs a value")
                flags[name] = argv[i + 1]
                i += 1
            else:
                flags[name] = True
        else:
            pos.append(a)
        i += 1
    if not pos:
        return "", [], flags
    return pos[0].lower(), pos[1:], flags


def ints(s, n):
    try:
        v = [float(x) for x in s.replace(" ", "").split(",")]
    except ValueError:
        raise ArgError(f"expected {n} numbers like 10,20{',30,40' if n == 4 else ''}: {s}")
    if len(v) != n:
        raise ArgError(f"expected {n} numbers: {s}")
    return v
