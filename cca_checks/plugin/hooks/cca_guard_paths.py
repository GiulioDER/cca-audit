"""How the commit guard resolves a directory a command names, pathname expansion included.

Loaded by path from beside `cca_pipeline_guard.py`; the standard library only.
"""

from __future__ import annotations

import os
import pathlib
import re

_POSIX_DRIVE = re.compile(r"^/([A-Za-z])(?=/|$)")


def _change_dir(current: pathlib.Path, target: str) -> pathlib.Path:
    """`current` after `cd target`; relative targets resolve against `current`."""
    target = os.path.expanduser(target)
    if os.name == "nt":
        # Git Bash spells C:\x as /c/x; pathlib would read it as a path on the current drive.
        match = _POSIX_DRIVE.match(target)
        if match:
            target = f"{match.group(1)}:" + (target[2:] or "/")
    path = pathlib.Path(target)
    return path if path.is_absolute() else current / path


_MAX_PATH = 32_767    # characters in the longest path Windows or POSIX accepts


def _join(directory: pathlib.Path | None, field: tuple[str, bool]) -> pathlib.Path | None:
    text, unknown = field
    if unknown or len(text) > _MAX_PATH:
        # A path longer than any file system takes cannot be entered; walking its parents
        # (`find_root`) would also be quadratic in it, past the hook timeout.
        return None
    path = _change_dir(directory or pathlib.Path(), text)
    if directory is None and not path.is_absolute():
        return None
    return path


# --- pathname expansion ---------------------------------------------------------------
#
# `cd chil*` moves into `child`, so a target read as the literal `chil*` is judged in a
# path that does not exist (FIX-SEC-005). Expansion runs only where a directory is
# decided (`_Walk._expand`), because elsewhere a pattern only names arguments and reading
# the disk for them costs time the hook does not have: past its 60 s timeout the hook
# lets the commit through, and run 20261120T223924Z measured `ls /*/*/*/*` at 265 s.

_MAX_GLOB_PATHS = 64      # paths one pattern may name before it counts as unknown


class _Unknowable(Exception):
    """A pathname expansion this hook cannot know: past a bound, or a rule not modelled."""


class _Field(tuple):
    """A field `(text, unknown)` holding a character bash may expand to pathnames.

    `pattern` is the field's text as `(chunk, unquoted)` pairs, because only an unquoted
    `*`, `?` or `[` is a pattern character: `'a*'/x*` expands the second star alone. It
    compares equal to the plain pair, so code that does not expand reads it as one.
    """

    pattern: tuple = ()


def _ps_wildcard(text: str) -> list:
    """`text` as `(char, active)` pairs under PowerShell's wildcard rules: a backtick escapes."""
    chars, i = [], 0
    while i < len(text):
        if text[i] == "`" and i + 1 < len(text):
            chars.append((text[i + 1], False))
            i += 2
        else:
            chars.append((text[i], True))
            i += 1
    return chars


def _glob_tokens(component: list, ps: bool) -> list | None:
    """One path component as tokens for `_glob_match`, or None when it holds no pattern.

    A token is `"*"`, or `(ranges, negate)` for one character, `ranges` None for any. A
    quoted `]` does not close a bracket expression and a quoted `!` does not negate it
    (BUG-001).
    """
    out, glob, i = [], False, 0
    while i < len(component):
        ch, active = component[i]
        if active and ch == "\\" and not ps:
            raise _Unknowable("a backslash from an expansion escapes the pattern")
        if active and ch in "*?":
            out.append("*" if ch == "*" else (None, False))
            glob = True
            i += 1
            continue
        if not (active and ch == "["):
            out.append((((ch, ch),), False))
            i += 1
            continue
        j = i + 1
        negate = not ps and j < len(component) and component[j][1] and component[j][0] in "!^"
        if negate:
            j += 1
        start = j
        if j < len(component) and component[j][0] == "]":
            j += 1  # a `]` first in the brackets is a member, not the end
        while j < len(component) and component[j] != ("]", True):
            j += 1
        if j >= len(component):  # no closing `]`: the `[` is literal (`[ "$CI" = x ]`)
            out.append(((("[", "["),), False))
            i += 1
            continue
        inner = component[start:j]
        if any(c == "[" for c, _ in inner):
            raise _Unknowable("a character class this hook does not model")
        ranges, k = [], 0
        while k < len(inner):
            low = inner[k][0]
            if k + 2 < len(inner) and inner[k + 1] == ("-", True):
                ranges.append((low, inner[k + 2][0]))
                k += 3
            else:
                ranges.append((low, low))
                k += 1
        out.append((tuple(ranges), negate))
        glob = True
        i = j + 1
    return out if glob else None


def _changes_globs(args: list) -> bool:
    """Whether `set`, `shopt` or a shell's command line given `args` may change expansion:
    `-f`, `noglob`, any `...glob` option, or an argument the walk cannot read."""
    return any(unknown or "glob" in text or (text[:1] in "-+" and text[1:2] != "-" and "f" in text)
               for text, unknown in args)


def _glob_match(tokens: list, name: str, fold: bool) -> bool:
    """`name` against `tokens`, keeping one backtrack point (the last `*`).

    In Python, not `re`: a backtracking regex runs in C holding the GIL, where the watchdog
    thread cannot interrupt it, and `*a*a*a...*b` against a long name ran for minutes
    (SEC-001). Here the cost is at most the product of the two lengths. With `fold`
    (PowerShell) a character also matches as its lower and upper case, the rule of
    re.IGNORECASE, so a range such as `[A-c]` keeps its endpoints.
    """
    t = n = 0
    star, mark = -1, 0
    while n < len(name):
        if t < len(tokens) and tokens[t] == "*":
            star, mark = t, n
            t += 1
            continue
        if t < len(tokens):
            ranges, negate = tokens[t]
            chars = (name[n], name[n].lower(), name[n].upper()) if fold else (name[n],)
            hit = ranges is None or any(low <= c <= high for c in chars for low, high in ranges)
            if hit != negate:
                t += 1
                n += 1
                continue
        if star < 0:
            return False
        t, mark = star + 1, mark + 1
        n = mark
    return all(token == "*" for token in tokens[t:])


def _components(pattern: list, ps: bool) -> tuple[list[list], list[str]]:
    """`pattern` cut at its separators: the components and the separators."""
    seps = "/\\" if ps else "/"
    parts, joins = [[]], []
    for ch, active in pattern:
        if ch in seps:
            joins.append(ch)
            parts.append([])
        else:
            parts[-1].append((ch, active))
    return parts, joins


def _matching(entries, tokens: list, dots, ps: bool, charge):
    """The names among the directory `entries` that `tokens` match, each entry charged. Without
    `dots` a name starting with `.` does not match."""
    for entry in entries:
        charge(1)
        if (not dots and entry.name.startswith(".")) \
                or not _glob_match(tokens, entry.name, ps):
            continue
        if ps and getattr(entry.stat(follow_symlinks=False),
                          "st_file_attributes", 0) & 2:
            continue  # PowerShell's wildcard skips a hidden item
        yield entry.name


def _pathnames(pattern: list, base: pathlib.Path | None, ps: bool, budget: list) -> list[str]:
    """The paths `pattern` names from `base`, spelled as the shell spells them.

    Matched one component at a time against directory entries, as bash does: `*` and `?`
    never cross a separator, a leading `.` must be matched literally (bash only), and
    case counts in bash, Git Bash included, but not in PowerShell. Each component leading
    to the next must be a directory on disk, never by lexical `..`: `'a*'/../x*` names
    nothing without a directory `a*`. `budget[0]` counts down the entries read and the
    paths checked, so no pattern shape escapes the bound (PERF-001).
    """
    parts, joins = _components(pattern, ps)
    patterns = [_glob_tokens(part, ps) for part in parts]
    if not any(patterns):
        return []
    text = "".join(c for c, _ in pattern)
    if os.name == "nt" and not ps and text.startswith("/") and not _POSIX_DRIVE.match(text):
        raise _Unknowable("Git Bash's `/` is its install directory, not a drive root")

    def charge(count: int) -> None:
        budget[0] -= count
        if budget[0] < 0:
            raise _Unknowable("too many directory entries to expand")

    def place(text: str) -> pathlib.Path:
        path = _join(base, (text or ".", False))
        if path is None:
            raise _Unknowable("a relative pattern in an unknown directory")
        return path

    paths = [""]
    for n, (part, tokens) in enumerate(zip(parts, patterns, strict=True)):
        lead = [""]
        if n:
            charge(len(paths))
            lead = [p + joins[n - 1] for p in paths if place(p + joins[n - 1]).is_dir()]
        if tokens is None:
            paths = [p + "".join(c for c, _ in part) for p in lead]
            continue
        dots = ps or part[:1] and part[0][0] == "."
        paths = []
        for p in lead:
            try:
                with os.scandir(place(p)) as entries:
                    for name in _matching(entries, tokens, dots, ps, charge):
                        paths.append(p + name)
            except OSError:
                continue  # bash reads a directory it cannot list as holding no match
            if len(paths) > _MAX_GLOB_PATHS:
                raise _Unknowable("too many paths")
    charge(len(paths))
    return [p for p in paths if os.path.lexists(place(p))]
